"""配置加载：合并 YAML + 环境变量占位替换（见 docs/DESIGN.md 的「环境配置契约」）。"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


class ConfigError(ValueError):
    pass


def _required(env: Mapping[str, str], key: str) -> str:
    value = env.get(key, "").strip()
    if not value or "${" in value:
        raise ConfigError(f"required environment variable {key} is missing or unresolved")
    return value


def _parse_bool(value: str, key: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{key} must be true or false")


@dataclass(frozen=True)
class ExternalSettings:
    camera_id: str
    camera_audio_rtsp_url: str
    mqtt_host: str
    mqtt_port: int
    mqtt_username: str
    mqtt_password: str
    mqtt_tls: bool
    mqtt_ca_cert: str | None
    mqtt_discovery_prefix: str
    mqtt_topic_prefix: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "ExternalSettings":
        for key in (
            "CAMERA_ID",
            "CAMERA_AUDIO_RTSP_URL",
            "MQTT_HOST",
            "MQTT_PORT",
            "MQTT_USERNAME",
            "MQTT_PASSWORD",
            "MQTT_TLS",
            "MQTT_CA_CERT",
            "MQTT_DISCOVERY_PREFIX",
            "MQTT_TOPIC_PREFIX",
            "TZ",
        ):
            if "${" in env.get(key, ""):
                raise ConfigError(f"{key} contains an unresolved placeholder")
        camera_id = _required(env, "CAMERA_ID")
        if not re.fullmatch(r"[a-z0-9_-]+", camera_id):
            raise ConfigError("CAMERA_ID must match [a-z0-9_-]+")
        try:
            port = int(env.get("MQTT_PORT", "1883"))
        except ValueError as exc:
            raise ConfigError("MQTT_PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise ConfigError("MQTT_PORT must be between 1 and 65535")
        tls = _parse_bool(env.get("MQTT_TLS", "false"), "MQTT_TLS")
        discovery_prefix = env.get("MQTT_DISCOVERY_PREFIX", "homeassistant").strip(" /")
        topic_prefix = env.get("MQTT_TOPIC_PREFIX", "babymonitor").strip(" /")
        if not discovery_prefix or not topic_prefix:
            raise ConfigError("MQTT prefixes must not be empty")
        for key, prefix in (
            ("MQTT_DISCOVERY_PREFIX", discovery_prefix),
            ("MQTT_TOPIC_PREFIX", topic_prefix),
        ):
            if any(forbidden in prefix for forbidden in ("+", "#", "\x00")):
                raise ConfigError(f"{key} must not contain +, #, or NUL")
        return cls(
            camera_id=camera_id,
            camera_audio_rtsp_url=_required(env, "CAMERA_AUDIO_RTSP_URL"),
            mqtt_host=_required(env, "MQTT_HOST"),
            mqtt_port=port,
            mqtt_username=_required(env, "MQTT_USERNAME"),
            mqtt_password=_required(env, "MQTT_PASSWORD"),
            mqtt_tls=tls,
            mqtt_ca_cert=env.get("MQTT_CA_CERT", "").strip() or None,
            mqtt_discovery_prefix=discovery_prefix,
            mqtt_topic_prefix=topic_prefix,
        )


def _expand_env(value):
    """递归把 ${VAR} 占位符替换为环境变量值。"""
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    return value


def load_config(path: str | Path = "/app/config.yaml") -> dict:
    """加载 YAML 配置并展开 ${ENV} 占位符。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"配置文件不存在：{p}（请挂载 config.yaml）")
    with p.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    return _expand_env(cfg)
