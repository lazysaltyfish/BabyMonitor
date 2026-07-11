# External Infrastructure Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor BabyMonitor into CPU-portable analysis services that consume RTSP, publish automatic Home Assistant MQTT Discovery, and treat HA, Frigate, and Mosquitto as manually managed external dependencies.

**Architecture:** External connection settings come only from environment variables and are validated before model or network startup. A configurable MQTT contract separates retained availability, non-retained periodic health, retained feature state, non-retained events, and retained HA Discovery. The repository removes all infrastructure deployment assets while retaining a concise manual integration guide.

**Tech Stack:** Python 3.11, paho-mqtt 2.x, PyYAML, pytest, Docker Compose v2, Bash.

## Global Constraints

- BabyMonitor must not deploy, configure, or call Home Assistant, Frigate, go2rtc, or Mosquitto administration APIs.
- Home Assistant integration must remain automatic through retained MQTT Discovery.
- No HA token or Frigate URL is part of the runtime configuration.
- External hosts, credentials, topic prefixes, camera identity, and TLS settings come from environment variables.
- Required configuration fails fast without logging RTSP credentials or MQTT passwords.
- Availability is retained with LWT; health is non-retained every 15 seconds and expires in HA after 60 seconds.
- Base `docker-compose.yml` must start on CPU-only Linux without `/dev/dxg`, `/usr/lib/wsl`, or `/dev/dri`.
- Do not implement the unfinished anti-suffocation model or change model thresholds in this refactor.

---

## File Structure

- `services/shared/mqtt_contract.py`: configurable topic/discovery contract and shared payload construction.
- `services/audio-cry-detect/src/config.py`: analysis YAML loading plus validated external environment settings.
- `services/audio-cry-detect/src/mqtt_client.py`: MQTT availability, discovery, feature state, health, and diagnostics publication.
- `services/audio-cry-detect/src/health.py`: latest inference confidence/time and stream-health aggregation.
- `services/audio-cry-detect/src/main.py`: component wiring only; no infrastructure assumptions.
- `services/audio-cry-detect/config.example.yaml`: model/audio algorithm settings only; no external addresses or credentials.
- `.env.example`: external connection contract.
- `docker-compose.yml`: CPU-only analysis service.
- `docker-compose.wsl-gpu.yml.example`: optional WSL GPU mounts.
- `scripts/healthcheck.sh`: checks BabyMonitor-owned container health only.
- `docs/EXTERNAL_INTEGRATION.md`: minimal manual HA, Frigate, and Mosquitto setup.
- `README.md` and `docs/DESIGN.md`: analysis-service scope and current implementation status.
- `tests/test_external_config.py`: environment validation.
- `tests/test_mqtt_contract.py`: configurable prefixes and availability topics.
- `tests/test_mqtt_client.py`: discovery, availability, initial state, reconnect, health, diagnostics, and TLS.
- `tests/test_health.py`: inference diagnostic state.
- `tests/test_repository_boundary.py`: repository and Compose boundary regression tests.

---

### Task 1: Validated external settings

**Files:**
- Create: `tests/test_external_config.py`
- Modify: `services/audio-cry-detect/src/config.py`
- Modify: `services/audio-cry-detect/config.example.yaml`

**Interfaces:**
- Produces: `ExternalSettings.from_env(env: Mapping[str, str]) -> ExternalSettings`
- Produces fields: `camera_id`, `camera_audio_rtsp_url`, `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password`, `mqtt_tls`, `mqtt_ca_cert`, `mqtt_discovery_prefix`, `mqtt_topic_prefix`
- Consumes: `main.py` in Task 4.

- [ ] **Step 1: Write failing external-settings tests**

```python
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
```

- [ ] **Step 2: Run tests and verify RED**

Run: `uv run --extra dev pytest tests/test_external_config.py -q`

Expected: collection fails because `ExternalSettings` and `ConfigError` do not exist.

- [ ] **Step 3: Implement immutable validated settings**

Add to `config.py`:

```python
from collections.abc import Mapping
from dataclasses import dataclass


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
```

Remove `camera.id`, `camera.audio_rtsp_url`, and the complete `mqtt` section from `config.example.yaml`. Keep `camera.ffmpeg`, `audio`, `model`, `smoothing`, `health`, and `recording` settings.

- [ ] **Step 4: Run focused and config regression tests**

Run: `uv run --extra dev pytest tests/test_external_config.py tests/test_config.py -q`

