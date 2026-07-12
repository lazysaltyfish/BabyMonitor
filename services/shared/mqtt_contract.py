"""
MQTT 消息契约 —— 所有微服务共用（见 docs/DESIGN.md 的「MQTT 输出契约」）。

禁止在各服务内散落硬编码 topic 字符串。所有 topic 前缀、payload 字段、
QoS、retain 策略在此统一定义。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MQTTContract:
    """按部署配置构造业务与 Home Assistant Discovery topics。"""

    topic_prefix: str = "babymonitor"
    discovery_prefix: str = "homeassistant"

    def __post_init__(self) -> None:
        object.__setattr__(self, "topic_prefix", self.topic_prefix.strip("/"))
        object.__setattr__(self, "discovery_prefix", self.discovery_prefix.strip("/"))

    def status(self, camera_id: str, key: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/status/{key}"

    def event(self, camera_id: str, key: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/event/{key}"

    def alarm(self, camera_id: str, key: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/alarm/{key}"

    def availability(self, camera_id: str, service: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/availability/{service}"

    def health(self, camera_id: str, service: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/health/{service}"

    def stats(self, camera_id: str, service: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/stats/{service}"

    def discovery(self, component: str, node: str, entity: str) -> str:
        return f"{self.discovery_prefix}/{component}/{node}/{entity}/config"


# QoS 约定
QOS_AT_LEAST_ONCE = 1


# 服务标识
SERVICE_AUDIO_CRY = "audio-cry-detect"


# 通用 payload 构造
def make_payload(
    camera_id: str,
    service: str,
    value: str,
    confidence: float | None = None,
    **metadata,
) -> dict:
    """构造统一 payload（见 docs/DESIGN.md 的「MQTT 输出契约」）。timestamp 由调用方填或 mqtt_client 填。"""
    payload = {
        "camera_id": camera_id,
        "service": service,
        "value": value,
        "metadata": metadata,
    }
    if confidence is not None:
        payload["confidence"] = round(float(confidence), 4)
    return payload
