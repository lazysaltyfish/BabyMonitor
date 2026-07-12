"""audio_source 单测（见 docs/DESIGN.md 的「当前音频管道与限制」）。

不连真实 RTSP 流，验证：
- bytes_per_chunk 计算正确（YAMNet 16kHz/0.96s/S16LE → 30720 bytes）；
- _pump 切片：输入任意字节流按 chunk 边界精确分片回调；
- ffmpeg 命令构造（参数 + RTSP transport）；
- 断线状态回调（healthy/degraded）。
"""
from __future__ import annotations

import io
import logging
from unittest.mock import MagicMock

import pytest

from src.audio_source import AudioSourceConfig, AudioStreamError, FFmpegAudioSource


class TestChunkSize:
    """YAMNet 输入约束：每片 0.96s @ 16kHz mono S16LE = 30720 bytes。"""

    def test_default_chunk_bytes(self):
        cfg = AudioSourceConfig(rtsp_url="rtsp://x", sample_rate=16000,
                                channels=1, chunk_seconds=0.96)
        src = FFmpegAudioSource(cfg, on_chunk=lambda b: None,
                                on_state=lambda s, d: None)
        # 16000 * 0.96 * 1 * 2 = 30720
        assert src._bytes_per_chunk == 30720

    def test_chunk_bytes_scales_with_sample_rate(self):
        cfg = AudioSourceConfig(rtsp_url="rtsp://x", sample_rate=8000,
                                channels=1, chunk_seconds=0.96)
        src = FFmpegAudioSource(cfg, on_chunk=lambda b: None,
                                on_state=lambda s, d: None)
        assert src._bytes_per_chunk == 15360  # 8000 * 0.96 * 2

    def test_chunk_bytes_stereo(self):
        cfg = AudioSourceConfig(rtsp_url="rtsp://x", sample_rate=16000,
                                channels=2, chunk_seconds=0.96)
        src = FFmpegAudioSource(cfg, on_chunk=lambda b: None,
                                on_state=lambda s, d: None)
        assert src._bytes_per_chunk == 61440  # 16000 * 0.96 * 2ch * 2bytes


class TestPumpSlicing:
    """_pump 从 ffmpeg stdout 按精确字节数切片。"""

    def _make_source(self, chunk_bytes):
        cfg = AudioSourceConfig(rtsp_url="rtsp://x", sample_rate=16000,
                                channels=1, chunk_seconds=0.96)
        src = FFmpegAudioSource(cfg, on_chunk=lambda b: None,
                                on_state=lambda s, d: None)
        # 强制小 chunk 便于测试（如 10 bytes）
        src._bytes_per_chunk = chunk_bytes
        return src

    def test_exact_multiple_yields_clean_chunks(self):
        src = self._make_source(10)
        chunks = []
        src._on_chunk = chunks.append
        proc = MagicMock()
        proc.stdout = io.BytesIO(b"x" * 30)  # 恰好 3 个 chunk
        with pytest.raises(AudioStreamError):
            src._pump(proc)
        assert len(chunks) == 3
        assert all(len(c) == 10 for c in chunks)
        assert len(src._buf) == 0

    def test_partial_buffer_carries_across_reads(self):
        # 25 bytes / 10 = 2 完整 chunk + 5 残留（不足一片，不回调）
        src = self._make_source(10)
        chunks = []
        src._on_chunk = chunks.append
        proc = MagicMock()
        proc.stdout = io.BytesIO(b"x" * 25)
        with pytest.raises(AudioStreamError):
            src._pump(proc)
        assert len(chunks) == 2
        assert len(src._buf) == 5  # 残留在 buf

    def test_eof_raises(self):
        src = self._make_source(10)
        proc = MagicMock()
        proc.stdout = io.BytesIO(b"")  # 立即 EOF
        with pytest.raises(AudioStreamError):
            src._pump(proc)

    def test_callback_receives_correct_bytes(self):
        src = self._make_source(4)
        chunks = []
        src._on_chunk = chunks.append
        proc = MagicMock()
        proc.stdout = io.BytesIO(b"ABCDEABCDEFGH")  # 13 bytes → 3*4=12 + 1 残留
        with pytest.raises(AudioStreamError):
            src._pump(proc)
        assert b"".join(chunks) == b"ABCD" + b"EABC" + b"DEFGH"[: -1]  # 前 12 字节
        assert src._buf == bytearray(b"H")


