"""shared/mqtt_contract 单测（见 docs/DESIGN.md 的「MQTT 输出契约」）。"""
import mqtt_contract as C
import pytest


def test_contract_uses_configured_business_prefix():
    contract = C.MQTTContract("family/baby", "ha")
    assert contract.status("cam_1", "crying") == "family/baby/cam_1/status/crying"
    assert contract.availability("cam_1", C.SERVICE_AUDIO_CRY) == (
        "family/baby/cam_1/availability/audio-cry-detect"
    )


def test_contract_uses_configured_discovery_prefix():
    contract = C.MQTTContract("baby", "custom-ha")
    assert contract.discovery("binary_sensor", "cam_1", "crying") == (
        "custom-ha/binary_sensor/cam_1/crying/config"
    )


def test_contract_normalizes_outer_slashes():
    contract = C.MQTTContract("/baby/", "/homeassistant/")
    assert contract.health("cam", "audio") == "baby/cam/health/audio"


class TestTopicConstruction:
    """docs/DESIGN.md 「业务 topics」的命名规范。"""

    def test_status_topic_format(self):
        assert C.topic_status("nursery_cam_01", "crying") == \
            "babymonitor/nursery_cam_01/status/crying"

    def test_event_topic_no_retain_semantics(self):
        # 事件 topic 路径含 /event/（retain 由发布方设 False）
        t = C.topic_event("cam1", "crying")
        assert t == "babymonitor/cam1/event/crying"
        assert "/event/" in t

    def test_alarm_topic(self):
        assert C.topic_alarm("cam1", "suffocation") == \
            "babymonitor/cam1/alarm/suffocation"

    def test_health_topic(self):
        assert C.topic_health("cam1", "audio-cry-detect") == \
            "babymonitor/cam1/health/audio-cry-detect"

    def test_stats_topic(self):
        assert C.topic_stats("cam1", "audio-cry-detect") == \
            "babymonitor/cam1/stats/audio-cry-detect"

    def test_watchdog_topic_is_system_level(self):
        assert C.topic_watchdog() == "babymonitor/system/alarm/watchdog"
        assert "system" in C.topic_watchdog()

    def test_discovery_topic_ha_format(self):
        # homeassistant/{component}/{node}/{object_id}/config
        t = C.discovery_topic("binary_sensor", "nursery_cam_01", "crying")
        assert t == "homeassistant/binary_sensor/nursery_cam_01/crying/config"

    def test_camera_id_appears_in_topic(self):
        for fn_name in ("topic_status", "topic_event", "topic_alarm",
                        "topic_health", "topic_stats"):
            fn = getattr(C, fn_name)
            assert "my_cam" in fn("my_cam", "key" if fn_name != "topic_health" else "svc")


class TestPayloadSchema:
    """docs/DESIGN.md 「MQTT 输出契约」的 payload 字段。"""

    def test_required_fields_present(self):
        p = C.make_payload("cam1", "audio-cry-detect", "on")
        assert p["camera_id"] == "cam1"
        assert p["service"] == "audio-cry-detect"
        assert p["value"] == "on"
        assert "metadata" in p

    def test_confidence_optional(self):
        # 不传 confidence → 不含该字段
        p = C.make_payload("cam1", "svc", "on")
        assert "confidence" not in p
        # 传 → 含且为 float
        p2 = C.make_payload("cam1", "svc", "on", confidence=0.9)
        assert p2["confidence"] == 0.9
        assert isinstance(p2["confidence"], float)

    def test_confidence_rounded(self):
        p = C.make_payload("cam1", "svc", "on", confidence=0.9012345)
        # round 到 4 位
        assert p["confidence"] == 0.9012

    def test_metadata_passed_through(self):
        p = C.make_payload("cam1", "svc", "on", window_sec=3, threshold=0.8)
        assert p["metadata"]["window_sec"] == 3
        assert p["metadata"]["threshold"] == 0.8

    def test_camera_id_with_slash_rejected_by_convention(self):
        # 契约约定 camera_id 不含 /。虽不强制，但 here just documents behavior。
        # 实际调用方责任，这里只验证正常 id 不产生多余分隔。
        assert C.topic_status("a", "b").count("babymonitor") == 1


class TestConstants:
    def test_heartbeat_and_watchdog_aligned_with_design(self):
        # 与 DESIGN 的故障语义对齐：心跳 15s，看门狗 60s。
        assert C.HEARTBEAT_INTERVAL_SEC == 15
        assert C.WATCHDOG_TIMEOUT_SEC == 60

    def test_service_ids(self):
        assert C.SERVICE_AUDIO_CRY == "audio-cry-detect"
        assert C.SERVICE_ANTI_SUFFOCATION == "anti-suffocation"
