import pytest

from src.config import ConfigError, ExternalSettings


BASE_ENV = {
    "CAMERA_ID": "nursery_cam_01",
    "CAMERA_AUDIO_RTSP_URL": "rtsp://camera/stream",
    "MQTT_HOST": "mqtt.home.arpa",
    "MQTT_USERNAME": "babymonitor",
    "MQTT_PASSWORD": "secret",
}


def test_external_settings_apply_safe_defaults():
    settings = ExternalSettings.from_env(BASE_ENV)
    assert settings.mqtt_port == 1883
    assert settings.mqtt_tls is False
    assert settings.mqtt_ca_cert is None
    assert settings.mqtt_discovery_prefix == "homeassistant"
    assert settings.mqtt_topic_prefix == "babymonitor"


def test_external_settings_require_camera_and_mqtt_values():
    for key in BASE_ENV:
        env = BASE_ENV | {key: ""}
        with pytest.raises(ConfigError, match=key):
            ExternalSettings.from_env(env)


def test_external_settings_reject_unexpanded_placeholder():
    with pytest.raises(ConfigError, match="MQTT_HOST"):
        ExternalSettings.from_env(BASE_ENV | {"MQTT_HOST": "${MQTT_HOST}"})


@pytest.mark.parametrize(
    "key",
    ["MQTT_CA_CERT", "MQTT_DISCOVERY_PREFIX", "MQTT_TOPIC_PREFIX", "TZ"],
)
def test_external_settings_reject_unexpanded_optional_placeholder(key):
    with pytest.raises(ConfigError, match=key):
        ExternalSettings.from_env(BASE_ENV | {key: f"${{{key}}}"})


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("MQTT_DISCOVERY_PREFIX", "homeassistant/#"),
        ("MQTT_TOPIC_PREFIX", "babymonitor/+"),
        ("MQTT_DISCOVERY_PREFIX", "homeassistant\x00invalid"),
        ("MQTT_TOPIC_PREFIX", "babymonitor\x00invalid"),
    ],
)
def test_external_settings_reject_invalid_mqtt_topic_prefix(key, value):
    with pytest.raises(ConfigError, match=key):
        ExternalSettings.from_env(BASE_ENV | {key: value})


def test_external_settings_parse_tls_and_port():
    settings = ExternalSettings.from_env(
        BASE_ENV
        | {"MQTT_PORT": "8883", "MQTT_TLS": "true", "MQTT_CA_CERT": "/run/ca.pem"}
    )
    assert settings.mqtt_port == 8883
    assert settings.mqtt_tls is True
    assert settings.mqtt_ca_cert == "/run/ca.pem"


@pytest.mark.parametrize("camera_id", ["Nursery", "room/one", "room one"])
def test_external_settings_reject_unsafe_camera_id(camera_id):
    with pytest.raises(ConfigError, match="CAMERA_ID"):
        ExternalSettings.from_env(BASE_ENV | {"CAMERA_ID": camera_id})
