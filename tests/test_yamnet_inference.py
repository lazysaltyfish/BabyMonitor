"""yamnet_inference 单测（见 docs/DESIGN.md §5.2.3）。

⚠️ 关键：完全用 sys.modules 注入假的 onnxruntime，**绝不真 import onnxruntime**。
真实 onnxruntime 是 ~1GB 内存的 C++ 库，单测只为验证纯 Python 逻辑（标签解析、
置信度聚合），不应连带加载它。否则在受限机器上会触发 OOM。

用 FakeSession 验证：
- 哭声相关类别正确解析为索引（子串匹配，大小写无关）；
- 置信度聚合（取哭声类别集合内最大概率）；
- 未匹配类别跳过 + 全未匹配报错；
- 输入 PCM 被 int16→float32 归一化。
"""
from __future__ import annotations

import sys
import types
from unittest.mock import MagicMock

import numpy as np
import pytest


# ---- Fake onnxruntime：注入到 sys.modules，阻止真 import ----
class FakeSession:
    """模拟 onnxruntime.InferenceSession，记录送入的输入。"""

    def __init__(self, probs):
        # probs: 1D array（各类概率）；推理时返回 shape (1, n)
        self._probs = np.asarray(probs, dtype=np.float32)
        self.last_input = None

    def get_inputs(self):
        return [types.SimpleNamespace(name="waveform")]

    def get_outputs(self):
        return [types.SimpleNamespace(name="scores")]

    def run(self, output_names, inputs):
        # 记录送入的输入用于断言
        self.last_input = list(inputs.values())[0]
        return [self._probs.reshape(1, -1)]


@pytest.fixture
def fake_onnxruntime(monkeypatch):
    """注入假的 onnxruntime 模块到 sys.modules（关键：阻止真 import）。"""
    fake = types.ModuleType("onnxruntime")
    fake.get_available_providers = lambda: ["CPUExecutionProvider"]
    fake.InferenceSession = MagicMock()  # 返回值由各测试设置
    monkeypatch.setitem(sys.modules, "onnxruntime", fake)

    # 同时清除可能已 import 的 src.yamnet_inference（强制重新 import 拿到 fake ort）
    for mod in list(sys.modules):
        if mod.startswith("src.yamnet_inference") or mod == "src":
            # 注意：不能删 src 包本身（其他测试在用），只删 yamnet_inference
            if mod == "src.yamnet_inference":
                monkeypatch.delitem(sys.modules, mod, raising=False)
    return fake


def make_yamnet(labels, probs, fake_ort, monkeypatch, cry_classes=None):
    """构造 YAMNetInference，注入指定概率的 FakeSession。"""
    import tempfile
    import pathlib

    d = tempfile.mkdtemp()
    labels_path = pathlib.Path(d) / "labels.txt"
    labels_path.write_text("\n".join(labels), encoding="utf-8")
    onnx_path = pathlib.Path(d) / "yamnet.onnx"
    onnx_path.write_bytes(b"fake")

    session = FakeSession(probs)
    fake_ort.InferenceSession = MagicMock(return_value=session)

    # 此时 import 会拿到注入的 fake onnxruntime
    import src.yamnet_inference as ym
    return ym.YAMNetInference(
        onnx_path=str(onnx_path),
        labels_path=str(labels_path),
        cry_classes=cry_classes or ["Crying, sobbing", "Screaming", "Wail, moan"],
    )


class TestCryClassResolution:
    def test_exact_label_match(self, fake_onnxruntime, monkeypatch):
        labels = ["Speech", "Crying, sobbing", "Screaming", "Silence"]
        probs = [0.1, 0.6, 0.2, 0.1]
        m = make_yamnet(labels, probs, fake_onnxruntime, monkeypatch)
        assert 1 in m.cry_indices
        assert 2 in m.cry_indices

    def test_substring_match_case_insensitive(self, fake_onnxruntime, monkeypatch):
        labels = ["Speech", "crying, sobbing (infant)", "Noise"]
        probs = [0.1, 0.8, 0.1]
        m = make_yamnet(labels, probs, fake_onnxruntime, monkeypatch,
                        cry_classes=["Crying, sobbing"])
        assert m.cry_indices == [1]

    def test_unmatched_class_skipped(self, fake_onnxruntime, monkeypatch):
        labels = ["Speech", "Crying, sobbing", "Noise"]
        probs = [0.1, 0.8, 0.1]
        m = make_yamnet(labels, probs, fake_onnxruntime, monkeypatch,
                        cry_classes=["Crying, sobbing", "NonExistent"])
        assert m.cry_indices == [1]

    def test_all_unmatched_raises(self, fake_onnxruntime, monkeypatch):
        labels = ["Speech", "Noise", "Music"]
        probs = [0.5, 0.3, 0.2]
        with pytest.raises(ValueError, match="全部未匹配"):
            make_yamnet(labels, probs, fake_onnxruntime, monkeypatch,
                        cry_classes=["NonExistent"])


class TestInference:
    def test_returns_max_prob_over_cry_classes(self, fake_onnxruntime, monkeypatch):
        labels = ["Speech", "Crying, sobbing", "Screaming", "Silence"]
        probs = [0.1, 0.55, 0.30, 0.05]
        m = make_yamnet(labels, probs, fake_onnxruntime, monkeypatch)
        pcm = b"\x01" * 30720
        conf = m.infer_cry_confidence(pcm)
        assert conf == pytest.approx(0.55)

    def test_silence_returns_low_confidence(self, fake_onnxruntime, monkeypatch):
        labels = ["Speech", "Crying, sobbing", "Screaming", "Silence"]
        probs = [0.05, 0.02, 0.01, 0.92]
        m = make_yamnet(labels, probs, fake_onnxruntime, monkeypatch)
        pcm = b"\x00" * 30720
        conf = m.infer_cry_confidence(pcm)
        assert conf == pytest.approx(0.02)
        assert conf < 0.5

    def test_pcm_normalized_to_float(self, fake_onnxruntime, monkeypatch):
        """验证 PCM int16→float32 [-1,1] 归一化后送入 session。"""
        labels = ["Speech", "Crying, sobbing", "Noise"]
        probs = [0.1, 0.8, 0.1]
        m = make_yamnet(labels, probs, fake_onnxruntime, monkeypatch)
        # 满幅正样本 → 归一化后 ≈ 0.99997（32767/32768）
        pcm = struct.pack("<15360h", *([32767] * 15360))
        m.infer_cry_confidence(pcm)
        arr = m.session.last_input
        assert arr.dtype == np.float32
        assert np.allclose(arr, 32767 / 32768)
        # 满幅负样本 → ≈ -1.0
        pcm_neg = struct.pack("<15360h", *([-32768] * 15360))
        m.infer_cry_confidence(pcm_neg)
        assert np.allclose(m.session.last_input, -1.0)


# struct 仅此测试用，import 在底避免顶部噪音
import struct  # noqa: E402
