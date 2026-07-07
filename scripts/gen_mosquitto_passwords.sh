#!/usr/bin/env bash
# 生成 Mosquitto 密码文件（见 DESIGN.md §5.5 安全加固）
#
# 用法： bash scripts/gen_mosquitto_passwords.sh
# 依赖： docker（用 eclipse-mosquitto 镜像里的 mosquitto_passwd 工具）
# 读 .env 中的账号/密码，生成 config/mosquitto/passwords（已被 .gitignore 排除）。
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "[ERROR] 未找到 .env，请先 cp .env.example .env 并填入凭据" >&2
  exit 1
fi

# shellcheck disable=SC1091
set -a; source .env; set +a

: "${MQTT_USER:?MQTT_USER 未设置}"
: "${MQTT_PASSWORD:?MQTT_PASSWORD 未设置}"
: "${FRIGATE_MQTT_USER:=frigate}"
: "${FRIGATE_MQTT_PASS:?FRIGATE_MQTT_PASS 未设置}"
: "${HA_MQTT_USER:=homeassistant}"
: "${HA_MQTT_PASS:?HA_MQTT_PASS 未设置}"

PW_DIR="$(pwd)/config/mosquitto"
mkdir -p "$PW_DIR"
PW_FILE="$PW_DIR/passwords"

# 借助 mosquitto 容器内的 mosquitto_passwd 工具：
#   -c 创建并写入第一条；后续 -b 追加。
# 通过 bind mount 直接写入宿主机 config/mosquitto/passwords。
docker run --rm \
  -v "$PW_DIR:/out" \
  eclipse-mosquitto:2 sh -c "
    set -e
    mosquitto_passwd -c -b /out/passwords '$MQTT_USER'         '$MQTT_PASSWORD'
    mosquitto_passwd    -b /out/passwords '$FRIGATE_MQTT_USER' '$FRIGATE_MQTT_PASS'
    mosquitto_passwd    -b /out/passwords '$HA_MQTT_USER'      '$HA_MQTT_PASS'
    chmod 640 /out/passwords
  "

echo "[OK] 已生成 $PW_FILE（账号：$MQTT_USER, $FRIGATE_MQTT_USER, $HA_MQTT_USER）"
echo "[WARN] 该文件含哈希凭据，已在 .gitignore 排除，请勿提交。"
