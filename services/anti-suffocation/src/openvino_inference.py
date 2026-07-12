"""
OpenVINO 推理（V2 scaffold，见 services/anti-suffocation/README.md）。

⚠️ 这是 V2 占位实现：实际逻辑需在自训模型（face_up/face_down/covered）完成后填充。
   训练与数据要求见 services/anti-suffocation/README.md 的「研究与交付门槛」。

职责：
- 加载 OpenVINO IR（.xml + .bin），优先 iGPU（device=GPU），无 iGPU 回退 CPU；
- 对裁剪后的 ROI 帧做推理，返回检测框 + 类别 + 置信度；
- 周期调用（每 interval_sec），**不依赖 Motion**。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class Detection:
    label: str
    confidence: float
    bbox: tuple[float, float, float, float]  # x1,y1,x2,y2


class OpenVINOInference:
    def __init__(self, model_xml: str, model_bin: str, device: str = "GPU",
                 input_size=(640, 640), conf_threshold: float = 0.4,
                 iou_threshold: float = 0.5) -> None:
        self.device = device
        self.input_size = input_size
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        # ---- V2 占位：模型训练完成后启用 ----
        try:
            from openvino.runtime import Core  # type: ignore
            core = Core()
            available = core.available_devices
            log.info("OpenVINO 可用设备：%s", available)
            if device not in available:
                log.warning("设备 %s 不可用，回退 CPU（可用：%s）", device, available)
                self.device = "CPU"
            # self.model = core.read_model(model_xml, model_bin)
            # self.compiled = core.compile_model(self.model, self.device)
            # 上述加载在模型就绪后启用；当前抛占位提示
            raise NotImplementedError(
                "防窒息模型尚未训练完成。请见 services/anti-suffocation/README.md "
                "完成数据采集与 YOLO 训练，导出 OpenVINO IR 后启用此模块。"
            )
        except ImportError:
            log.warning("openvino 未安装（V2 占位模式，仅打印）")

    def infer(self, frame_bgr):
        """输入 BGR 帧（已裁剪到 ROI），返回 Detection 列表。V2 占位返回空。"""
        raise NotImplementedError("见 services/anti-suffocation/README.md：模型训练完成后实现")
