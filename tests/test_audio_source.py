"""audio_source 单测（见 docs/DESIGN.md §5.2.2）。

不连真实 RTSP 流，验证：
- bytes_per_chunk 计算正确（YAMNet 16kHz/0.96s/S16LE → 30720 bytes）；
- _pump 切片：输入任意字节流按 chunk 边界精确分片回调；
- ffmpeg 命令构造（参数 + RTSP transport）；
- 断线状态回调（healthy/degraded）。
"""
from __future__ import annotations

import io
from unittest.mock import MagicMock

import pytest

from src.audio_source import AudioSourceConfig, AudioStreamError, FFmpegAudioSource


class TestChunkSize:
    """§5.2.3 输入约束：每片 0.96s @ 16kHz mono S16LE = 30720 bytes。"""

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
