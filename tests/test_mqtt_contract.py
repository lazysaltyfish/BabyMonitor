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
    assert contract.discovery("sensor", "cam", "health") == (
        "homeassistant/sensor/cam/health/config"
    )


@pytest.mark.parametrize(
    "legacy_name",
    [
        "TOPIC_PREFIX",
        "topic_status",
        "topic_event",
        "topic_alarm",
        "topic_health",
        "topic_stats",
        "topic_watchdog",
        "discovery_topic",
        "QOS_EXACTLY_ONCE",
        "HEARTBEAT_INTERVAL_SEC",
        "WATCHDOG_TIMEOUT_SEC",
        "SERVICE_ANTI_SUFFOCATION",
        "SERVICE_FRIGATE",
    ],
)
def test_legacy_default_contract_api_is_not_exported(legacy_name):
    assert not hasattr(C, legacy_name)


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

class TestConstants:
    def test_runtime_service_id(self):
        assert C.SERVICE_AUDIO_CRY == "audio-cry-detect"
