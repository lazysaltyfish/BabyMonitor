"""MQTT 客户端边界行为测试。"""
from __future__ import annotations

import json
import logging
from unittest.mock import MagicMock

import paho.mqtt.client as mqtt
import pytest

import mqtt_contract as C


def make_publish_info(*, rc=mqtt.MQTT_ERR_SUCCESS, published=True):
    info = MagicMock(spec=mqtt.MQTTMessageInfo)
    info.rc = rc
    info.is_published.return_value = published
    return info


def payload_from_call(call):
    raw = call.args[1] if len(call.args) > 1 else call.kwargs["payload"]
    return json.loads(raw)


@pytest.fixture
def mock_mqtt(monkeypatch):
    """只替换网络边界，保留 MQTTClient 的真实发布逻辑。"""
    fake_client = MagicMock()
    factory = MagicMock(return_value=fake_client)
    publish_infos = []

    def successful_publish(*args, **kwargs):
        info = make_publish_info()
        publish_infos.append(info)
        return info

    fake_client.publish.side_effect = successful_publish

    import src.mqtt_client as mc

    monkeypatch.setattr(mc.mqtt, "Client", factory)
    fake_client.factory = factory
    fake_client.publish_infos = publish_infos
    return fake_client


def make_client(
    mock_mqtt,
    *,
    camera_id="nursery_cam_01",
    service="audio-cry-detect",
    tls=False,
    ca_cert=None,
    contract=None,
):
    import src.mqtt_client as mc

    return mc.MQTTClient(
        host="mosquitto",
        port=1883,
        username="u",
        password="p",
        camera_id=camera_id,
        service=service,
        contract=contract or C.MQTTContract(),
        tls=tls,
        ca_cert=ca_cert,
    )


def test_client_id_is_unique_per_camera_and_service(mock_mqtt):
    make_client(mock_mqtt, camera_id="cam-a", service="audio-cry-detect")
    assert mock_mqtt.factory.call_args.kwargs["client_id"] == (
        "babymonitor-cam-a-audio-cry-detect"
    )


def test_lwt_uses_separate_retained_availability_topic(mock_mqtt):
    make_client(mock_mqtt)
    topic = mock_mqtt.will_set.call_args.args[0]
    kwargs = mock_mqtt.will_set.call_args.kwargs
    assert topic.endswith("/availability/audio-cry-detect")
    assert kwargs["payload"] == "offline"
    assert kwargs["qos"] == C.QOS_AT_LEAST_ONCE
    assert kwargs["retain"] is True


def test_tls_uses_system_or_private_ca(mock_mqtt):
    make_client(mock_mqtt, tls=True, ca_cert="/run/ca.pem")
    mock_mqtt.tls_set.assert_called_once_with(ca_certs="/run/ca.pem")


def test_tls_uses_system_ca_when_private_ca_is_omitted(mock_mqtt):
    make_client(mock_mqtt, tls=True)
    mock_mqtt.tls_set.assert_called_once_with(ca_certs=None)


def test_successful_connect_publishes_online_discovery_and_initial_off(mock_mqtt):
    client = make_client(mock_mqtt)
    client._on_connect(client._client, None, None, 0)

    calls = client._client.publish.call_args_list
    topics = [call.args[0] for call in calls]
    availability_index = next(
        i for i, topic in enumerate(topics)
        if topic.endswith("/availability/audio-cry-detect")
    )
    status_index = next(
        i for i, topic in enumerate(topics) if topic.endswith("/status/crying")
    )

    assert any(topic.endswith("/config") for topic in topics[:availability_index])
    assert calls[availability_index].kwargs["payload"] == "online"
    assert calls[availability_index].kwargs["retain"] is True
    assert payload_from_call(calls[status_index])["value"] == "off"
    assert calls[status_index].kwargs["retain"] is True
    assert availability_index < status_index


def test_failed_connect_does_not_publish(mock_mqtt):
    client = make_client(mock_mqtt)
    client._on_connect(client._client, None, None, 5)
    mock_mqtt.publish.assert_not_called()


def test_reconnect_republishes_latest_crying_without_duplicate_event(mock_mqtt):
    client = make_client(mock_mqtt)
    client.publish_crying(True, confidence=0.91)
    client._client.publish.reset_mock()

    client._on_connect(client._client, None, None, 0)

    calls = client._client.publish.call_args_list
    status_call = next(c for c in calls if c.args[0].endswith("/status/crying"))
    assert payload_from_call(status_call)["value"] == "on"
    assert not any("/event/" in call.args[0] for call in calls)


