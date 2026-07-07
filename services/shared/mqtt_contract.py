"""
MQTT 消息契约 —— 所有微服务共用（见 docs/DESIGN.md §3）。

禁止在各服务内散落硬编码 topic 字符串。所有 topic 前缀、payload 字段、
QoS、retain 策略在此统一定义。
"""
from __future__ import annotations

# 顶层 topic 前缀
TOPIC_PREFIX = "babymonitor"

# QoS 约定
QOS_AT_LEAST_ONCE = 1
QOS_EXACTLY_ONCE = 2


def topic_status(camera_id: str, key: str) -> str:
    """状态 topic（RETAIN）。key: baby_in_bed / pose / crying / suffocation。"""
    return f"{TOPIC_PREFIX}/{camera_id}/status/{key}"


def topic_event(camera_id: str, key: str) -> str:
    """事件 topic（NO retain）。"""
    return f"{TOPIC_PREFIX}/{camera_id}/event/{key}"


def topic_alarm(camera_id: str, key: str) -> str:
    """报警 topic（RETAIN）。key: suffocation 等。"""
    return f"{TOPIC_PREFIX}/{camera_id}/alarm/{key}"


def topic_health(camera_id: str, service: str) -> str:
    """心跳/健康 topic（NO retain，每 15s 一条）。"""
    return f"{TOPIC_PREFIX}/{camera_id}/health/{service}"


def topic_stats(camera_id: str, service: str) -> str:
    """遥测 topic（可选，CPU/帧率/延迟）。"""
    return f"{TOPIC_PREFIX}/{camera_id}/stats/{service}"


def topic_watchdog() -> str:
    """系统级看门狗告警 topic（RETAIN）。"""
    return f"{TOPIC_PREFIX}/system/alarm/watchdog"


# HA MQTT Discovery topic 构造
def discovery_topic(component: str, camera_id: str, entity: str) -> str:
    """如 homeassistant/binary_sensor/nursery_cam_01/crying/config。"""
    return f"homeassistant/{component}/{camera_id}/{entity}/config"


# 心跳间隔与看门狗阈值（与 §3.1、§5.4.3 对齐）
HEARTBEAT_INTERVAL_SEC = 15
WATCHDOG_TIMEOUT_SEC = 60  # HA 端：3 次心跳未到即告警


# 服务标识
SERVICE_AUDIO_CRY = "audio-cry-detect"
SERVICE_ANTI_SUFFOCATION = "anti-suffocation"
SERVICE_FRIGATE = "frigate"


# 通用 payload 构造
def make_payload(
    camera_id: str,
    service: str,
    value: str,
    confidence: float | None = None,
    **metadata,
) -> dict:
    """构造统一 payload（见 §3.2）。timestamp 由调用方填或 mqtt_client 填。"""
    payload = {
        "camera_id": camera_id,
        "service": service,
        "value": value,
        "metadata": metadata,
    }
    if confidence is not None:
        payload["confidence"] = round(float(confidence), 4)
    return payload
