from pathlib import Path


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
    for forbidden in [
        "homeassistant:",
        "frigate:",
        "mosquitto:",
        "/dev/dxg",
        "/usr/lib/wsl",
        "/dev/dri",
    ]:
        assert forbidden not in source


def test_runtime_source_has_no_direct_ha_or_frigate_links():
    source = "\n".join(
        path.read_text() for path in (PROJECT / "services").glob("*/src/*.py")
    ).lower()
    for forbidden in [
        ":8123",
        ":5000",
        ":8554",
        ":8555",
        "homeassistant.local",
        "127.0.0.1",
    ]:
        assert forbidden not in source