Expected: all pass after updating old config tests to assert that external addresses and credentials are absent from YAML.

- [ ] **Step 5: Commit**

```bash
git add tests/test_external_config.py tests/test_config.py services/audio-cry-detect/src/config.py services/audio-cry-detect/config.example.yaml
git commit -m "refactor: validate external service settings"
```

---

### Task 2: Configurable MQTT topic contract

**Files:**
- Modify: `services/shared/mqtt_contract.py`
- Modify: `tests/test_mqtt_contract.py`

**Interfaces:**
- Produces: `MQTTContract(topic_prefix: str, discovery_prefix: str)`
- Produces methods: `status`, `event`, `alarm`, `availability`, `health`, `stats`, `discovery`
- Retains: QoS constants, service identifiers, `make_payload`.

- [ ] **Step 1: Write failing configurable-contract tests**

```python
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
```

- [ ] **Step 2: Run the focused test and verify RED**

Run: `uv run --extra dev pytest tests/test_mqtt_contract.py -q`

Expected: fails because `MQTTContract` and `availability` do not exist.

- [ ] **Step 3: Implement the contract dataclass**

```python
@dataclass(frozen=True)
class MQTTContract:
    topic_prefix: str = "babymonitor"
    discovery_prefix: str = "homeassistant"

    def __post_init__(self) -> None:
        object.__setattr__(self, "topic_prefix", self.topic_prefix.strip("/"))
        object.__setattr__(self, "discovery_prefix", self.discovery_prefix.strip("/"))

    def status(self, camera_id: str, key: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/status/{key}"

    def event(self, camera_id: str, key: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/event/{key}"

    def alarm(self, camera_id: str, key: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/alarm/{key}"

    def availability(self, camera_id: str, service: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/availability/{service}"

    def health(self, camera_id: str, service: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/health/{service}"

    def stats(self, camera_id: str, service: str) -> str:
        return f"{self.topic_prefix}/{camera_id}/stats/{service}"

    def discovery(self, component: str, node: str, entity: str) -> str:
        return f"{self.discovery_prefix}/{component}/{node}/{entity}/config"
```

Keep compatibility wrappers backed by `MQTTContract()` only until all current service code and tests migrate in Task 3; remove the wrappers at the end of Task 3.

- [ ] **Step 4: Run contract tests**

Run: `uv run --extra dev pytest tests/test_mqtt_contract.py -q`

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add services/shared/mqtt_contract.py tests/test_mqtt_contract.py
git commit -m "refactor: make mqtt topic prefixes configurable"
```

---

### Task 3: Separate availability, health, feature state, and diagnostics

**Files:**
- Modify: `services/audio-cry-detect/src/mqtt_client.py`
- Modify: `tests/test_mqtt_client.py`

**Interfaces:**
- Constructor consumes validated MQTT settings plus `MQTTContract`.
- Produces: `publish_crying`, `publish_health`, `start`, `stop`.
- Maintains latest crying state for MQTT reconnect publication without generating a duplicate event.

- [ ] **Step 1: Replace old heartbeat tests with failing boundary tests**

Add tests that assert:

```python
def test_lwt_uses_separate_retained_availability_topic(client, mock_mqtt):
    topic, payload, kwargs = mock_mqtt.will_set.call_args.args[0], mock_mqtt.will_set.call_args.args[1], mock_mqtt.will_set.call_args.kwargs
    assert topic.endswith("/availability/audio-cry-detect")
    assert payload == "offline"
    assert kwargs["retain"] is True


def test_successful_connect_publishes_online_discovery_and_initial_off(client):
    client._on_connect(client._client, None, None, 0)
    calls = client._client.publish.call_args_list
    assert any(c.args[0].endswith("/availability/audio-cry-detect") and c.kwargs["payload"] == "online" for c in calls)
    assert any(c.args[0].endswith("/status/crying") and json.loads(c.kwargs["payload"])["value"] == "off" for c in calls)


def test_reconnect_republishes_latest_crying_without_duplicate_event(client):
    client.publish_crying(True, confidence=0.91)
    client._client.publish.reset_mock()
    client._on_connect(client._client, None, None, 0)
    topics = [call.args[0] for call in client._client.publish.call_args_list]
    assert any(topic.endswith("/status/crying") for topic in topics)
    assert not any("/event/" in topic for topic in topics)


