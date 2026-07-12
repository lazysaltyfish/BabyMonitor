import subprocess
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]


def test_external_infrastructure_assets_are_not_tracked_project_files():
    forbidden = [
        "docker-compose.infra.yml.example",
        "scripts/init_ha_mqtt.sh",
        "scripts/init_ha_frigate.sh",
        "scripts/install_ha_frigate_integration.sh",
        "scripts/gen_mosquitto_passwords.sh",
    ]
    assert [path for path in forbidden if (PROJECT / path).exists()] == []


def test_external_infrastructure_config_has_no_tracked_files():
    result = subprocess.run(
        [
            "git",
            "ls-files",
            "--",
            "config/homeassistant",
            "config/frigate",
            "config/mosquitto",
        ],
        cwd=PROJECT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == []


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


def test_service_images_have_no_wsl_gpu_environment():
    source = "\n".join(
        path.read_text() for path in (PROJECT / "services").rglob("Dockerfile")
    )
    assert "/usr/lib/wsl" not in source


def test_runtime_source_has_no_direct_ha_or_frigate_links():
    source = "\n".join(
        path.read_text() for path in (PROJECT / "services").rglob("*.py")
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
