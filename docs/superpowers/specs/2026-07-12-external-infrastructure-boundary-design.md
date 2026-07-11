# External Infrastructure Boundary Design

**Date:** 2026-07-12

**Status:** Awaiting written-spec review

## Goal

Turn BabyMonitor into a self-contained camera/audio analysis project that integrates with an existing, manually managed Home Assistant, Frigate, and Mosquitto installation through MQTT Discovery. The repository must not deploy, configure, or call those external systems directly.

## Scope and Ownership

BabyMonitor owns:

- RTSP camera and audio ingestion;
- local AI inference and state smoothing;
- MQTT connection management;
- MQTT topic and payload contracts;
- Home Assistant MQTT Discovery publication;
- feature-service health, availability, and diagnostic state;
- feature-service containers, tests, and operating documentation.

The user-managed environment owns:

- Home Assistant installation, notification targets, dashboards, and automations;
- Frigate installation, recording, restreaming, zones, and camera configuration;
- Mosquitto installation, users, ACLs, listeners, certificates, and persistence;
- network routing, firewall rules, and host-level monitoring.

BabyMonitor must not:

- ship Docker Compose services for Home Assistant, Frigate, or Mosquitto;
- ship runtime configuration files intended to be mounted into those systems;
- create or modify Home Assistant config entries through its REST API;
- download or install Home Assistant custom components;
- call Home Assistant, Frigate, or go2rtc HTTP APIs;
- assume that an external service runs on `127.0.0.1`, a Docker service name, or a fixed LAN address;
- hard-code a Home Assistant entity ID, notification service, Frigate URL, MQTT hostname, username, or password.

## Integration Architecture

```text
Camera RTSP ──► BabyMonitor analysis services ──► external Mosquitto
                                                        │
                                                        └──► external Home Assistant
                                                             MQTT Discovery + states

Camera RTSP ──► external Frigate
```

Frigate and BabyMonitor independently consume camera streams. They do not call each other. Mosquitto is the only integration path between BabyMonitor and Home Assistant.

## External Configuration Contract

All external connection values are supplied at deployment time. The supported environment contract is:

| Variable | Required | Purpose |
|---|---:|---|
| `CAMERA_ID` | yes | Stable lowercase identifier used in MQTT topics and HA unique IDs |
| `CAMERA_RTSP_URL` | no for audio MVP | Video RTSP URL reserved for future video analysis services |
| `CAMERA_AUDIO_RTSP_URL` | yes for audio service | RTSP URL including camera credentials when required |
| `MQTT_HOST` | yes | External broker hostname or IP |
| `MQTT_PORT` | no | Broker port, default `1883` |
| `MQTT_USERNAME` | yes | Broker account used by BabyMonitor |
| `MQTT_PASSWORD` | yes | Broker password used by BabyMonitor |
| `MQTT_TLS` | no | Enable TLS, default `false` |
| `MQTT_CA_CERT` | conditional | CA file path when TLS verification uses a private CA |
| `MQTT_DISCOVERY_PREFIX` | no | HA discovery prefix, default `homeassistant` |
| `MQTT_TOPIC_PREFIX` | no | BabyMonitor state prefix, default `babymonitor` |

Configuration loading must fail fast when required values are absent or an unresolved `${VAR}` placeholder remains. Passwords and RTSP credentials must never be logged.

No Home Assistant token is needed because BabyMonitor does not call the Home Assistant REST API. No Frigate credential or URL is needed because BabyMonitor does not call Frigate.

## MQTT and Home Assistant Contract

BabyMonitor publishes retained MQTT Discovery configuration so that Home Assistant creates entities automatically after it has been connected to the same broker.

Each analysis service publishes separate channels:

```text
{topic_prefix}/{camera_id}/availability/{service}
{topic_prefix}/{camera_id}/health/{service}
{topic_prefix}/{camera_id}/status/{feature}
{topic_prefix}/{camera_id}/event/{feature}
```

Rules:

- `availability` is retained and contains `online` or `offline`; LWT publishes `offline`.
- `health` reports `healthy`, `degraded`, or `disconnected` every 15 seconds, is not retained, and must not be overwritten by a generic `online` heartbeat.
- state topics such as `status/crying` are retained.
- event topics are not retained.
- a service publishes an explicit initial feature state on process startup, preventing HA from remaining `unknown` and clearing stale retained states from earlier processes; after MQTT reconnect it republishes the latest in-memory state rather than resetting it.
- Discovery payloads include IDs derived from camera and service identity, reference the separate availability topic, mark health/confidence/last-inference entities as diagnostic, and configure health entities to expire after 60 seconds without a report.
- MQTT client IDs are derived from service and camera identity so multiple cameras do not disconnect one another.
- discovery prefix and business topic prefix come from configuration rather than constants embedded in service code.

The first implementation targets the existing audio entities:

- crying binary sensor;
- audio service availability;
- audio processing health;
- latest cry confidence, published with the 15-second health report as a non-retained diagnostic sensor;
- last successful inference timestamp, published with the 15-second health report as a non-retained diagnostic sensor.

Future video analysis services must use the same contract without adding HA- or Frigate-specific direct calls.

## Repository Changes

Remove external-infrastructure assets:

- `docker-compose.infra.yml.example`;
- `config/homeassistant/`;
- `config/frigate/`;
- `config/mosquitto/`;
- scripts that install, initialize, generate credentials for, or directly monitor HA, Frigate, and Mosquitto;
- infrastructure constraint documentation that assumes repository ownership of those deployments.

Keep and revise:

- `docker-compose.yml`, containing analysis services only;
- `.env.example`, containing only analysis-service input and external connection variables;
- `services/`, `models/`, and `tests/`;
- a lightweight external integration guide with minimal manual HA, Frigate, and Mosquitto steps;
- analysis-service health tooling that validates only BabyMonitor-owned processes and their configured outbound dependencies.

The default Compose path must run on a normal CPU-only Linux host. WSL `/dev/dxg`, Intel `/dev/dri`, and other accelerator mounts belong in optional profiles or override examples and must not be mandatory for startup.

## Minimal Manual Setup

### Mosquitto

The operator creates one BabyMonitor account and grants it:

- publish access to `{topic_prefix}/#`;
- publish access to `{discovery_prefix}/#`;
- normal broker connection permission.

The repository documents example ACL intent but does not install an ACL or password file.

### Home Assistant

The operator adds the existing MQTT broker once in Home Assistant. MQTT Discovery remains enabled. Starting BabyMonitor then creates the supported entities automatically; no YAML entity definitions, HA token, or REST bootstrap script is required.

Home Assistant notifications and automations remain user-owned because their service and entity names depend on the real installation.

### Frigate

The operator configures the camera in the existing Frigate instance using Frigate's supported UI or configuration workflow. BabyMonitor only documents that Frigate and the analysis service may consume the same camera independently. No shared Frigate API, database, or restream URL is assumed.

## Failure Handling

- Invalid or incomplete external configuration stops the service with a concise non-secret error.
- MQTT connection failures are visible in logs and container state; reconnect behavior uses bounded backoff.
- RTSP or inference failure marks processing health as degraded/disconnected without falsely publishing normal health.
- MQTT availability remains meaningful if the process or host disappears because it uses a retained LWT.
- BabyMonitor does not claim to detect HA, Frigate, Mosquitto host, power, or notification failures; those systems require host-level monitoring owned by the operator.

## Testing and Acceptance

Automated tests must cover:

- required external configuration and unresolved-placeholder rejection;
- configurable MQTT host, port, credentials, TLS, topic prefix, and discovery prefix;
- absence of hard-coded HA, Frigate, go2rtc, or local-broker addresses in feature service runtime code;
- retained discovery and availability publication;
- LWT behavior;
- explicit initial feature state;
- health and availability separation;
- multi-camera-safe client IDs;
- CPU-only Compose rendering without WSL or GPU devices;
- repository removal of external infrastructure deployment assets.

Acceptance requires:

1. A user manually connects HA to an existing Mosquitto broker.
2. A user supplies camera and MQTT environment values to BabyMonitor.
3. Starting the analysis service automatically creates HA entities through MQTT Discovery.
4. No HA token, Frigate URL, local broker assumption, or manual HA entity YAML is required.
5. The full test suite, Compose rendering, Python compilation, and documentation consistency checks pass.

## Out of Scope

- Provisioning or upgrading HA, Frigate, or Mosquitto;
- configuring mobile notification targets or HA automations;
- monitoring external host power or availability;
- implementing the unfinished anti-suffocation model;
- changing the current model's accuracy thresholds beyond what is necessary to preserve existing behavior during the boundary refactor.
