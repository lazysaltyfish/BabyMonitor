"""MQTT 客户端边界行为测试。"""
from __future__ import annotations

import json
import logging
import threading
import time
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
def mock_mqtt(monkeypatch, tmp_path):
    """只替换网络边界，保留 MQTTClient 的真实发布逻辑。"""
    fake_client = MagicMock()
    factory = MagicMock(return_value=fake_client)
    publish_infos = []

    def successful_publish(*args, **kwargs):
        info = make_publish_info()
        publish_infos.append(info)
        return info

    fake_client.publish.side_effect = successful_publish
    fake_client.is_connected.return_value = True

    import src.mqtt_client as mc

    monkeypatch.setattr(mc.mqtt, "Client", factory)
    monkeypatch.setattr(
        mc, "MQTT_READINESS_PATH", tmp_path / "mqtt-ready", raising=False
    )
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


def mark_online(client, mock_mqtt):
    client.start()
    client._on_connect(mock_mqtt, None, None, 0)
    mock_mqtt.publish.reset_mock()
    mock_mqtt.publish_infos.clear()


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
    client.start()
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
    client.start()
    client._on_connect(client._client, None, None, 5)
    mock_mqtt.publish.assert_not_called()


def test_reconnect_republishes_latest_crying_without_duplicate_event(mock_mqtt):
    client = make_client(mock_mqtt)
    client.publish_crying(True, confidence=0.91)
    client._client.publish.reset_mock()
    client.start()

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


def test_discovery_clears_fixed_legacy_topics_before_service_scoped_identity(
    mock_mqtt,
):
    client = make_client(mock_mqtt)

    client.publish_discovery()

    calls = client._client.publish.call_args_list
    legacy_topics = {
        "homeassistant/binary_sensor/nursery_cam_01/crying/config",
        "homeassistant/binary_sensor/bm/audio-cry-detect_health/config",
    }
    new_topic = (
        "homeassistant/binary_sensor/nursery_cam_01/"
        "audio-cry-detect_crying/config"
    )
    legacy = [call for call in calls if call.args[0] in legacy_topics]
    current = next(call for call in calls if call.args[0] == new_topic)
    assert {call.args[0] for call in legacy} == legacy_topics
    assert all(call.kwargs["payload"] == "" for call in legacy)
    assert all(call.kwargs["retain"] is True for call in legacy)
    assert all(calls.index(call) < calls.index(current) for call in legacy)
    assert payload_from_call(current)["uniq_id"] == (
        "nursery_cam_01_audio-cry-detect_crying"
    )


def test_discovery_clears_fixed_and_custom_prefix_legacy_topics_once(mock_mqtt):
    contract = C.MQTTContract("family/baby", "custom-ha")
    client = make_client(mock_mqtt, contract=contract)

    client.publish_discovery()

    empty_calls = [
        call
        for call in mock_mqtt.publish.call_args_list
        if call.kwargs["payload"] == ""
    ]
    assert [call.args[0] for call in empty_calls] == [
        "homeassistant/binary_sensor/nursery_cam_01/crying/config",
        "homeassistant/binary_sensor/bm/audio-cry-detect_health/config",
        "custom-ha/binary_sensor/nursery_cam_01/crying/config",
        "custom-ha/binary_sensor/bm/audio-cry-detect_health/config",
    ]
    assert all(call.kwargs["retain"] is True for call in empty_calls)


def test_configured_contract_drives_every_published_topic(mock_mqtt):
    contract = C.MQTTContract("family/baby", "custom-ha")
    client = make_client(mock_mqtt, contract=contract)
    client.publish_discovery()
    client.publish_crying(True)
    client.publish_health("healthy", latest_confidence=0.8, last_inference_at=None)

    topics = [call.args[0] for call in mock_mqtt.publish.call_args_list]
    assert all(
        topic.startswith(("family/baby/", "custom-ha/"))
        for call, topic in zip(mock_mqtt.publish.call_args_list, topics)
        if call.kwargs["payload"]
    )
    assert all(
        topic.startswith(("homeassistant/", "custom-ha/"))
        for call, topic in zip(mock_mqtt.publish.call_args_list, topics)
        if not call.kwargs["payload"]
    )


def test_start_queues_async_connect_and_starts_network_loop(mock_mqtt):
    client = make_client(mock_mqtt)
    client.start()
    mock_mqtt.connect_async.assert_called_once_with(
        "mosquitto", 1883, keepalive=60
    )
    mock_mqtt.connect.assert_not_called()
    mock_mqtt.loop_start.assert_called_once_with()


