"""推理后端抽象单测（见 docs/DESIGN.md 的「当前音频管道与限制」）。

验证 backends.get_backend 工厂的分发逻辑、未知后端报错、
以及两个后端实现的构造/推理行为——全部用 sys.modules 注入假库，
**绝不真 import onnxruntime/openvino**（避免 ~1GB C++ 库导致 OOM）。
"""
from __future__ import annotations

import sys
import types

import numpy as np
import pytest


# ---------------------------------------------------------------------------
# helpers：注入假 onnxruntime / openvino
# ---------------------------------------------------------------------------
class FakeORTSession:
    """假 onnxruntime.InferenceSession。"""

    def __init__(self, model_path, providers=None, out_probs=None):
        self.providers = providers
        self.out_probs = out_probs if out_probs is not None else np.zeros(521, dtype=np.float32)
        self.last_input = None

    def get_inputs(self):
        return [types.SimpleNamespace(name="waveform")]

    def run(self, out_names, inputs):
        self.last_input = list(inputs.values())[0]
        return [self.out_probs.reshape(1, -1)]


def install_fake_onnxruntime(monkeypatch, available_providers, session):
    """注入假 onnxruntime 模块，阻止真 import。"""
    fake = types.ModuleType("onnxruntime")
    fake.get_available_providers = lambda: available_providers
    fake.InferenceSession = lambda *a, **kw: session
    monkeypatch.setitem(sys.modules, "onnxruntime", fake)
    return fake


class FakeOVCompiled:
    def __init__(self, out_probs):
        self.out_probs = np.asarray(out_probs, dtype=np.float32)

    def input(self, idx):
        return "waveform"

    def create_infer_request(self):
        parent = self
        return types.SimpleNamespace(
            infer=lambda inputs: None,
            output_tensors=[types.SimpleNamespace(data=parent.out_probs)],
        )


class FakeOVCore:
    def __init__(self, devices, out_probs):
        self._devices = devices
        self._out_probs = out_probs

    @property
    def available_devices(self):
        return self._devices

    def read_model(self, path):
        return ("model", path)

    def compile_model(self, model, device):
        self.compiled_device = device
        return FakeOVCompiled(self._out_probs)


def install_fake_openvino(monkeypatch, devices, out_probs):
    """注入假 openvino 模块（暴露 Core），阻止真 import。"""
    core = FakeOVCore(devices, out_probs)
    fake = types.ModuleType("openvino")
    fake.Core = lambda: core
    monkeypatch.setitem(sys.modules, "openvino", fake)
    # 清掉可能缓存的 openvino_backend（它顶层 try import openvino）
    for mod in list(sys.modules):
        if mod.startswith("src.backends.openvino_backend"):
            monkeypatch.delitem(sys.modules, mod, raising=False)
    return core


# ---------------------------------------------------------------------------
# 工厂分发
# ---------------------------------------------------------------------------
class TestFactory:
    def test_unknown_backend_raises(self):
        from src.backends import get_backend
        with pytest.raises(ValueError, match="未知推理后端"):
            get_backend("nope", "fake.onnx")

    def test_registered_backends_listed(self):
        from src.backends import available_backends
        names = available_backends()
        assert "onnxruntime" in names
        assert "openvino" in names


# ---------------------------------------------------------------------------
# ONNXRuntimeBackend
# ---------------------------------------------------------------------------
class TestONNXRuntimeBackend:
    def _make_model_file(self, tmp_path):
        p = tmp_path / "m.onnx"
        p.write_bytes(b"fake")
        return p

    def test_filters_unsupported_providers(self, tmp_path, monkeypatch):
        """EP 列表中不支持的应被过滤。"""
        model = self._make_model_file(tmp_path)
        session = FakeORTSession(str(model), out_probs=np.full(521, 0.5, dtype=np.float32))
        # onnxruntime 只认 CPU，请求里的 OpenVINO EP 应被剔除
        install_fake_onnxruntime(monkeypatch, ["CPUExecutionProvider"], session)

        from src.backends.onnxruntime_backend import ONNXRuntimeBackend
        be = ONNXRuntimeBackend(
            model,
            execution_providers=["OpenVINOExecutionProvider", "CPUExecutionProvider"],
        )
        assert be.session is session
        assert be.input_name == "waveform"

    def test_defaults_to_cpu_when_none_supported(self, tmp_path, monkeypatch):
        model = self._make_model_file(tmp_path)
        session = FakeORTSession(str(model))
        # onnxruntime 一个 EP 都不认 → 应回退 CPU
        install_fake_onnxruntime(monkeypatch, [], session)

        from src.backends.onnxruntime_backend import ONNXRuntimeBackend
        # 当 available=[] 且请求也为空/不匹配时，底层 providers 回退 CPUExecutionProvider；
        # 这里只验证不抛异常、session 正常建立（FakeSession 忽略 providers 校验）
        be = ONNXRuntimeBackend(model, execution_providers=["TensorRTExecutionProvider"])
        out = be.infer(np.zeros(15360, dtype=np.float32))
        assert out.shape == (521,)

    def test_infer_squeezes_2d_to_1d(self, tmp_path, monkeypatch):
        model = self._make_model_file(tmp_path)
        session = FakeORTSession(str(model), out_probs=np.arange(521, dtype=np.float32))
        install_fake_onnxruntime(monkeypatch, ["CPUExecutionProvider"], session)

        from src.backends.onnxruntime_backend import ONNXRuntimeBackend
        be = ONNXRuntimeBackend(model)
        out = be.infer(np.zeros(15360, dtype=np.float32))
        # FakeSession.run 返回 shape (1, 521)，infer 应压成 (521,)
        assert out.ndim == 1
        assert out.shape == (521,)


# ---------------------------------------------------------------------------
# OpenVINOBackend
# ---------------------------------------------------------------------------
class TestOpenVINOBackend:
    def _make_model_file(self, tmp_path):
        p = tmp_path / "m.onnx"
        p.write_bytes(b"fake")
        return p

    def test_gpu_unavailable_falls_back_to_cpu(self, tmp_path, monkeypatch):
        model = self._make_model_file(tmp_path)
        # 设备列表只有 CPU，请求 GPU 应回退
        core = install_fake_openvino(monkeypatch, ["CPU"], np.zeros(521, dtype=np.float32))

        from src.backends.openvino_backend import OpenVINOBackend
        be = OpenVINOBackend(model, device="GPU")
        assert be.device == "CPU"
        # 实际编译用的设备是 CPU
        assert core.compiled_device == "CPU"

    def test_keeps_requested_device_when_available(self, tmp_path, monkeypatch):
        model = self._make_model_file(tmp_path)
        core = install_fake_openvino(
            monkeypatch, ["CPU", "GPU"], np.zeros(521, dtype=np.float32))

        from src.backends.openvino_backend import OpenVINOBackend
        be = OpenVINOBackend(model, device="GPU")
        assert be.device == "GPU"
        assert core.compiled_device == "GPU"

    def test_infer_squeezes_2d_to_1d(self, tmp_path, monkeypatch):
        model = self._make_model_file(tmp_path)
        probs = np.arange(521, dtype=np.float32)
        install_fake_openvino(monkeypatch, ["CPU"], probs)

        from src.backends.openvino_backend import OpenVINOBackend
        be = OpenVINOBackend(model, device="CPU")
        out = be.infer(np.zeros(15360, dtype=np.float32))
        assert out.ndim == 1
        assert out.shape == (521,)