def test_publish_crying_on_retains_state_and_emits_nonretained_event(mock_mqtt):
    client = make_client(mock_mqtt)
    client.publish_crying(True, confidence=0.92)

    status_call = next(
        call for call in mock_mqtt.publish.call_args_list
        if call.args[0].endswith("/status/crying")
    )
    event_call = next(
        call for call in mock_mqtt.publish.call_args_list
        if call.args[0].endswith("/event/crying")
    )
    payload = payload_from_call(status_call)
    assert status_call.kwargs["retain"] is True
    assert payload["value"] == "on"
    assert payload["confidence"] == 0.92
    assert "timestamp" in payload
    assert event_call.kwargs.get("retain", False) is False


def test_publish_crying_off_does_not_emit_event(mock_mqtt):
    client = make_client(mock_mqtt)
    client.publish_crying(False)
    assert not any(
        "/event/" in call.args[0]
        for call in mock_mqtt.publish.call_args_list
    )


def test_health_is_not_retained_and_has_no_online_heartbeat(mock_mqtt):
    client = make_client(mock_mqtt)
    client.publish_health(
        "degraded",
        latest_confidence=0.2,
        last_inference_at="2026-07-12T00:00:00Z",
        reason="stale",
    )

    health_call = next(
        call for call in client._client.publish.call_args_list
        if "/health/" in call.args[0]
    )
    stats_call = next(
        call for call in client._client.publish.call_args_list
        if "/stats/" in call.args[0]
    )
    health = payload_from_call(health_call)
    stats = payload_from_call(stats_call)
    assert health_call.kwargs["retain"] is False
    assert health["value"] == "degraded"
    assert health["metadata"]["reason"] == "stale"
    assert stats_call.kwargs["retain"] is False
    assert stats["latest_confidence"] == 0.2
    assert stats["last_inference_at"] == "2026-07-12T00:00:00Z"
    assert all(call.kwargs.get("payload") != "online" for call in mock_mqtt.publish.call_args_list)


def test_discovery_uses_availability_and_health_expiry(mock_mqtt):
    client = make_client(mock_mqtt)
    client.publish_discovery()

    configs = [
        payload_from_call(call)
        for call in client._client.publish.call_args_list
        if call.args[0].endswith("/config") and call.kwargs["payload"]
    ]
    assert len(configs) == 5
    health = next(cfg for cfg in configs if cfg.get("uniq_id", "").endswith("_health"))
    assert health["availability_topic"].endswith(
        "/availability/audio-cry-detect"
    )
    assert health["expire_after"] == 60
    assert health["entity_category"] == "diagnostic"


def test_discovery_contains_availability_and_diagnostic_entities(mock_mqtt):
    client = make_client(mock_mqtt)
    client.publish_discovery()

    calls = client._client.publish.call_args_list
    configs = {
        payload_from_call(call)["uniq_id"]: payload_from_call(call)
        for call in calls
        if call.kwargs["payload"]
    }
    crying = configs["nursery_cam_01_audio-cry-detect_crying"]
    availability = configs["nursery_cam_01_audio-cry-detect_availability"]
    confidence = configs["nursery_cam_01_audio-cry-detect_confidence"]
    last_inference = configs["nursery_cam_01_audio-cry-detect_last_inference"]
    availability_topic = "babymonitor/nursery_cam_01/availability/audio-cry-detect"

    assert crying["availability_topic"] == availability_topic
    assert availability["state_topic"] == availability_topic
    assert availability["device_class"] == "connectivity"
    for diagnostic in (confidence, last_inference):
        assert diagnostic["entity_category"] == "diagnostic"
        assert diagnostic["availability_topic"] == availability_topic
    assert all(call.kwargs["retain"] is True for call in calls)


def test_discovery_replaces_legacy_crying_identity_with_service_scoped_identity(
    mock_mqtt,
):
    client = make_client(mock_mqtt)

    client.publish_discovery()

    calls = client._client.publish.call_args_list
    legacy_topic = "homeassistant/binary_sensor/nursery_cam_01/crying/config"
    new_topic = (
        "homeassistant/binary_sensor/nursery_cam_01/"
        "audio-cry-detect_crying/config"
    )
    legacy = next(call for call in calls if call.args[0] == legacy_topic)
    current = next(call for call in calls if call.args[0] == new_topic)
    assert legacy.kwargs["payload"] == ""
    assert legacy.kwargs["retain"] is True
    assert calls.index(legacy) < calls.index(current)
    assert payload_from_call(current)["uniq_id"] == (
        "nursery_cam_01_audio-cry-detect_crying"
    )