class TestFfmpegCommand:
    def test_command_contains_rtsp_transport_tcp(self):
        cfg = AudioSourceConfig(rtsp_url="rtsp://cam/audio",
                                extra_input_args=["-rtsp_transport", "tcp"])
        src = FFmpegAudioSource(cfg, on_chunk=lambda b: None,
                                on_state=lambda s, d: None)
        cmd = src._build_ffmpeg_cmd()
        assert "-rtsp_transport" in cmd
        assert "tcp" in cmd
        assert "rtsp://cam/audio" in cmd

    def test_command_audio_params(self):
        cfg = AudioSourceConfig(rtsp_url="rtsp://x")
        src = FFmpegAudioSource(cfg, on_chunk=lambda b: None,
                                on_state=lambda s, d: None)
        cmd = src._build_ffmpeg_cmd()
        assert "-ar" in cmd and "16000" in cmd
        assert "-ac" in cmd and "1" in cmd
        assert "-f" in cmd and "s16le" in cmd
        assert "-vn" in cmd  # 不要视频

    def test_no_extra_args_when_unset(self):
        cfg = AudioSourceConfig(rtsp_url="rtsp://x")  # extra_input_args=None
        src = FFmpegAudioSource(cfg, on_chunk=lambda b: None,
                                on_state=lambda s, d: None)
        cmd = src._build_ffmpeg_cmd()
        assert "-rtsp_transport" not in cmd


class TestStateCallback:
    def test_on_state_invoked_on_healthy(self):
        states = []
        cfg = AudioSourceConfig(rtsp_url="rtsp://x")
        src = FFmpegAudioSource(
            cfg,
            on_chunk=lambda b: None,
            on_state=lambda state, detail: states.append(state),
        )
        # 直接调 on_state（实际由 run() 在连接成功后调）
        src._on_state("healthy", None)
        assert states == ["healthy"]


