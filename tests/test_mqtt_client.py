"""mqtt_client 单测（见 docs/DESIGN.md §3、§5.2.5）。

mock 掉 paho.mqtt.client，验证：
- 构造时注册 LWT（will_set）到 health topic；
- on_connect 后发布 HA Discovery；
- publish_crying 发布到正确 topic + RETAIN + payload schema；
- 心跳循环发布到 health topic。
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest


def payload_from_call(call):
    args, kwargs = call
    raw = args[1] if len(args) > 1 else kwargs["payload"]
    return json.loads(raw)


@pytest.fixture
def mock_mqtt(monkeypatch):
    """mock paho.mqtt.client.Client，捕获所有 publish/will_set 调用。"""
    fake_client = MagicMock()
    fake_client.publish = MagicMock()
    fake_client.will_set = MagicMock()
    fake_client.connect = MagicMock()
    fake_client.loop_start = MagicMock()
    fake_client.loop_stop = MagicMock()

    # patch mqtt_client 模块内 import 的 paho
    import src.mqtt_client as mc
    monkeypatch.setattr(mc.mqtt, "Client", lambda *a, **k: fake_client)
    return fake_client


def make_client(mock_client, camera_id="nursery_cam_01", service="audio-cry-detect"):
    import src.mqtt_client as mc
    return mc.MQTTClient(
        host="mosquitto", port=1883, user="u", password="p",
        client_id="test", camera_id=camera_id, service=service,
        heartbeat_interval_sec=999,  # 不触发心跳循环干扰
    )


class TestLWTRegistration:
    def test_lwt_set_on_health_topic(self, mock_mqtt):
        make_client(mock_mqtt)
        mock_mqtt.will_set.assert_called_once()
        args, kwargs = mock_mqtt.will_set.call_args
        topic = args[0] if args else kwargs["topic"]
        assert topic == "babymonitor/nursery_cam_01/health/audio-cry-detect"
        # payload 含 offline + lwt 标记
        payload = payload_from_call(mock_mqtt.will_set.call_args)
        assert payload["value"] == "offline"
        assert payload["metadata"]["lwt"] is True

    def test_lwt_retain_false(self, mock_mqtt):
        make_client(mock_mqtt)
        _, kwargs = mock_mqtt.will_set.call_args
        assert kwargs.get("retain", False) is False


class TestDiscovery:
    def test_on_connect_publishes_discovery(self, mock_mqtt):
        client = make_client(mock_mqtt)
        # 触发 on_connect 回调（模拟连接成功）
        client._on_connect(mock_mqtt, None, None, 0, None)
        publish_calls = [c for c in mock_mqtt.publish.call_args_list]
        assert len(publish_calls) >= 1
        # 找 discovery topic
        found = False
        for c in publish_calls:
            args, kwargs = c
            topic = args[0] if args else kwargs.get("topic")
            if "homeassistant/binary_sensor" in topic and "/crying/config" in topic:
                cfg = payload_from_call(c)
                assert cfg["uniq_id"] == "nursery_cam_01_crying"
                assert cfg["device_class"] == "sound"
                assert kwargs.get("retain") is True
                found = True
        assert found, "未发布 crying discovery"

    def test_on_connect_publishes_both_crying_and_health(self, mock_mqtt):
        """连接成功时应同时发布 crying + 服务健康两个 discovery（看门狗依赖后者）。"""
        client = make_client(mock_mqtt)
        client._on_connect(mock_mqtt, None, None, 0, None)
        topics = [c.args[0] for c in mock_mqtt.publish.call_args_list]
        assert any("/crying/config" in t for t in topics)
        assert any("audio-cry-detect_health/config" in t for t in topics), \
            "未发布健康 discovery（看门狗会失效）"

    def test_health_discovery_uses_connectivity_class(self, mock_mqtt):
        """健康实体用 device_class=connectivity，online=ON/offline=OFF。"""
        client = make_client(mock_mqtt)
        client._on_connect(mock_mqtt, None, None, 0, None)
        for c in mock_mqtt.publish.call_args_list:
            if "health/config" in c.args[0]:
                cfg = payload_from_call(c)
                assert cfg["device_class"] == "connectivity"
                assert "ON" in cfg["value_template"]
                return
        assert False, "未找到 health discovery"

    def test_on_connect_failure_no_discovery(self, mock_mqtt):
        client = make_client(mock_mqtt)
        client._on_connect(mock_mqtt, None, None, 5, None)  # reason_code != 0
        mock_mqtt.publish.assert_not_called()


class TestPublishCrying:
    def test_publish_on_retained(self, mock_mqtt):
        client = make_client(mock_mqtt)
        client.publish_crying(True, confidence=0.92)
        mock_mqtt.publish.assert_called()
        call = mock_mqtt.publish.call_args_list[0]
        args, kwargs = call
        topic = args[0]
        assert topic == "babymonitor/nursery_cam_01/status/crying"
        assert kwargs["retain"] is True
        payload = payload_from_call(call)
        assert payload["value"] == "on"
        assert payload["confidence"] == 0.92
        assert "timestamp" in payload

    def test_publish_off(self, mock_mqtt):
        client = make_client(mock_mqtt)
        client.publish_crying(False)
        call = mock_mqtt.publish.call_args_list[0]
        payload = payload_from_call(call)
        assert payload["value"] == "off"

    def test_publish_on_also_emits_event(self, mock_mqtt):
        """crying ON 同时发一条 event（不带 retain），便于历史回放。"""
        client = make_client(mock_mqtt)
        client.publish_crying(True, confidence=0.9)
        topics = [c.args[0] for c in mock_mqtt.publish.call_args_list]
        assert "babymonitor/nursery_cam_01/status/crying" in topics
        assert "babymonitor/nursery_cam_01/event/crying" in topics

    def test_publish_off_does_not_emit_event(self, mock_mqtt):
        client = make_client(mock_mqtt)
        client.publish_crying(False)
        topics = [c.args[0] for c in mock_mqtt.publish.call_args_list]
        # 仅 status，无 event
        assert all("/event/" not in t for t in topics)


class TestHeartbeat:
    def test_heartbeat_publishes_to_health_topic(self, mock_mqtt, monkeypatch):
        import src.mqtt_client as mc
        client = mc.MQTTClient(
            host="h", port=1883, user="u", password="p",
            client_id="t", camera_id="cam1", service="audio-cry-detect",
            heartbeat_interval_sec=999,
        )

        waits = []

        def stop_after_first_heartbeat(timeout):
            waits.append(timeout)
            client._stop.set()
            return True

        # 手动调一次心跳（不走线程，避免时序），等待点由测试主动停住。
        monkeypatch.setattr(client._stop, "wait", stop_after_first_heartbeat)
        import mqtt_contract as C
        client._client.publish.reset_mock()
        client._heartbeat_loop()
        topic = client._client.publish.call_args.args[0]
        assert topic == C.topic_health("cam1", "audio-cry-detect")
        assert client._client.publish.call_count == 1
        assert waits == [999]
