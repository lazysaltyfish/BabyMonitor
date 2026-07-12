"""Audio cry detection MQTT transport and Home Assistant discovery."""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2] / "shared"))
import mqtt_contract as C  # noqa: E402

log = logging.getLogger(__name__)
STOP_PUBLISH_TIMEOUT_SEC = 5.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


class MQTTPublishError(RuntimeError):
    """A paho publish request that was not accepted successfully."""

    def __init__(self, topic: str, rc) -> None:
        self.topic = topic
        self.rc = rc
        super().__init__(
            f"MQTT publish failed for {topic}: "
            f"rc={rc} ({mqtt.error_string(rc)})"
        )


class MQTTClient:
    """Publish service availability, health, state, events, and diagnostics."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        camera_id: str,
        service: str,
        contract: C.MQTTContract,
        tls: bool = False,
        ca_cert: str | None = None,
    ) -> None:
        self.camera_id = camera_id
        self.service = service
        self.contract = contract
        self._latest_crying = False
        self._stopping = False
        self._host = host
        self._port = port

        client_id = f"babymonitor-{camera_id}-{service}"
        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            clean_session=True,
        )
        self._client.username_pw_set(username, password)
        if tls:
            self._client.tls_set(ca_certs=ca_cert)
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.will_set(
            contract.availability(camera_id, service),
            payload="offline",
            qos=C.QOS_AT_LEAST_ONCE,
            retain=True,
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            log.info("MQTT 已连接 %s:%d", self._host, self._port)
            marked_online = False
            try:
                self.publish_discovery()
                self._publish_availability("online")
                marked_online = True
                self._publish_crying_state(emit_event=False)
            except Exception as error:
                log.exception("MQTT 上线发布失败")
                can_rollback = (
                    marked_online
                    and not (
                        isinstance(error, MQTTPublishError)
                        and error.rc == mqtt.MQTT_ERR_NO_CONN
                    )
                    and self._client.is_connected()
                )
                if can_rollback:
                    try:
                        self._publish_availability("offline")
                    except Exception:
                        log.exception("MQTT 上线回滚失败")
        else:
            log.error("MQTT 连接失败，reason_code=%s", reason_code)

    def _on_disconnect(self, client, userdata, *args, **kwargs):
        if self._stopping:
            log.info("MQTT 已主动断开")
        else:
            log.warning("MQTT 断开，将自动重连")

    def start(self) -> None:
        self._stopping = False
        self._client.connect_async(self._host, self._port, keepalive=60)
        self._client.loop_start()

    def stop(self) -> None:
        self._stopping = True
        failure: BaseException | None = None
        try:
            try:
                info = self._publish_availability("offline")
                info.wait_for_publish(timeout=STOP_PUBLISH_TIMEOUT_SEC)
                if not info.is_published():
                    raise TimeoutError("MQTT offline publish timed out")
            except BaseException as error:
                failure = error
        finally:
            try:
                self._client.disconnect()
            except BaseException as error:
                log.exception("MQTT 停止清理失败: disconnect")
                if failure is None:
                    failure = error
            try:
                self._client.loop_stop()
            except BaseException as error:
                log.exception("MQTT 停止清理失败: loop_stop")
                if failure is None:
                    failure = error
        if failure is not None:
            raise failure

    def _publish(self, topic: str, *, payload: str, retain: bool):
        info = self._client.publish(
            topic,
            payload=payload,
            qos=C.QOS_AT_LEAST_ONCE,
            retain=retain,
        )
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise MQTTPublishError(topic, info.rc)
        return info

    def _publish_availability(self, value: str):
        return self._publish(
            self.contract.availability(self.camera_id, self.service),
            payload=value,
            retain=True,
        )

    def publish_discovery(self) -> None:
        """Publish retained Home Assistant discovery for service entities."""
        cam = self.camera_id
        service = self.service
        availability_topic = self.contract.availability(cam, service)
        stats_topic = self.contract.stats(cam, service)
        device = {
            "identifiers": [cam],
            "name": cam,
            "model": "BabyMonitor Camera",
        }
        available = {
            "availability_topic": availability_topic,
            "payload_available": "online",
            "payload_not_available": "offline",
        }

        self._publish(
            self.contract.discovery("binary_sensor", cam, "crying"),
            payload="",
            retain=True,
        )
        self._publish_one_discovery(
            "binary_sensor",
            cam,
            f"{service}_crying",
            {
                "name": "crying",
                "uniq_id": f"{cam}_{service}_crying",
                "state_topic": self.contract.status(cam, "crying"),
                "value_template": "{{ 'ON' if value_json.value == 'on' else 'OFF' }}",
                "device_class": "sound",
                "device": device,
                **available,
            },
        )
        self._publish_one_discovery(
            "binary_sensor",
            cam,
            f"{service}_availability",
            {
                "name": f"{service} availability",
                "uniq_id": f"{cam}_{service}_availability",
                "state_topic": availability_topic,
                "payload_on": "online",
                "payload_off": "offline",
                "device_class": "connectivity",
                "entity_category": "diagnostic",
                "device": device,
            },
        )
        self._publish_one_discovery(
            "sensor",
            cam,
            f"{service}_health",
            {
                "name": f"{service} health",
                "uniq_id": f"{cam}_{service}_health",
                "state_topic": self.contract.health(cam, service),
                "value_template": "{{ value_json.value }}",
                "expire_after": 60,
                "entity_category": "diagnostic",
                "device": device,
                **available,
            },
        )
        self._publish_one_discovery(
            "sensor",
            cam,
            f"{service}_confidence",
            {
                "name": f"{service} confidence",
                "uniq_id": f"{cam}_{service}_confidence",
                "state_topic": stats_topic,
                "value_template": "{{ value_json.latest_confidence }}",
                "entity_category": "diagnostic",
                "device": device,
                **available,
            },
        )
        self._publish_one_discovery(
            "sensor",
            cam,
            f"{service}_last_inference",
            {
                "name": f"{service} last inference",
                "uniq_id": f"{cam}_{service}_last_inference",
                "state_topic": stats_topic,
                "value_template": "{{ value_json.last_inference_at }}",
                "device_class": "timestamp",
                "entity_category": "diagnostic",
                "device": device,
                **available,
            },
        )

    def _publish_one_discovery(self, component, node, entity, config) -> None:
        self._publish(
            self.contract.discovery(component, node, entity),
            payload=json.dumps(config),
            retain=True,
        )

    def publish_crying(self, is_crying: bool, confidence: float | None = None) -> None:
        self._latest_crying = is_crying
        self._publish_crying_state(confidence=confidence, emit_event=is_crying)

    def _publish_crying_state(
        self,
        *,
        confidence: float | None = None,
        emit_event: bool,
    ) -> None:
        value = "on" if self._latest_crying else "off"
        payload = C.make_payload(
            self.camera_id,
            self.service,
            value,
            confidence=confidence,
            kind="crying",
        )
        payload["timestamp"] = _now_iso()
        encoded = json.dumps(payload)
        self._publish(
            self.contract.status(self.camera_id, "crying"),
            payload=encoded,
            retain=True,
        )
        if emit_event:
            self._publish(
                self.contract.event(self.camera_id, "crying"),
                payload=encoded,
                retain=False,
            )

    def publish_health(
        self,
        state: str,
        *,
        latest_confidence: float | None,
        last_inference_at: str | None,
        **metadata,
    ) -> None:
        health = C.make_payload(self.camera_id, self.service, state, **metadata)
        health["timestamp"] = _now_iso()
        self._publish(
            self.contract.health(self.camera_id, self.service),
            payload=json.dumps(health),
            retain=False,
        )
        stats = {
            "camera_id": self.camera_id,
            "service": self.service,
            "timestamp": _now_iso(),
            "latest_confidence": latest_confidence,
            "last_inference_at": last_inference_at,
        }
        self._publish(
            self.contract.stats(self.camera_id, self.service),
            payload=json.dumps(stats),
            retain=False,
        )