def test_configured_contract_drives_every_published_topic(mock_mqtt):
    contract = C.MQTTContract("family/baby", "custom-ha")
    client = make_client(mock_mqtt, contract=contract)
    client.publish_discovery()
    client.publish_crying(True)
    client.publish_health("healthy", latest_confidence=0.8, last_inference_at=None)

    topics = [call.args[0] for call in mock_mqtt.publish.call_args_list]
    assert all(
        topic.startswith(("family/baby/", "custom-ha/")) for topic in topics
    )


def test_start_queues_async_connect_and_starts_network_loop(mock_mqtt):
    client = make_client(mock_mqtt)
    client.start()
    mock_mqtt.connect_async.assert_called_once_with(
        "mosquitto", 1883, keepalive=60
    )
    mock_mqtt.connect.assert_not_called()
    mock_mqtt.loop_start.assert_called_once_with()


def test_stop_publishes_offline_disconnects_and_stops_loop(mock_mqtt):
    client = make_client(mock_mqtt)
    client.stop()

    offline = mock_mqtt.publish.call_args_list[0]
    assert offline.args[0].endswith("/availability/audio-cry-detect")
    assert offline.kwargs["payload"] == "offline"
    assert offline.kwargs["retain"] is True
    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_non_success_publish_rc_is_raised(mock_mqtt):
    failed = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = failed
    client = make_client(mock_mqtt)

    with pytest.raises(RuntimeError, match="MQTT publish failed") as raised:
        client.publish_crying(False)

    assert getattr(raised.value, "rc", None) == mqtt.MQTT_ERR_NO_CONN


def test_stop_waits_for_offline_publish_with_a_timeout(mock_mqtt):
    client = make_client(mock_mqtt)

    client.stop()

    offline_info = mock_mqtt.publish_infos[0]
    offline_info.wait_for_publish.assert_called_once()
    timeout = offline_info.wait_for_publish.call_args.kwargs["timeout"]
    assert 0 < timeout < 60


def test_stop_cleans_up_when_publish_raises(mock_mqtt):
    mock_mqtt.publish.side_effect = RuntimeError("publish exploded")
    client = make_client(mock_mqtt)

    with pytest.raises(RuntimeError, match="publish exploded"):
        client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_cleans_up_when_publish_rc_fails(mock_mqtt):
    failed = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = failed
    client = make_client(mock_mqtt)

    with pytest.raises(RuntimeError, match="MQTT publish failed"):
        client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_cleans_up_when_wait_for_publish_raises(mock_mqtt):
    info = make_publish_info()
    info.wait_for_publish.side_effect = RuntimeError("ack failed")
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = info
    client = make_client(mock_mqtt)

    with pytest.raises(RuntimeError, match="ack failed"):
        client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_reports_bounded_publish_timeout_and_cleans_up(mock_mqtt):
    info = make_publish_info(published=False)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = info
    client = make_client(mock_mqtt)

    with pytest.raises(TimeoutError, match="offline"):
        client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_stops_loop_when_disconnect_raises(mock_mqtt):
    mock_mqtt.disconnect.side_effect = RuntimeError("disconnect failed")
    client = make_client(mock_mqtt)

    with pytest.raises(RuntimeError, match="disconnect failed"):
        client.stop()

    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_preserves_publish_failure_when_cleanup_also_fails(
    mock_mqtt, caplog
):
    failed = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = failed
    mock_mqtt.disconnect.side_effect = RuntimeError("disconnect failed")
    mock_mqtt.loop_stop.side_effect = RuntimeError("loop stop failed")
    client = make_client(mock_mqtt)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        with pytest.raises(RuntimeError, match="MQTT publish failed") as raised:
            client.stop()

    assert getattr(raised.value, "rc", None) == mqtt.MQTT_ERR_NO_CONN
    assert caplog.text.count("MQTT 停止清理失败") == 2


