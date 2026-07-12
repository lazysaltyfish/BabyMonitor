"""
视频帧拉取（V2 scaffold，见 services/anti-suffocation/README.md）。

⚠️ V2 占位：独立从 RTSP 拉流（不复用 Frigate 内部缓存），按 ROI 裁剪，
   以可控帧率喂入周期推理。MVP 不启用。

职责：
- 用 OpenCV VideoCapture 维护持久 RTSP 连接（自动重连）；
- 每 inference.interval_sec 抓一帧，裁剪到 ROI bbox；
- 推断失败时返回 None（由 FSM 计入 unknown）。
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)


class FrameSource:
    def __init__(self, rtsp_url: str, roi_bbox: list[int],
                 interval_sec: float = 3.0) -> None:
        self.rtsp_url = rtsp_url
        self.roi_bbox = roi_bbox
        self.interval_sec = interval_sec
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def frames(self):
        """生成器：周期产出（裁剪后的 ROI 帧 BGR, ts）。V2 占位。"""
        raise NotImplementedError(
            "见 services/anti-suffocation/README.md：模型就绪后实现 OpenCV 拉流 + ROI 裁剪。"
        )