def test_async_start_without_broker_stops_cleanly_and_idempotently(mock_mqtt):
    client = make_client(mock_mqtt)

    assert client.lifecycle_state == "NEW"
    client.start()
    assert client.lifecycle_state == "STARTED"

    client.stop()
    client.stop()

    assert client.lifecycle_state == "STOPPED"
    mock_mqtt.publish.assert_not_called()
    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_connect_fail_warning_is_bounded_and_contains_no_connection_details(
    mock_mqtt, caplog
):
    client = make_client(mock_mqtt)
    client.start()

    with caplog.at_level(logging.WARNING, logger="src.mqtt_client"):
        client._on_connect_fail(mock_mqtt, None)
        client._on_connect_fail(mock_mqtt, None)

    assert caplog.text.count("MQTT 自动连接失败，等待重试") == 2
    assert "mosquitto" not in caplog.text
    assert "1883" not in caplog.text
    assert "u" not in caplog.messages[-1]
    assert "p" not in caplog.messages[-1]
    assert len(caplog.messages[-1]) < 80


def test_readiness_marker_io_errors_are_logged_without_breaking_lifecycle(
    mock_mqtt, monkeypatch, caplog
):
    import src.mqtt_client as mc

    marker = MagicMock()
    marker.unlink.side_effect = OSError("unlink denied")
    marker.write_text.side_effect = OSError("write denied")
    monkeypatch.setattr(mc, "MQTT_READINESS_PATH", marker)

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client = make_client(mock_mqtt)
        client.start()
        client._on_connect(mock_mqtt, None, None, 0)
        client.stop()

    assert client.lifecycle_state == "STOPPED"
    assert "readiness marker 创建失败" in caplog.text
    assert "readiness marker 删除失败" in caplog.text


def test_connect_callback_after_stop_never_publishes(mock_mqtt):
    client = make_client(mock_mqtt)
    client.start()
    client.stop()
    mock_mqtt.publish.reset_mock()

    client._on_connect(mock_mqtt, None, None, 0)

    mock_mqtt.publish.assert_not_called()


def test_business_publish_after_stop_never_reopens_output(mock_mqtt):
    client = make_client(mock_mqtt)
    client.start()
    client.stop()
    mock_mqtt.publish.reset_mock()

    client.publish_crying(True, confidence=0.9)
    client.publish_health(
        "healthy", latest_confidence=0.9, last_inference_at=None
    )

    mock_mqtt.publish.assert_not_called()


def test_readiness_marker_tracks_complete_online_disconnect_recovery_and_stop(
    mock_mqtt,
):
    import src.mqtt_client as mc

    client = make_client(mock_mqtt)
    client.start()
    assert not mc.MQTT_READINESS_PATH.exists()

    client._on_connect(mock_mqtt, None, None, 0)
    assert client.lifecycle_state == "ONLINE"
    assert mc.MQTT_READINESS_PATH.is_file()

    client._on_disconnect(mock_mqtt, None, None, 1, None)
    assert client.lifecycle_state == "STARTED"
    assert not mc.MQTT_READINESS_PATH.exists()

    client._on_connect(mock_mqtt, None, None, 0)
    assert mc.MQTT_READINESS_PATH.is_file()
    client.stop()
    assert client.lifecycle_state == "STOPPED"
    assert not mc.MQTT_READINESS_PATH.exists()


def test_stop_serializes_with_connect_sequence_and_finishes_offline(mock_mqtt):
    first_publish_started = threading.Event()
    release_connect = threading.Event()
    publish_infos = []

    def blocking_publish(*args, **kwargs):
        if not first_publish_started.is_set():
            first_publish_started.set()
            assert release_connect.wait(2)
        info = make_publish_info()
        publish_infos.append(info)
        return info

    mock_mqtt.publish.side_effect = blocking_publish
    client = make_client(mock_mqtt)
    client.start()
    connect_thread = threading.Thread(
        target=client._on_connect,
        args=(mock_mqtt, None, None, 0),
    )
    stop_thread = threading.Thread(target=client.stop)

    connect_thread.start()
    assert first_publish_started.wait(1)
    stop_thread.start()
    time.sleep(0.05)
    stop_waited_for_connect = stop_thread.is_alive()
    release_connect.set()
    connect_thread.join(2)
    stop_thread.join(2)

    assert stop_waited_for_connect
    assert not connect_thread.is_alive()
    assert not stop_thread.is_alive()
    calls = mock_mqtt.publish.call_args_list
    availability = [
        call.kwargs["payload"]
        for call in calls
        if "/availability/" in call.args[0]
    ]
    assert availability == ["online", "offline"]
    offline_index = next(
        index
        for index, call in enumerate(calls)
        if call.kwargs["payload"] == "offline"
    )
    assert not any(
        call.kwargs["payload"] == "online"
        or call.args[0].endswith("/status/crying")
        for call in calls[offline_index + 1 :]
    )
    assert client.lifecycle_state == "STOPPED"