def test_health_is_not_retained_and_has_no_online_heartbeat(client):
    client.publish_health("degraded", latest_confidence=0.2, last_inference_at="2026-07-12T00:00:00Z")
    health_call = next(c for c in client._client.publish.call_args_list if "/health/" in c.args[0])
    assert health_call.kwargs["retain"] is False
    assert json.loads(health_call.kwargs["payload"])["value"] == "degraded"


def test_discovery_uses_availability_and_health_expiry(client):
    client.publish_discovery()
    configs = [json.loads(c.kwargs["payload"]) for c in client._client.publish.call_args_list if c.args[0].endswith("/config")]
    health = next(cfg for cfg in configs if cfg.get("uniq_id", "").endswith("_health"))
    assert health["availability_topic"].endswith("/availability/audio-cry-detect")
    assert health["expire_after"] == 60
    assert health["entity_category"] == "diagnostic"


def test_tls_uses_system_or_private_ca(mock_mqtt):
    client = make_client(mock_mqtt, tls=True, ca_cert="/run/ca.pem")
    mock_mqtt.tls_set.assert_called_once_with(ca_certs="/run/ca.pem")
```

- [ ] **Step 2: Run MQTT client tests and verify RED**

Run: `uv run --extra dev pytest tests/test_mqtt_client.py -q`

Expected: failures show the current shared health topic, heartbeat thread, JSON LWT, lack of TLS, and lack of initial state.

- [ ] **Step 3: Implement the new constructor and connection behavior**

Use this constructor contract:

```python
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
    client_id = f"babymonitor-{camera_id}-{service}"
    self._client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
        clean_session=True,
    )
    self._client.username_pw_set(username, password)
    if tls:
        self._client.tls_set(ca_certs=ca_cert)
    self._client.will_set(
        contract.availability(camera_id, service),
        payload="offline",
        qos=C.QOS_AT_LEAST_ONCE,
        retain=True,
    )
```

On successful connect, call in order: `publish_discovery()`, retained availability `online`, and `_publish_crying_state(emit_event=False)`.

Remove `_heartbeat_loop` and its thread. `stop()` must publish retained `offline`, call `disconnect()`, and stop the loop.

- [ ] **Step 4: Implement discovery and publication methods**

Discovery must create:

- crying `binary_sensor` with availability;
- service availability `binary_sensor` with `device_class=connectivity`;
- health `sensor` with `expire_after=60` and `entity_category=diagnostic`;
- confidence `sensor` and last-inference `sensor`, both diagnostic and availability-aware.

`publish_health` publishes one non-retained health JSON payload and one non-retained stats JSON payload:

```python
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
    self._client.publish(
        self.contract.health(self.camera_id, self.service),
        payload=json.dumps(health),
        qos=C.QOS_AT_LEAST_ONCE,
        retain=False,
    )
    stats = {
        "camera_id": self.camera_id,
        "service": self.service,
        "timestamp": _now_iso(),
        "latest_confidence": latest_confidence,
        "last_inference_at": last_inference_at,
    }
    self._client.publish(
        self.contract.stats(self.camera_id, self.service),
        payload=json.dumps(stats),
        qos=C.QOS_AT_LEAST_ONCE,
        retain=False,
    )
```

- [ ] **Step 5: Run MQTT and contract tests**

Run: `uv run --extra dev pytest tests/test_mqtt_client.py tests/test_mqtt_contract.py -q`

Expected: pass with no heartbeat-thread test remaining.

- [ ] **Step 6: Commit**

```bash
git add services/audio-cry-detect/src/mqtt_client.py services/shared/mqtt_contract.py tests/test_mqtt_client.py tests/test_mqtt_contract.py
git commit -m "refactor: separate mqtt availability and health"
```

---

### Task 4: Wire external settings and inference diagnostics into the service

**Files:**
- Modify: `services/audio-cry-detect/src/health.py`
- Modify: `services/audio-cry-detect/src/main.py`
- Modify: `tests/test_health.py`
- Create: `tests/test_main_wiring.py`

**Interfaces:**
- `HealthMonitor.mark_inference(confidence: float) -> None`
- `HealthMonitor.evaluate() -> tuple[str, dict]`, with `latest_confidence` and `last_inference_at` in detail.
- `main()` loads `ExternalSettings.from_env()` before constructing network components.

- [ ] **Step 1: Write failing health diagnostic tests**

```python
import src.health as health_module


