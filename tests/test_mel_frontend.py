"""mel_frontend 单测（见 docs/DESIGN.md 的「当前音频管道与限制」）。

验证 PCM → log-mel 预处理（用于 mel 输入版 YAMNet ONNX）。
预处理严格对齐 Qualcomm YAMNet 预处理（torch_audioset.WaveformToInput，
等价 Spectrogram(n_fft=512, power=1, center=True) + MelScale(htk)）。
纯 numpy，无外部依赖。
"""
from __future__ import annotations

import numpy as np
import pytest

from src.mel_frontend import (
    pcm_to_logmel,
    NUM_FRAMES,
    NUM_MEL_BINS,
    FFT_LENGTH,
    WIN_LENGTH,
)


class TestPcmToLogmel:
    def test_output_shape(self):
        """静音 0.96s 波形 → (1,1,96,64)。"""
        wav = np.zeros(15360, dtype=np.float32)
        mel = pcm_to_logmel(wav)
        assert mel.shape == (1, 1, NUM_FRAMES, NUM_MEL_BINS)

    def test_silence_is_constant(self):
        """静音的 mel 各 bin 应相等（log(offset)，全频段一致）。"""
        wav = np.zeros(15360, dtype=np.float32)
        mel = pcm_to_logmel(wav)
        # 全静音 → 幅度谱全 0 → mel 全 0 → log(0.001) = -6.9078
        assert np.allclose(mel, np.log(0.001), atol=1e-3)

    def test_signal_has_variance(self):
        """非平凡信号应产生有变化的 mel（不是常数）。"""
        wav = np.random.randn(15360).astype(np.float32) * 0.1
        mel = pcm_to_logmel(wav)
        assert mel.std() > 0.1, "随机信号 mel 应有方差"

    def test_short_input_padded(self):
        """不足 0.96s 的输入应零填充到 15360。"""
        wav = np.zeros(8000, dtype=np.float32)  # 0.5s
        mel = pcm_to_logmel(wav)
        assert mel.shape == (1, 1, NUM_FRAMES, NUM_MEL_BINS)

    def test_long_input_truncated(self):
        """超长输入应截断到 0.96s。"""
        wav = np.random.randn(32000).astype(np.float32) * 0.1
        mel = pcm_to_logmel(wav)
        assert mel.shape == (1, 1, NUM_FRAMES, NUM_MEL_BINS)

    def test_dtype_is_float32(self):
        """输出须为 float32（喂给 OpenVINO/onnxruntime）。"""
        wav = np.zeros(15360, dtype=np.float32)
        mel = pcm_to_logmel(wav)
        assert mel.dtype == np.float32

    def test_deterministic(self):
        """相同输入应得相同输出（mel 矩阵缓存，无随机性）。"""
        wav = np.random.randn(15360).astype(np.float32) * 0.1
        assert np.array_equal(pcm_to_logmel(wav), pcm_to_logmel(wav))


class TestCalibration:
    """校准回归测试（v1.3）：锁定 Qualcomm YAMNet 预处理的关键不变量。

    历史 bug：朴素 STFT 实现用 n_fft=win=400 + 功率谱(|X|²) + tf mel 公式，
    与 Qualcomm/torch_audioset 的 n_fft=512 + 幅度谱(|X|) + center padding + HTK mel
    不一致，导致哭声置信度仅 0.21（远低于 0.80 阈值）。
    下列断言锁住三大差异，防止回退。
    """

    def test_fft_is_zero_padded_beyond_window(self):
        """FFT 长度必须 > 窗长度（512 > 400），否则频率分辨率不足。

        校准前 bug：FRAME_LENGTH 既作窗长又作 FFT 长度（都 400）。
        """
        assert FFT_LENGTH == 512
        assert FFT_LENGTH > WIN_LENGTH  # 窗 400 补零到 FFT 512

    def test_silence_log_offset_value(self):
        """静音 mel 值须等于 log(0.001)=-6.9078（power=1 幅度谱，全 0 → log(offset)）。"""
        wav = np.zeros(15680, dtype=np.float32)
        mel = pcm_to_logmel(wav)
        assert np.allclose(mel, np.log(0.001), atol=1e-3)

    def test_matches_official_semantics(self):
        """与官方 torch_audioset.WaveformToInput 的 numpy 独立复刻逐元素吻合。

        校准前此测试会失败（mean|diff|≈1.7，max|diff|≈6.6）。
        这里用一个独立的小型 numpy 复刻（不 import torch）作金标，
        覆盖 center padding + 幅度谱 + n_fft=512 + HTK mel 三大语义。
        """
        sr = 16000
        win_len, hop_len, fft_len = 400, 160, 512

        def hz_to_mel(f):
            return 2595.0 * np.log10(1.0 + f / 700.0)

        def mel_to_hz(m):
            return 700.0 * (10 ** (m / 2595.0) - 1.0)

        # 金标 mel 三角滤波器组（HTK，无面积归一化）
        fft_freqs = np.fft.rfftfreq(fft_len, 1.0 / sr)
        mel_points = np.linspace(hz_to_mel(125.0), hz_to_mel(7500.0), NUM_MEL_BINS + 2)
        hz_points = mel_to_hz(mel_points)
        fb = np.zeros((fft_len // 2 + 1, NUM_MEL_BINS))
        for m in range(1, NUM_MEL_BINS + 1):
            left, center, right = hz_points[m - 1], hz_points[m], hz_points[m + 1]
            up = (fft_freqs - left) / max(center - left, 1e-9)
            down = (right - fft_freqs) / max(right - center, 1e-9)
            fb[:, m - 1] = np.maximum(0.0, np.minimum(up, down))

        # 金标 STFT：center padding + 幅度谱
        rng = np.random.RandomState(42)
        wav = rng.randn(15680).astype(np.float32) * 0.1
        win = np.hanning(win_len)
        x = np.pad(wav, fft_len // 2, mode="reflect")
        n_frames = NUM_FRAMES
        frames = np.stack([x[i * hop_len : i * hop_len + win_len] for i in range(n_frames)])
        spec = np.abs(np.fft.rfft(frames * win, n=fft_len))  # power=1 幅度
        gold = np.log(spec @ fb + 0.001)

        mine = pcm_to_logmel(wav)[0, 0]
        diff = np.abs(gold - mine)
        # 浮点噪声级吻合（校准前 mean|diff|≈1.7）
        assert diff.max() < 1e-4, f"mel 偏离官方语义：max|diff|={diff.max():.5f}"
