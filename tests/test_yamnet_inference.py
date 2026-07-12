"""yamnet_inference 单测（见 docs/DESIGN.md 的「当前音频管道与限制」）。

⚠️ 关键：通过 mock get_backend 注入 FakeBackend，**绝不真 import onnxruntime/openvino**。
真实推理库是 ~1GB 内存的 C++ 库，单测只为验证纯 Python 逻辑（标签解析、
置信度聚合、PCM 归一化），不应连带加载它。否则在受限机器上会触发 OOM。

用 FakeBackend 验证：
- 哭声相关类别正确解析为索引（子串匹配，大小写无关）；
- 置信度聚合（取哭声类别集合内最大概率）；
- 未匹配类别跳过 + 全未匹配报错；
- 输入 PCM 被 int16→float32 归一化（测纯函数 _pcm_int16_to_float32）。
"""
from __future__ import annotations

import struct

import numpy as np
import pytest


# ---- FakeBackend：替代真实推理后端，记录送入的输入 ----
class FakeBackend:
    """模拟 Backend 协议，返回预设概率并记录最近一次输入波形。"""

    def __init__(self, probs):
        # probs: 1D array（各类概率）
        self._probs = np.asarray(probs, dtype=np.float32)
        self.last_input = None

    def infer(self, wav):
        self.last_input = wav
        return self._probs


@pytest.fixture
def patched_get_backend(monkeypatch):
    """让 src.backends.get_backend 返回指定的 FakeBackend。

    返回一个 holder，测试用 backend_factory(probs) 设置期望概率。
    """
    holder = {"probs": None}

    def fake_get_backend(name, model_path, opts=None):
        return FakeBackend(holder["probs"])

    # 在 import yamnet_inference 之前 patch：yamnet_inference 顶层 from .backends import get_backend
    import src.backends
    monkeypatch.setattr(src.backends, "get_backend", fake_get_backend)

    # yamnet_inference 已绑定的 get_backend 名字也要替换（它是 from import 的引用）
    import src.yamnet_inference as ym
    monkeypatch.setattr(ym, "get_backend", fake_get_backend)
    return holder


def make_yamnet(labels, probs, patched_get_backend, cry_classes=None):
    """构造 YAMNetInference，注入指定概率的 FakeBackend。"""
    import tempfile
    import pathlib

    d = tempfile.mkdtemp()
    labels_path = pathlib.Path(d) / "labels.txt"
    labels_path.write_text("\n".join(labels), encoding="utf-8")
    onnx_path = pathlib.Path(d) / "yamnet.onnx"
    onnx_path.write_bytes(b"fake")

    patched_get_backend["probs"] = np.asarray(probs, dtype=np.float32)

    import src.yamnet_inference as ym
    return ym.YAMNetInference(
        onnx_path=str(onnx_path),
        labels_path=str(labels_path),
        cry_classes=cry_classes or ["Crying, sobbing", "Screaming", "Wail, moan"],
    )


class TestCryClassResolution:
    def test_exact_label_match(self, patched_get_backend):
        labels = ["Speech", "Crying, sobbing", "Screaming", "Silence"]
        probs = [0.1, 0.6, 0.2, 0.1]
        m = make_yamnet(labels, probs, patched_get_backend)
        assert 1 in m.cry_indices
        assert 2 in m.cry_indices

    def test_substring_match_case_insensitive(self, patched_get_backend):
        labels = ["Speech", "crying, sobbing (infant)", "Noise"]
        probs = [0.1, 0.8, 0.1]
        m = make_yamnet(labels, probs, patched_get_backend,
                        cry_classes=["Crying, sobbing"])
        assert m.cry_indices == [1]

    def test_unmatched_class_skipped(self, patched_get_backend):
        labels = ["Speech", "Crying, sobbing", "Noise"]
        probs = [0.1, 0.8, 0.1]
        m = make_yamnet(labels, probs, patched_get_backend,
                        cry_classes=["Crying, sobbing", "NonExistent"])
        assert m.cry_indices == [1]

    def test_all_unmatched_raises(self, patched_get_backend):
        labels = ["Speech", "Noise", "Music"]
        probs = [0.5, 0.3, 0.2]
        with pytest.raises(ValueError, match="全部未匹配"):
            make_yamnet(labels, probs, patched_get_backend,
                        cry_classes=["NonExistent"])


class TestInference:
    def test_returns_max_prob_over_cry_classes(self, patched_get_backend):
        labels = ["Speech", "Crying, sobbing", "Screaming", "Silence"]
        probs = [0.1, 0.55, 0.30, 0.05]
        m = make_yamnet(labels, probs, patched_get_backend)
        pcm = b"\x01" * 30720
        conf = m.infer_cry_confidence(pcm)
        assert conf == pytest.approx(0.55)

    def test_silence_returns_low_confidence(self, patched_get_backend):
        labels = ["Speech", "Crying, sobbing", "Screaming", "Silence"]
        probs = [0.05, 0.02, 0.01, 0.92]
        m = make_yamnet(labels, probs, patched_get_backend)
        pcm = b"\x00" * 30720
        conf = m.infer_cry_confidence(pcm)
        assert conf == pytest.approx(0.02)
        assert conf < 0.5

    def test_pcm_passed_to_backend_is_float32(self, patched_get_backend):
        """验证 PCM 经归一化后以 float32 波形送入 backend。"""
        labels = ["Speech", "Crying, sobbing", "Noise"]
        probs = [0.1, 0.8, 0.1]
        m = make_yamnet(labels, probs, patched_get_backend)
        pcm = struct.pack("<15360h", *([32767] * 15360))
        m.infer_cry_confidence(pcm)
        # backend.infer 收到的就是归一化后的波形
        assert m.backend.last_input.dtype == np.float32


class TestPcmNormalization:
    """直接测纯函数 _pcm_int16_to_float32，与后端实现解耦。"""

    def test_full_scale_positive(self):
        from src.yamnet_inference import _pcm_int16_to_float32
        pcm = struct.pack("<15360h", *([32767] * 15360))
        arr = _pcm_int16_to_float32(pcm)
        assert arr.dtype == np.float32
        assert np.allclose(arr, 32767 / 32768)

    def test_full_scale_negative(self):
        from src.yamnet_inference import _pcm_int16_to_float32
        pcm = struct.pack("<15360h", *([-32768] * 15360))
        arr = _pcm_int16_to_float32(pcm)
        assert np.allclose(arr, -1.0)

    def test_silence_is_zero(self):
        from src.yamnet_inference import _pcm_int16_to_float32
        pcm = b"\x00" * 30720
        arr = _pcm_int16_to_float32(pcm)
        assert np.allclose(arr, 0.0)
        assert arr.shape == (15360,)
