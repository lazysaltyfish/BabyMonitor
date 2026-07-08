"""
OpenVINO 原生推理后端（见 docs/DESIGN.md §5.2.3、§6.2）。

与 anti-suffocation 服务（V2）统一运行时：用 openvino.Core 直接读 ONNX
（无需先转 IR），按 device 编译。device 不可用时自动回退 CPU（与
openvino_inference.OpenVINOInference 的回退逻辑一致）。

环境说明（WSL2 + Intel Iris 核显）：宿主机与容器内 OpenVINO 均可见
['CPU','GPU']，iGPU 经 OpenCL/Level Zero（/dev/dxg）可用。容器内须挂
/dev/dxg + /usr/lib/wsl 并设 LD_LIBRARY_PATH=/usr/lib/wsl/lib（见 Dockerfile）。
device='GPU' 不可用时仍自动回退 CPU，不阻塞。
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


def _import_core():
    """兼容 OpenVINO ≥2024（openvino.Core）与旧版（openvino.runtime.Core）。"""
    try:
        from openvino import Core  # type: ignore
    except ImportError:  # pragma: no cover - 旧版回退路径
        from openvino.runtime import Core  # type: ignore
    return Core


class OpenVINOBackend:
    """openvino Core + compile_model 封装。"""

    def __init__(self, model_path: str | Path, device: str = "GPU") -> None:
        Core = _import_core()
        core = Core()
        available = core.available_devices
        log.info("OpenVINO 可用设备：%s", available)

        # device 自动回退（GPU 不在可用列表则退 CPU）
        self.device = device if device in available else "CPU"
        if self.device != device:
            log.warning("设备 %s 不可用，回退 CPU（可用：%s）", device, available)

        # OpenVINO 可直接读 ONNX，无需先转 IR
        model = core.read_model(str(model_path))
        self.compiled = core.compile_model(model, self.device)
        self.input_key = self.compiled.input(0)
        self._req = self.compiled.create_infer_request()

    def infer(self, wav: np.ndarray) -> np.ndarray:
        """输入 1D float32 波形，返回 1D 概率。"""
        self._req.infer({self.input_key: wav})
        out = self._req.output_tensors[0].data
        if out.ndim == 2:
            out = out[0]
        return out