def test_stop_publishes_offline_disconnects_and_stops_loop(mock_mqtt):
    client = make_client(mock_mqtt)
    mark_online(client, mock_mqtt)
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
    mark_online(client, mock_mqtt)

    client.stop()

    offline_info = mock_mqtt.publish_infos[0]
    offline_info.wait_for_publish.assert_called_once()
    timeout = offline_info.wait_for_publish.call_args.kwargs["timeout"]
    assert 0 < timeout < 60


def test_stop_cleans_up_when_publish_raises(mock_mqtt):
    client = make_client(mock_mqtt)
    mark_online(client, mock_mqtt)
    mock_mqtt.publish.side_effect = RuntimeError("publish exploded")

    with pytest.raises(RuntimeError, match="publish exploded"):
        client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_does_not_hide_unrelated_publish_error_when_disconnected(mock_mqtt):
    client = make_client(mock_mqtt)
    mark_online(client, mock_mqtt)
    mock_mqtt.is_connected.return_value = False
    mock_mqtt.publish.side_effect = RuntimeError("unexpected serializer failure")

    with pytest.raises(RuntimeError, match="serializer"):
        client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_treats_no_connection_as_expected_shutdown(mock_mqtt):
    client = make_client(mock_mqtt)
    mark_online(client, mock_mqtt)
    failed = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = failed

    client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_cleans_up_when_wait_for_publish_raises(mock_mqtt):
    client = make_client(mock_mqtt)
    mark_online(client, mock_mqtt)
    info = make_publish_info()
    info.wait_for_publish.side_effect = RuntimeError("ack failed")
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = info

    with pytest.raises(RuntimeError, match="ack failed"):
        client.stop()

    mock_mqtt.disconnect.assert_called_once_with()
    mock_mqtt.loop_stop.assert_called_once_with()


def test_stop_reports_bounded_publish_timeout_and_cleans_up(mock_mqtt):
    client = make_client(mock_mqtt)
    mark_online(client, mock_mqtt)
    info = make_publish_info(published=False)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = info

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
    client = make_client(mock_mqtt)
    mark_online(client, mock_mqtt)
    failed = make_publish_info(rc=mqtt.MQTT_ERR_QUEUE_SIZE)
    mock_mqtt.publish.side_effect = None
    mock_mqtt.publish.return_value = failed
    mock_mqtt.disconnect.side_effect = RuntimeError("disconnect failed")
    mock_mqtt.loop_stop.side_effect = RuntimeError("loop stop failed")

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        with pytest.raises(RuntimeError, match="MQTT publish failed") as raised:
            client.stop()

    assert getattr(raised.value, "rc", None) == mqtt.MQTT_ERR_QUEUE_SIZE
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
    client.start()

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
    successful_discovery = [make_publish_info() for _ in range(7)]
    failed_availability = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.publish.side_effect = [*successful_discovery, failed_availability]
    client = make_client(mock_mqtt)
    client.start()

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    topics = [call.args[0] for call in mock_mqtt.publish.call_args_list]
    assert len(topics) == 8
    assert topics[-1].endswith("/availability/audio-cry-detect")
    assert not any(topic.endswith("/status/crying") for topic in topics)
    assert "MQTT 上线发布失败" in caplog.text


def test_connect_does_not_queue_offline_rollback_after_state_loses_connection(
    mock_mqtt, caplog
):
    successful_discovery = [make_publish_info() for _ in range(7)]
    online = make_publish_info()
    failed_state = make_publish_info(rc=mqtt.MQTT_ERR_NO_CONN)
    mock_mqtt.is_connected.return_value = True
    mock_mqtt.publish.side_effect = [
        *successful_discovery,
        online,
        failed_state,
    ]
    client = make_client(mock_mqtt)
    client.start()

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    calls = mock_mqtt.publish.call_args_list
    assert len(calls) == 9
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
    successful_discovery = [make_publish_info() for _ in range(7)]
    online = make_publish_info()
    failed_state = make_publish_info(rc=mqtt.MQTT_ERR_QUEUE_SIZE)
    mock_mqtt.is_connected.return_value = False
    mock_mqtt.publish.side_effect = [
        *successful_discovery,
        online,
        failed_state,
    ]
    client = make_client(mock_mqtt)
    client.start()

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    calls = mock_mqtt.publish.call_args_list
    assert len(calls) == 9
    assert calls[-1].args[0].endswith("/status/crying")
    assert "MQTT 上线发布失败" in caplog.text


def test_connect_rolls_back_non_connection_error_while_still_connected(
    mock_mqtt, caplog
):
    successful_discovery = [make_publish_info() for _ in range(7)]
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
    client.start()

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
    successful_discovery = [make_publish_info() for _ in range(7)]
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
    client.start()

    with caplog.at_level(logging.ERROR, logger="src.mqtt_client"):
        client._on_connect(client._client, None, None, 0)

    assert "MQTT 上线发布失败" in caplog.text
    assert "MQTT 上线回滚失败" in caplog.text
