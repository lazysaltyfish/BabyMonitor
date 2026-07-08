"""mel_frontend 单测（见 docs/DESIGN.md §5.2.3）。

验证 PCM → log-mel 预处理（用于 mel 输入版 YAMNet ONNX）。
纯 numpy，无外部依赖。
"""
from __future__ import annotations

import numpy as np
import pytest

from src.mel_frontend import pcm_to_logmel, NUM_FRAMES, NUM_MEL_BINS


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
