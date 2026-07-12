"""
FFmpeg 音频拉流（见 docs/DESIGN.md 的「当前音频管道与限制」）。

职责：
- 用 ffmpeg 子进程建立与摄像头音频 RTSP 流的持久连接，输出 PCM；
- 子进程崩溃/EOF 时按指数退避重连；
- 通过回调向推理层产出 0.96s 分片；
- 把流状态（healthy/degraded/disconnected）暴露给 health 模块。

输入约束（YAMNet，关键易踩坑点）：
- 采样率 16 kHz，单声道，S16LE；
- 每个推理片段 0.96 秒。
"""
from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class AudioSourceConfig:
    rtsp_url: str
    sample_rate: int = 16000
    channels: int = 1
    chunk_seconds: float = 0.96
    extra_input_args: list[str] | None = None
    reconnect_initial_sec: float = 1.0
    reconnect_max_sec: float = 30.0
    watchdog_failures: int = 5


class AudioStreamError(RuntimeError):
    pass


class FFmpegAudioSource:
    """持久 RTSP→PCM 拉流，自动重连。线程安全：在独立线程里 run()。"""

    def __init__(
        self,
        cfg: AudioSourceConfig,
        on_chunk: Callable[[bytes], None],
        on_state: Callable[[str, str | None], None],
    ) -> None:
        self.cfg = cfg
        self._on_chunk = on_chunk
        self._on_state = on_state
        self._stop = threading.Event()
        self._consecutive_failures = 0
        # 每个分片的字节数：samples = rate * seconds * channels
        self._bytes_per_chunk = int(
            cfg.sample_rate * cfg.chunk_seconds * cfg.channels * 2  # S16 = 2 bytes
        )
        # ffmpeg 输出小一点，减少内存峰值
        self._buf = bytearray()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        """阻塞运行：拉流 → 分片 → 回调，直到 stop()。失败自动重连。"""
        backoff = self.cfg.reconnect_initial_sec
        while not self._stop.is_set():
            proc = None
            try:
                cmd = self._build_ffmpeg_cmd()
                log.info("启动 FFmpeg: %s", " ".join(cmd))
                self._on_state("connecting", None)
                proc = subprocess.Popen(  # noqa: S603 - 命令由配置控制，非外部输入
                    cmd,
                    stdout=subprocess.PIPE,
                    # stderr 重定向到 DEVNULL：FFmpeg 在管道模式下会刷大量警告
                    # （TP-Link 等 PTS 紊乱），若用 PIPE 但不消费会写满管道缓冲区
                    # 导致 FFmpeg 阻塞、stdout 不产数据，形成死锁。-loglevel warning
                    # 已在命令里控制噪声；调试需要时临时改回 PIPE 并读取。
                    stderr=subprocess.DEVNULL,
                    bufsize=0,
                )
                self._on_state("healthy", None)
                self._consecutive_failures = 0
                backoff = self.cfg.reconnect_initial_sec
                self._pump(proc)
            except Exception:
                log.exception("FFmpeg 异常退出")
            finally:
                if proc is not None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            if self._stop.is_set():
                break
            self._consecutive_failures += 1
            self._on_state(
                "degraded",
                f"reconnect={self._consecutive_failures}",
            )
            if self._consecutive_failures >= self.cfg.watchdog_failures:
                self._on_state("disconnected", "watchdog_threshold")
            log.warning(
                "FFmpeg 第 %d 次重连，退避 %.1fs",
                self._consecutive_failures,
                backoff,
            )
            time.sleep(backoff)
            backoff = min(backoff * 2, self.cfg.reconnect_max_sec)

    # ------------------------------------------------------------------
    def _build_ffmpeg_cmd(self) -> list[str]:
        c = self.cfg
        args = ["ffmpeg", "-nostdin", "-loglevel", "warning"]
        if c.extra_input_args:
            args += list(c.extra_input_args)
        args += [
            "-i", c.rtsp_url,
            "-vn",                      # 不要视频
            "-ac", str(c.channels),     # 单声道
            "-ar", str(c.sample_rate),  # 16kHz
            "-f", "s16le",              # PCM 16-bit little-endian
            "-",                        # 输出到 stdout
        ]
        return args

    def _pump(self, proc: subprocess.Popen) -> None:
        """读 ffmpeg stdout，按 chunk 字节数切片回调。"""
        assert proc.stdout is not None
        self._buf.clear()
        while not self._stop.is_set():
            data = proc.stdout.read(4096)
            if not data:
                # EOF：流断了
                raise AudioStreamError("FFmpeg stdout EOF（流断开）")
            self._buf.extend(data)
            while len(self._buf) >= self._bytes_per_chunk:
                chunk = bytes(self._buf[: self._bytes_per_chunk])
                del self._buf[: self._bytes_per_chunk]
                self._on_chunk(chunk)
