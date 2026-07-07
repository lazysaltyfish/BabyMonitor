"""
MQTT 客户端（与音频微服务同构，发布 pose + suffocation alarm + discovery）。
见 docs/DESIGN.md §6、§3。
⚠️ V2 占位：复用音频微服务的 MQTTClient 模式；模型就绪后启用。
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


class AntiSuffocationMQTTClient:
    def __init__(self, *args, **kwargs) -> None:
        raise NotImplementedError(
            "见 docs/DESIGN.md §6：参考 services/audio-cry-detect/src/mqtt_client.py "
            "实现，发布 pose（sensor）+ suffocation_alarm（binary_sensor，RETAIN）+ discovery。"
        )