def test_mark_inference_records_confidence_and_wall_time(monkeypatch):
    monkeypatch.setattr(health_module.time, "time", lambda: 1000.0)
    monitor = HealthMonitor(inference_stale_sec=10)
    monitor.set_stream_state("healthy")
    monitor.mark_inference(0.83)
    state, detail = monitor.evaluate()
    assert state == "healthy"
    assert detail["latest_confidence"] == 0.83
    assert detail["last_inference_at"].startswith("1970-01-01T00:16:40")
```

- [ ] **Step 2: Run and verify RED**

Run: `uv run --extra dev pytest tests/test_health.py -q`

Expected: `mark_inference()` rejects the confidence argument and diagnostics are absent.

- [ ] **Step 3: Implement health diagnostics**

Store monotonic time for stale calculations and UTC wall time for reporting. Return both diagnostics from `evaluate()` without exposing any connection secret.

- [ ] **Step 4: Write failing main-wiring source test**

```python
def test_main_uses_external_settings_and_has_no_local_infrastructure_defaults():
    source = Path("services/audio-cry-detect/src/main.py").read_text()
    assert "ExternalSettings.from_env" in source
    assert 'cfg["mqtt"]' not in source
    assert 'cfg["camera"]["audio_rtsp_url"]' not in source
    assert "127.0.0.1" not in source
    assert "mosquitto" not in source.lower()
```

- [ ] **Step 5: Run and verify RED**

Run: `uv run --extra dev pytest tests/test_main_wiring.py -q`

Expected: fails because `main.py` still reads MQTT and camera connection values from YAML.

- [ ] **Step 6: Rewire main**

At startup:

```python
cfg = load_config(args.config)
external = ExternalSettings.from_env()
contract = C.MQTTContract(
    topic_prefix=external.mqtt_topic_prefix,
    discovery_prefix=external.mqtt_discovery_prefix,
)
mqtt_cli = MQTTClient(
    host=external.mqtt_host,
    port=external.mqtt_port,
    username=external.mqtt_username,
    password=external.mqtt_password,
    camera_id=external.camera_id,
    service=C.SERVICE_AUDIO_CRY,
    contract=contract,
    tls=external.mqtt_tls,
    ca_cert=external.mqtt_ca_cert,
)
```

Use `external.camera_audio_rtsp_url` for `AudioSourceConfig`. Call `health.mark_inference(conf)` after successful inference. The health loop waits 15 seconds, calls `evaluate()`, removes `latest_confidence` and `last_inference_at` from metadata, and passes them explicitly to `publish_health()`.

- [ ] **Step 7: Run focused and full unit tests**

Run: `uv run --extra dev pytest tests/test_health.py tests/test_main_wiring.py tests/test_mqtt_client.py -q`

Expected: pass.

- [ ] **Step 8: Commit**

```bash
git add services/audio-cry-detect/src/health.py services/audio-cry-detect/src/main.py tests/test_health.py tests/test_main_wiring.py
git commit -m "refactor: wire analysis service to external settings"
```

---

### Task 5: Remove owned infrastructure and make Compose CPU-portable

**Files:**
- Create: `tests/test_repository_boundary.py`
- Modify: `docker-compose.yml`
- Create: `docker-compose.wsl-gpu.yml.example`
- Modify: `.env.example`
- Modify: `.gitignore`
- Delete: `docker-compose.infra.yml.example`
- Delete tracked files under `config/homeassistant/`, `config/frigate/`, and `config/mosquitto/`
- Delete: `scripts/gen_mosquitto_passwords.sh`
- Delete: `scripts/init_ha_mqtt.sh`
- Delete: `scripts/init_ha_frigate.sh`
- Delete: `scripts/install_ha_frigate_integration.sh`
- Modify: `scripts/healthcheck.sh`
- Modify: `services/anti-suffocation/config.example.yaml`
- Modify: `services/anti-suffocation/Dockerfile`

**Interfaces:**
- Base Compose contains only BabyMonitor analysis services and uses `.env`.
- WSL GPU override adds `/dev/dxg`, `/usr/lib/wsl`, and GPU library environment.
- No tracked external-infrastructure runtime configuration remains.

- [ ] **Step 1: Write failing repository-boundary tests**

```python
PROJECT = Path(__file__).resolve().parents[1]


