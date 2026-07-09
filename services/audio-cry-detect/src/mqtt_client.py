"""
MQTT 客户端（见 docs/DESIGN.md §3、§5.2.5）。

职责：
- 维护与 Mosquitto 的连接（断线自动重连）；
- 注册 LWT（Last Will），异常断开时 broker 自动发 offline；
- 周期发布心跳到 health topic；
- 发布 crying 状态（RETAIN）+ HA MQTT Discovery 配置。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2] / "shared"))
import mqtt_contract as C  # noqa: E402

log = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


class MQTTClient:
    def __init__(
        self,
        host: str,
        port: int,
        user: str,
        password: str,
        client_id: str,
        camera_id: str,
        service: str,
        heartbeat_interval_sec: int = C.HEARTBEAT_INTERVAL_SEC,
    ) -> None:
        self.camera_id = camera_id
        self.service = service
        self.heartbeat_interval_sec = heartbeat_interval_sec
        self._stop = threading.Event()

        health_topic = C.topic_health(camera_id, service)
        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=False,
        )
        self._client.username_pw_set(user, password)
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        # LWT：异常断开时 broker 自动发布 offline。
        # retain=True：HA 重启后能读到最后的 online/offline 状态，而非空白（disconnected）。
        self._client.will_set(
            health_topic,
            payload=json.dumps(
                C.make_payload(camera_id, service, "offline", lwt=True)
            ),
            qos=C.QOS_AT_LEAST_ONCE,
            retain=True,
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._host, self._port = host, port

    # ------------------------------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            log.info("MQTT 已连接 %s:%d", self._host, self._port)
            self.publish_discovery()
        else:
            log.error("MQTT 连接失败，reason_code=%s", reason_code)

    def _on_disconnect(self, client, userdata, *args, **kwargs):
        log.warning("MQTT 断开，将自动重连")

    # ------------------------------------------------------------------
    def start(self) -> None:
        self._client.connect(self._host, self._port, keepalive=60)
        self._client.loop_start()
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._client.loop_stop()

    def _heartbeat_loop(self) -> None:
        topic = C.topic_health(self.camera_id, self.service)
        while not self._stop.is_set():
            try:
                self._client.publish(
                    topic,
                    payload=json.dumps(
                        C.make_payload(self.camera_id, self.service, "online",
                                       ts=_now_iso())
                    ),
                    qos=C.QOS_AT_LEAST_ONCE,
                    retain=True,   # 让 HA 重启后能恢复最后状态，而非 disconnected
                )
            except Exception:
                log.exception("心跳发布失败")
            self._stop.wait(self.heartbeat_interval_sec)

    # ------------------------------------------------------------------
    def publish_discovery(self) -> None:
        """发布 HA MQTT Discovery：crying + 健康状态实体。

        实体命名约定（HA 实体 ID 由 node_id + name slug 拼成）：
          - binary_sensor.{cam}_crying         啼哭状态
          - binary_sensor.bm_{service}_health  本服务健康（看门狗用）
        见 docs/DESIGN.md §3.3、§5.4.3。

        注意：HA 的 entity_id = {node}_{slugify(name)}，name 含中文时 slugify 成拼音，
        会导致 automations/dashboards 引用失效。故 name 用英文（slug 干净），
        中文显示名由用户在 HA 界面改 friendly_name。
        """
        cam = self.camera_id
        device = {
            "identifiers": [cam],
            "name": cam,
            "model": "BabyMonitor Camera",
        }

        # 1) crying 二进制传感器
        # payload 是 JSON {"value":"on"/"off",...}，须用 value_json.value 解析；
        # 旧写法用裸 value（整个消息字符串）永远匹配不到 "off"，导致 HA 恒显 ON/unknown。
        # 用 value_template 统一决定 ON/OFF，不再设 payload_on/off（二者与 template 互斥）。
        self._publish_one_discovery(
            "binary_sensor", cam, "crying",
            {
                "name": "crying",                       # 英文 → entity_id = {cam}_crying
                "uniq_id": f"{cam}_crying",
                "state_topic": C.topic_status(cam, "crying"),
                "value_template": "{{ 'ON' if value_json.value == 'on' else 'OFF' }}",
                "device_class": "sound",
                "device": device,
            },
        )

        # 2) 本服务健康（看门狗监听）
        # health topic 上有两类消息：心跳发 value=online（MQTT 活着），
        # health_loop 发 value=healthy/degraded（流+推理状态）。
        # online 和 healthy 都代表服务正常 → ON；只有 offline/disconnected → OFF。
        # HA 实体 ID = binary_sensor.bm_{service}_health
        health_node = "bm"
        self._publish_one_discovery(
            "binary_sensor", health_node, f"{self.service}_health",
            {
                "name": f"{self.service}_health",       # 英文 → entity_id = bm_{service}_health
                "uniq_id": f"bm_{self.service}_health",
                "state_topic": C.topic_health(cam, self.service),
                "value_template": "{{ 'OFF' if value_json.value in ('offline','disconnected') else 'ON' }}",
                "device_class": "connectivity",
                "device": {
                    "identifiers": ["babymonitor_system"],
                    "name": "BabyMonitor",
                },
            },
        )

    def _publish_one_discovery(self, component, node, obj_id, cfg) -> None:
        self._client.publish(
            C.discovery_topic(component, node, obj_id),
            payload=json.dumps(cfg),
            qos=C.QOS_AT_LEAST_ONCE,
            retain=True,
        )

    def publish_crying(self, is_crying: bool, confidence: float | None = None) -> None:
        topic = C.topic_status(self.camera_id, "crying")
        value = "on" if is_crying else "off"
        payload = C.make_payload(
            self.camera_id, self.service, value,
            confidence=confidence, kind="crying",
        )
        payload["timestamp"] = _now_iso()
        self._client.publish(
            topic, payload=json.dumps(payload),
            qos=C.QOS_AT_LEAST_ONCE, retain=True,
        )
        # 同时发一条事件（不带 retain，便于历史回放）
        if is_crying:
            self._client.publish(
                C.topic_event(self.camera_id, "crying"),
                payload=json.dumps(payload),
                qos=C.QOS_AT_LEAST_ONCE,
            )

    def publish_state(self, state: str, **metadata) -> None:
        """通用状态发布（如 audio degraded/healthy）。写到 health topic（与心跳同 topic）。

        metadata 会原样放进 payload（如 stream_state/inference_stale），
        不会再被 make_payload 包一层 metadata（修复旧的 metadata:{metadata:{...}} 双重嵌套）。
        """
        topic = C.topic_health(self.camera_id, self.service)
        payload = C.make_payload(self.camera_id, self.service, state)
        if metadata:
            payload["metadata"] = metadata
        payload["timestamp"] = _now_iso()
        # retain=True：与心跳保持一致，HA 重启后能恢复最后状态
        self._client.publish(
            topic, payload=json.dumps(payload),
            qos=C.QOS_AT_LEAST_ONCE, retain=True,
        )
