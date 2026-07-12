"""
睡姿分类（V2 scaffold，见 services/anti-suffocation/README.md）。

⚠️ V2 占位：把 OpenVINO 检测结果聚合为单帧姿态标签。

召回优先：face_down / covered 宁误报不漏报。
unknown：婴儿不在床/检测失败 —— **不视为安全**（FSM 会复位 CLEAR，但
应同时提示「需人工确认」）。
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

POSE_FACE_UP = "face_up"
POSE_FACE_DOWN = "face_down"
POSE_COVERED = "covered"
POSE_UNKNOWN = "unknown"


def classify(detections, danger_classes: list[str]) -> str:
    """
    输入 Detection 列表，返回最可能的单帧姿态。
    召回优先：若存在危险类检测且置信达标，直接返回危险类。
    """
    raise NotImplementedError(
        "见 services/anti-suffocation/README.md：模型就绪后实现类别聚合。"
    )