def test_expected_disconnect_does_not_log_reconnect_warning(mock_mqtt, caplog):
    client = make_client(mock_mqtt)
    client.stop()

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="src.mqtt_client"):
        client._on_disconnect(mock_mqtt, None, None, 0, None)

    assert "将自动重连" not in caplog.text


def test_connect_logs_discovery_publish_failure_without_marking_online(
    mock_mqtt, caplog
):
    failed = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = failed
    client = make_client(mock_mqtt)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    topics = [call.args[0] for call in mock_mqtt.publish.call_args_list]
    assert len(topics) == 1
    assert topics[0].endswith("/config")
    assert not any("/availability/" in topic for topic in topics)
    assert "MQTT 上线发布失败" in caplog.text


def test_connect_logs_availability_failure_without_publishing_state(
    mock_mqtt, caplog
):
    successful_discovery = [make_publish_info() for _ in range(6)]
    failed_availability = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.publish.side_effect = [*successful_discovery, failed_availability]
    client = make_client(mock_mqtt)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    topics = [call.args[0] for call in mock_mqtt.publish.call_args_list]
    assert len(topics) == 7
    assert topics[-1].endswith("/availability/audio-cry-detect")
    assert not any(topic.endswith("/status/crying") for topic in topics)
    assert "MQTT 上线发布失败" in caplog.text


def test_connect_does_not_queue_offline_rollback_after_state_loses_connection(
    mock_mqtt, caplog
):
    successful_discovery = [make_publish_info() for _ in range(6)]
    online = make_publish_info()
    failed_state = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.is_connected.return_value = True
    mock_mqtt.publish.side_effect = [
        *successful_discovery,
        online,
        failed_state,
    ]
    client = make_client(mock_mqtt)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    calls = mock_mqtt.publish.call_args_list
    assert len(calls) == 8
    assert calls[-1].args[0].endswith("/status/crying")
    availability_payloads = [
        call.kwargs["payload"]
        for call in calls
        if "/availability/" in call.args[0]
    ]
    assert availability_payloads == ["online"]
    assert "MQTT 上线发布失败" in caplog.text


def test_connect_does_not_rollback_non_connection_error_when_disconnected(
    mock_mqtt, caplog
):
    successful_discovery = [make_publish_info() for _ in range(6)]
    online = make_publish_info()
    failed_state = make_publish_info(rc=mqtt.MQTT_ERR_QUEUE_SIZE)
    mock_mqtt.is_connected.return_value = False
    mock_mqtt.publish.side_effect = [
        *successful_discovery,
        online,
        failed_state,
    ]
    client = make_client(mock_mqtt)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    calls = mock_mqtt.publish.call_args_list
    assert len(calls) == 8
    assert calls[-1].args[0].endswith("/status/crying")
    assert "MQTT 上线发布失败" in caplog.text


def test_connect_rolls_back_non_connection_error_while_still_connected(
    mock_mqtt, caplog
):
    successful_discovery = [make_publish_info() for _ in range(6)]
    online = make_publish_info()
    failed_state = make_publish_info(rc=mqtt.MQTT_ERR_QUEUE_SIZE)
    offline = make_publish_info()
    mock_mqtt.is_connected.return_value = True
    mock_mqtt.publish.side_effect = [
        *successful_discovery,
        online,
        failed_state,
        offline,
    ]
    client = make_client(mock_mqtt)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    calls = mock_mqtt.publish.call_args_list
    assert calls[-2].args[0].endswith("/status/crying")
    assert calls[-1].args[0].endswith("/availability/audio-cry-detect")
    assert calls[-1].kwargs["payload"] == "offline"
    assert calls[-1].kwargs["retain"] is True
    assert "MQTT 上线发布失败" in caplog.text


def test_connect_logs_rollback_failure_without_hiding_state_failure(
    mock_mqtt, caplog
):
    successful_discovery = [make_publish_info() for _ in range(6)]
    online = make_publish_info()
    failed_state = make_publish_info(rc=mqtt.MQTT_ERR_QUEUE_SIZE)
    failed_rollback = make_publish_info(rc=mqtt.MQTT_ERR_QUEUE_SIZE)
    mock_mqtt.is_connected.return_value = True
    mock_mqtt.publish.side_effect = [
        *successful_discovery,
        online,
        failed_state,
        failed_rollback,
    ]
    client = make_client(mock_mqtt)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    assert "MQTT 上线发布失败" in caplog.text
    assert "MQTT 上线回滚失败" in caplog.text