def test_external_infrastructure_assets_are_not_tracked_project_files():
    forbidden = [
        "docker-compose.infra.yml.example",
        "config/homeassistant/configuration.yaml",
        "config/frigate/config.yml",
        "config/mosquitto/mosquitto.conf",
        "scripts/init_ha_mqtt.sh",
        "scripts/init_ha_frigate.sh",
        "scripts/install_ha_frigate_integration.sh",
        "scripts/gen_mosquitto_passwords.sh",
    ]
    assert [path for path in forbidden if (PROJECT / path).exists()] == []


def test_base_compose_has_no_external_services_or_gpu_mounts():
    source = (PROJECT / "docker-compose.yml").read_text()
    for forbidden in ["homeassistant:", "frigate:", "mosquitto:", "/dev/dxg", "/usr/lib/wsl", "/dev/dri"]:
        assert forbidden not in source


def test_runtime_source_has_no_direct_ha_or_frigate_links():
    source = "\n".join(
        path.read_text()
        for path in (PROJECT / "services").glob("*/src/*.py")
    ).lower()
    for forbidden in [":8123", ":5000", ":8554", ":8555", "homeassistant.local", "127.0.0.1"]:
        assert forbidden not in source
```

- [ ] **Step 2: Run and verify RED**

Run: `uv run --extra dev pytest tests/test_repository_boundary.py -q`

Expected: fails on the currently present infrastructure files and mandatory WSL mounts.

- [ ] **Step 3: Replace the external environment template**

`.env.example` must contain non-secret placeholders only:

```dotenv
CAMERA_ID=nursery_cam_01
CAMERA_AUDIO_RTSP_URL=rtsp://camera-user:camera-password@camera-host/stream
MQTT_HOST=mqtt-host
MQTT_PORT=1883
MQTT_USERNAME=babymonitor
MQTT_PASSWORD=replace-with-broker-password
MQTT_TLS=false
MQTT_CA_CERT=
MQTT_DISCOVERY_PREFIX=homeassistant
MQTT_TOPIC_PREFIX=babymonitor
TZ=Asia/Tokyo
```

- [ ] **Step 4: Make base Compose CPU-only and add WSL override**

The base audio service keeps model/config/data volumes and host networking but removes GPU devices and WSL mounts. The optional override contains only:

```yaml
services:
  audio-cry-detect:
    volumes:
      - /usr/lib/wsl:/usr/lib/wsl:ro
    devices:
      - /dev/dxg:/dev/dxg
    environment:
      LD_LIBRARY_PATH: /usr/lib/wsl/lib
```

- [ ] **Step 5: Delete external infrastructure assets and simplify healthcheck**

Use patch deletions for tracked files. Do not delete ignored local HA logs, databases, secrets, or `.storage` data. Replace `healthcheck.sh` with a check that only verifies `babymonitor-audio-cry-detect` exists, is running, and is healthy when Docker exposes a health status; it must not publish MQTT watchdog topics or claim to monitor HA, Frigate, or Mosquitto.

Remove the MQTT block and external camera URL from the V2 placeholder YAML. Change the V2 Dockerfile timezone to `Asia/Tokyo`; do not make V2 runnable.

- [ ] **Step 6: Run repository and Compose tests**

Run:

```bash
uv run --extra dev pytest tests/test_repository_boundary.py -q
docker compose --env-file .env.example -f docker-compose.yml config -q
docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.wsl-gpu.yml.example config -q
```

Expected: all commands exit 0.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "refactor: remove managed infrastructure assets"
```

---

### Task 6: Rewrite project and integration documentation

**Files:**
- Rewrite: `README.md`
- Rewrite: `docs/DESIGN.md`
- Create: `docs/EXTERNAL_INTEGRATION.md`
- Delete: `docs/INFRASTRUCTURE_CONSTRAINTS.md`
- Modify: `services/anti-suffocation/README.md`
- Modify: `tests/README.md`

**Interfaces:**
- README is the operator entry point.
- External guide contains minimal manual steps without deploying or mutating infrastructure.
- Design document describes only BabyMonitor-owned components and MQTT output.

- [ ] **Step 1: Add documentation assertions to the boundary test**

```python
def test_readme_describes_external_infrastructure_boundary():
    readme = (PROJECT / "README.md").read_text()
    assert "MQTT Discovery" in readme
    assert "外部" in readme
    assert "docker-compose.infra" not in readme
    assert "init_ha_" not in readme


def test_external_guide_does_not_require_ha_token_or_frigate_api():
    guide = (PROJECT / "docs/EXTERNAL_INTEGRATION.md").read_text().lower()
    assert "mqtt discovery" in guide
    assert "hass_token" not in guide
    assert ":8123/api" not in guide
    assert ":5000/api" not in guide
```