class TestReconnectStateMachine:
    """run() 的重连/退避/看门狗状态机（覆盖 audio_source.py 64-113 行）。

    不连真实流：mock subprocess.Popen 模拟连接失败/成功。两种失败语义：
      - Popen 抛异常（连接被拒）→ except 分支 → 失败计数累积 + 退避增长
        （run() 的复位在第 85-87 行，Popen 失败时不执行）
      - Popen 成功 + pump EOF（流建立后断开）→ 复位已执行 → 计数重置
    time.sleep 被 patch 为空操作以加速测试。
    """

    @staticmethod
    def _make_source(states, chunks, cfg):
        src = FFmpegAudioSource(
            cfg,
            on_chunk=chunks.append,
            on_state=lambda s, d: states.append((s, d)),
        )
        return src

    def _patch(self, monkeypatch, recorder):
        """patch time.sleep 为记录器；压制 run() 的异常日志噪声。"""
        import src.audio_source as audiomod
        monkeypatch.setattr(
            audiomod.time, "sleep", lambda s: recorder["sleeps"].append(s)
        )
        # run() 用 log.exception 记录每次失败，测试里刷屏且无信息量，静默之
        monkeypatch.setattr(audiomod.log, "exception", lambda *a, **kw: None)

    def test_popen_failure_accumulates_and_backoff_doubles(self, monkeypatch):
        """连接被拒（Popen 抛异常）3 次 → 失败计数累积 + 退避翻倍。

        Popen 抛异常时 run() 的复位（第 86-87 行）不执行，故计数/退避持续增长。
        """
        import src.audio_source as audiomod

        states: list[tuple[str, str | None]] = []
        cfg = AudioSourceConfig(
            rtsp_url="rtsp://x",
            reconnect_initial_sec=1.0,
            reconnect_max_sec=30.0,
            watchdog_failures=99,  # 不触发 disconnected，只看 degraded
        )
        src = self._make_source(states, [], cfg)
        recorder = {"sleeps": []}
        self._patch(monkeypatch, recorder)

        created = {"n": 0}

        def fake_popen(*a, **kw):
            created["n"] += 1
            if created["n"] > 3:
                src.stop()  # 第 4 次重连前停止
            raise OSError("连接被拒（模拟 RTSP 不可达）")

        monkeypatch.setattr(audiomod.subprocess, "Popen", fake_popen)
        src.run()

        # 3 次 connecting（Popen 前发出），无 healthy（Popen 失败）。
        # 第 4 次循环开头 _stop 已置，循环直接退出，故只发 3 次 connecting。
        assert ("healthy", None) not in states
        assert ("healthy", None) not in states
        degraded = [s for s in states if s[0] == "degraded"]
        # reconnect 计数 1/2/3（Popen 失败不复位）
        assert [d[1] for d in degraded] == ["reconnect=1", "reconnect=2", "reconnect=3"]
        # 退避翻倍：1 → 2 → 4（reconnect_initial_sec=1）
        assert recorder["sleeps"] == [1.0, 2.0, 4.0]

    def test_watchdog_threshold_emits_disconnected(self, monkeypatch):
        """连续失败达 watchdog_failures → 发出 disconnected 回调。"""
        import src.audio_source as audiomod

        states: list[tuple[str, str | None]] = []
        cfg = AudioSourceConfig(
            rtsp_url="rtsp://x",
            reconnect_initial_sec=1.0,
            reconnect_max_sec=30.0,
            watchdog_failures=2,
        )
        src = self._make_source(states, [], cfg)
        self._patch(monkeypatch, {"sleeps": []})

        created = {"n": 0}

        def fake_popen(*a, **kw):
            created["n"] += 1
            if created["n"] > 2:
                src.stop()
            raise OSError("连接被拒")

        monkeypatch.setattr(audiomod.subprocess, "Popen", fake_popen)
        src.run()

        disconnected = [s for s in states if s[0] == "disconnected"]
        # 第 2 次失败（= watchdog_failures）应触发 disconnected
        assert len(disconnected) == 1
        assert disconnected[0][1] == "watchdog_threshold"

    def test_successful_connect_resets_failure_count_and_backoff(
        self, monkeypatch
    ):
        """Popen 成功 → 复位计数/退避（健康恢复），并产出 chunk 后停止。

        成功路径走第 85-87 行复位；on_chunk 里 stop 让 _pump 干净退出。
        """
        import src.audio_source as audiomod

        states: list[tuple[str, str | None]] = []
        chunks = []
        cfg = AudioSourceConfig(
            rtsp_url="rtsp://x",
            reconnect_initial_sec=1.0,
            reconnect_max_sec=30.0,
            watchdog_failures=99,
        )
        src = self._make_source(states, chunks, cfg)
        self._patch(monkeypatch, {"sleeps": []})

        def on_chunk(b):
            # 收到第一片后记录 + 停止，让 _pump 正常退出（while not stop）
            chunks.append(b)
            src.stop()

        src._on_chunk = on_chunk

        def fake_popen(*a, **kw):
            proc = MagicMock()
            # 一个完整 chunk 的静音数据，读完即停（on_chunk 调 stop）
            proc.stdout = io.BytesIO(b"\x00" * src._bytes_per_chunk)
            return proc

        monkeypatch.setattr(audiomod.subprocess, "Popen", fake_popen)
        src.run()

        # 成功连接：connecting → healthy
        assert ("connecting", None) in states
        assert ("healthy", None) in states
        # 成功后复位：失败计数清零、退避回到初值
        assert src._consecutive_failures == 0
        # 产出了至少一个 chunk
        assert len(chunks) == 1

    def test_proc_cleanup_terminate_wait_kill_on_exit(self, monkeypatch):
        """finally 分支：Popen 成功但流断开时 proc.terminate 被调用，wait 超时则 kill。"""
        import src.audio_source as audiomod
        from subprocess import TimeoutExpired

        states: list[tuple[str, str | None]] = []
        cfg = AudioSourceConfig(rtsp_url="rtsp://x", watchdog_failures=99)
        src = self._make_source(states, [], cfg)
        self._patch(monkeypatch, {"sleeps": []})

        procs = []

        def fake_popen(*a, **kw):
            src.stop()  # 一次连接后即停
            proc = MagicMock()
            proc.stdout = io.BytesIO(b"")  # EOF
            # wait 模拟超时，强制走 kill 分支
            proc.wait.side_effect = TimeoutExpired(cmd="ffmpeg", timeout=5)
            procs.append(proc)
            return proc

        monkeypatch.setattr(audiomod.subprocess, "Popen", fake_popen)
        src.run()

        assert len(procs) == 1
        procs[0].terminate.assert_called_once()
        procs[0].wait.assert_called_once_with(timeout=5)
        procs[0].kill.assert_called_once()

    def test_stop_interrupts_run_loop(self, monkeypatch):
        """stop() 能中断 run() 的重连循环（不无限跑）。"""
        import src.audio_source as audiomod

        states: list[tuple[str, str | None]] = []
        cfg = AudioSourceConfig(rtsp_url="rtsp://x")
        src = self._make_source(states, [], cfg)
        self._patch(monkeypatch, {"sleeps": []})

        # Popen 首次返回后立即 stop，验证循环退出（不无限跑 → 测试超时会暴露）
        def fake_popen(*a, **kw):
            src.stop()
            proc = MagicMock()
            proc.stdout = io.BytesIO(b"")
            return proc

        monkeypatch.setattr(audiomod.subprocess, "Popen", fake_popen)
        src.run()  # 应正常返回
        assert src._stop.is_set()

    def test_run_does_not_log_rtsp_credentials(self, monkeypatch, caplog):
        """启动日志不得泄露 RTSP URL 中的用户名或密码。"""
        import src.audio_source as audiomod

        rtsp_url = "rtsp://camera-user:camera-secret@cam.local/audio"
        cfg = AudioSourceConfig(rtsp_url=rtsp_url)
        src = self._make_source([], [], cfg)

        def fake_popen(*args, **kwargs):
            src.stop()
            proc = MagicMock()
            proc.stdout = io.BytesIO(b"")
            return proc

        monkeypatch.setattr(audiomod.subprocess, "Popen", fake_popen)
        with caplog.at_level(logging.INFO, logger=audiomod.log.name):
            src.run()

        assert rtsp_url not in caplog.text
        assert "camera-user" not in caplog.text
        assert "camera-secret" not in caplog.text
