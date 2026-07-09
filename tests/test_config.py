"""config 单测：${ENV} 占位符展开（见 docs/DESIGN.md §5.2 配置加载）。

config.py 在两个微服务内各有一份（同构），这里测音频微服务版（anti-suffocation 同理）。
"""
from __future__ import annotations

import os

from src.config import _expand_env, load_config


class TestExpandEnv:
    def test_simple_string(self, monkeypatch):
        monkeypatch.setenv("FOO", "bar")
        assert _expand_env("${FOO}") == "bar"

    def test_unset_var_left_as_is(self, monkeypatch):
        monkeypatch.delenv("MISSING", raising=False)
        assert _expand_env("${MISSING}") == "${MISSING}"

    def test_list_values(self, monkeypatch):
        monkeypatch.setenv("A", "1")
        monkeypatch.setenv("B", "2")
        assert _expand_env(["${A}", "${B}", "plain"]) == ["1", "2", "plain"]

    def test_dict_values(self, monkeypatch):
        monkeypatch.setenv("HOST", "mosquitto")
        out = _expand_env({"host": "${HOST}", "port": 1883})
        assert out == {"host": "mosquitto", "port": 1883}

    def test_nested(self, monkeypatch):
        monkeypatch.setenv("URL", "rtsp://x")
        out = _expand_env({"camera": {"rtsp": "${URL}"}, "list": ["${URL}"]})
        assert out == {"camera": {"rtsp": "rtsp://x"}, "list": ["rtsp://x"]}

    def test_non_string_passthrough(self):
        assert _expand_env(42) == 42
        assert _expand_env(True) is True
        assert _expand_env(None) is None

    def test_multiple_in_one_string(self, monkeypatch):
        monkeypatch.setenv("U", "user")
        monkeypatch.setenv("P", "pass")
        assert _expand_env("${U}:${P}") == "user:pass"

    def test_only_uppercase_vars_matched(self, monkeypatch):
        # 模式 [A-Z0-9_]+：小写不匹配，保留原样
        monkeypatch.setenv("lower", "x")
        assert _expand_env("${lower}") == "${lower}"


class TestLoadConfig:
    def test_load_yaml_and_expand(self, tmp_config, monkeypatch):
        monkeypatch.setenv("MY_RTSP", "rtsp://cam/stream")
        p = tmp_config({"url": "${MY_RTSP}", "nested": {"k": "${MY_RTSP}"}})
        cfg = load_config(p)
        assert cfg["url"] == "rtsp://cam/stream"
        assert cfg["nested"]["k"] == "rtsp://cam/stream"

    def test_missing_file_raises(self, tmp_path):
        import pytest
        with pytest.raises(FileNotFoundError):
            load_config(tmp_path / "nope.yaml")

    def test_loads_real_example_config(self, monkeypatch):
        """加载真实的 services/audio-cry-detect/config.example.yaml，
        注入必需环境变量后应能解析。"""
        from pathlib import Path
        for k, v in {
            "CAM01_AUDIO_RTSP_URL": "rtsp://test/stream",
            "MQTT_USER": "u", "MQTT_PASSWORD": "p",
            "MQTT_HOST": "127.0.0.1",
        }.items():
            monkeypatch.setenv(k, v)
        p = Path("services/audio-cry-detect/config.example.yaml")
        cfg = load_config(p)
        assert cfg["camera"]["audio_rtsp_url"] == "rtsp://test/stream"
        assert cfg["mqtt"]["user"] == "u"
        # mqtt.host 须用 ${MQTT_HOST} 占位符（host 网络模式无 Docker DNS，
        # 靠环境变量切 127.0.0.1 / mosquitto），迁移时改 .env 即可
        assert cfg["mqtt"]["host"] == "127.0.0.1"
        assert cfg["audio"]["sample_rate"] == 16000
        assert cfg["audio"]["chunk_seconds"] == 0.96

    def test_mqtt_host_uses_env_placeholder(self, monkeypatch):
        """config.example.yaml 的 mqtt.host 必须是 ${MQTT_HOST} 占位符，
        而非硬编码（host/bridge 网络模式 broker 地址不同，靠 env 切换）。"""
        import yaml
        from pathlib import Path
        raw = yaml.safe_load(
            Path("services/audio-cry-detect/config.example.yaml").read_text()
        )
        assert raw["mqtt"]["host"] == "${MQTT_HOST}", \
            "mqtt.host 应为 ${MQTT_HOST} 占位符，当前为硬编码值"