- [ ] **Step 2: Run and verify RED**

Run: `uv run --extra dev pytest tests/test_repository_boundary.py -q`

Expected: fails because the old README still documents managed infrastructure and the external guide does not exist.

- [ ] **Step 3: Rewrite README and design**

README must lead with the actual state: audio crying analysis is implemented; video anti-suffocation is a V2 scaffold. Its quick start is limited to copying `.env`, obtaining the model, starting `docker compose`, and confirming automatic HA MQTT entities.

`docs/DESIGN.md` must contain:

- ownership boundary;
- analysis data flow;
- environment configuration;
- MQTT topics/discovery/entity mapping;
- availability/health behavior;
- audio pipeline and current limitations;
- V2 scaffold status;
- test and acceptance criteria.

- [ ] **Step 4: Write the minimal external integration guide**

Document exactly three operator actions:

1. Mosquitto: create a BabyMonitor account and allow publish to configured business and discovery prefixes.
2. HA: connect the existing MQTT integration to that broker with Discovery enabled; no entity YAML or HA token.
3. Frigate: configure the camera independently using its supported UI/config process; no BabyMonitor URL or API linkage.

Use placeholders such as `<mqtt-host>` and `<broker-password>`; do not include a fixed LAN address or local-loopback assumption.

- [ ] **Step 5: Update secondary docs and delete stale infrastructure constraints**

Update V2 README so future code consumes the same environment contract. Update test counts from actual pytest collection rather than hard-coded outdated subsystem counts. Delete `docs/INFRASTRUCTURE_CONSTRAINTS.md`.

- [ ] **Step 6: Run documentation boundary tests and scan**

Run:

```bash
uv run --extra dev pytest tests/test_repository_boundary.py -q
rg -n -g '!docs/superpowers/**' "docker-compose\.infra|init_ha_|install_ha_|notify\.mobile_app|127\.0\.0\.1|FRIGATE_URL|HASS_TOKEN" README.md docs services .env.example docker-compose.yml
```

Expected: pytest passes; `rg` returns no runtime/deployment references outside historical approved design/spec/plan documents.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "docs: document external mqtt integration"
```

---

### Task 7: Full verification and review

**Files:**
- Modify only if a verification failure identifies a defect covered by this specification.

**Interfaces:**
- Produces evidence that the refactored repository meets the accepted specification.

- [ ] **Step 1: Run all Python tests with coverage**

Run: `uv run --extra dev pytest -q --cov --cov-report=term-missing`

Expected: all tests pass; no regression in implemented audio logic; new configuration/MQTT/boundary tests are included.

- [ ] **Step 2: Validate both Compose modes**

Run:

```bash
docker compose --env-file .env.example -f docker-compose.yml config -q
docker compose --env-file .env.example -f docker-compose.yml -f docker-compose.wsl-gpu.yml.example config -q
```

Expected: both exit 0; base rendering contains no GPU devices.

- [ ] **Step 3: Compile and validate scripts**

Run:

```bash
uv run python -m compileall -q services scripts
for file in scripts/*.sh; do bash -n "$file"; done
```

Expected: exit 0.

- [ ] **Step 4: Verify repository boundary and secrets hygiene**

Run:

```bash
git ls-files config docker-compose.infra.yml.example scripts | sort
git grep -nE 'notify\.mobile_app|HASS_TOKEN|FRIGATE_URL|127\.0\.0\.1|MQTT_PASSWORD=changeme' -- services scripts README.md docs/DESIGN.md docs/EXTERNAL_INTEGRATION.md .env.example docker-compose.yml docker-compose.wsl-gpu.yml.example
git status --short
git diff --check
```

Expected: no tracked HA/Frigate/Mosquitto config; no runtime hard-coded external links or default passwords; clean formatting.

- [ ] **Step 5: Perform code review**

Review the complete diff against `docs/superpowers/specs/2026-07-12-external-infrastructure-boundary-design.md`. Because this implementation is running inline without delegated agents, perform the review in the active session. Resolve every Critical or Important finding and rerun Steps 1–4.

- [ ] **Step 6: Final commit if verification required corrections**

```bash
git add -A
git commit -m "test: verify external infrastructure boundary"
```

Skip this commit only when the worktree is already clean after verification.
