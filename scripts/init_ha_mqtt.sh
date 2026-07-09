#!/usr/bin/env bash
# 给 Home Assistant 注入 MQTT config entry（连接本地 Mosquitto + 开启 Discovery）
#
# 背景：HA 2026.x 起移除了 YAML 里的 MQTT 连接参数（broker/port/username/password/
# discovery 等），broker 连接必须走 UI 的 config entry（设置→设备与服务→MQTT）。
# 本脚本用 HA 的 REST API 半自动创建该 entry，免去浏览器手动操作。
#
# 前置（硬性依赖，无法绕过）：
#   1. HA 已启动且能访问 http://<HA_HOST>:8123
#   2. 已完成首启 onboarding（浏览器首次访问时创建管理员账号）
#   3. 拥有一个「长期访问令牌」（HA 界面：左下角头像 → 长期访问令牌 → 创建）
#      —— 令牌通过环境变量 HASS_TOKEN 传入，避免泄露进 shell history
#
# 用法（推荐：交互式输入令牌，不进 history）：
#   bash scripts/init_ha_mqtt.sh
#   # 脚本会安全地提示输入令牌
#
# 或显式传参（注意令牌会进 history，仅受控环境用）：
#   HASS_TOKEN=eyJ... bash scripts/init_ha_mqtt.sh
#   HASS_TOKEN=eyJ... HA_HOST=192.168.1.59 bash scripts/init_ha_mqtt.sh
#
# 退出码：0 成功（含已存在）；1 参数/前置缺失；2 注入失败
#
# 依赖：curl, jq。凭据默认取 .env 的 HA_MQTT_USER/HA_MQTT_PASS。
set -uo pipefail

cd "$(dirname "$0")/.."
[[ -f .env ]] && { set -a; source .env; set +a; }

HA_HOST="${HA_HOST:-127.0.0.1}"
HA_PORT="${HA_PORT:-8123}"
HA_URL="http://${HA_HOST}:${HA_PORT}"
BROKER="${HA_MQTT_BROKER:-127.0.0.1}"   # HA 是 host 网络，用回环访问同机 mosquitto
BROKER_PORT="${HA_MQTT_BROKER_PORT:-1883}"
MQTT_USER="${HA_MQTT_USER:-homeassistant}"

die() { echo "[ERR] $*" >&2; exit "${2:-2}"; }
info() { echo "[..] $*"; }
ok()   { echo "[OK] $*"; }

command -v curl >/dev/null 2>&1 || die "缺少 curl" 1
command -v jq   >/dev/null 2>&1 || die "缺少 jq（用于解析 HA 响应）" 1

# ---- 0) 收集凭据（密码从 .env，令牌优先用环境变量、否则安全交互读取）----
[[ -n "${HA_MQTT_PASS:-}" ]] || die "需要在 .env 设置 HA_MQTT_PASS（HA 连 broker 的密码）" 1

if [[ -z "${HASS_TOKEN:-}" ]]; then
  echo "需要一个 HA 长期访问令牌。获取方式：浏览器登录 HA → 左下角头像 → 长期访问令牌 → 创建。"
  # 从 tty 读，不进 history；-s 不回显
  read -r -s -p "粘贴令牌: " HASS_TOKEN </dev/tty
  echo
  [[ -n "$HASS_TOKEN" ]] || die "未输入令牌" 1
fi

auth=(-H "Authorization: Bearer ${HASS_TOKEN}" -H "Content-Type: application/json")

# 1) HA 可达 + 令牌有效（/api/ 需要认证）
info "连接 HA ${HA_URL} 并验证令牌..."
if ! curl -sf "${HA_URL}/api/" "${auth[@]}" >/dev/null 2>&1; then
  die "HA 不可达或令牌无效（${HA_URL}/api/ 认证失败）。确认 HA 已启动且令牌未过期" 2
fi
ok "HA 可达，令牌有效"

# 2) 幂等：已存在 mqtt config entry 则跳过
entries=$(curl -sf "${HA_URL}/api/config/config_entries/entry" "${auth[@]}" 2>/dev/null) \
  || die "拉取 config entry 失败" 2
if echo "$entries" | jq -e 'any(.domain=="mqtt")' >/dev/null 2>&1; then
  ok "MQTT config entry 已存在，跳过注入（如需重配请在 HA 界面删除后重跑）"
  exit 0
fi

# 3) 触发 MQTT config flow（第一步：handler=mqtt → 非 hassio 直接进 broker 表单）
info "发起 MQTT config flow..."
flow_resp=$(curl -sf -X POST "${HA_URL}/api/config/config_entries/flow" \
  "${auth[@]}" -d '{"handler":"mqtt"}' 2>/dev/null) \
  || die "发起 flow 失败" 2
flow_id=$(echo "$flow_resp" | jq -r '.flow_id // empty')
[[ -n "$flow_id" ]] || die "未拿到 flow_id，响应：$flow_resp" 2

# 部分版本第一步直接返回 create_entry（已配过），先检查
flow_type=$(echo "$flow_resp" | jq -r '.type // empty')
if [[ "$flow_type" == "create_entry" ]]; then
  ok "MQTT config entry 已创建（复用既有 flow）：$(echo "$flow_resp" | jq -r '.title // "MQTT"')"
  exit 0
fi

# 4) 提交 broker 连接参数（字段名对齐 HA config_flow.py：broker/port/username/password）
#    HA 会做 try_connection 实测连接，连不上返回表单 + errors.base=cannot_connect
info "提交连接参数（broker=${BROKER}:${BROKER_PORT}, user=${MQTT_USER}）..."
submit_resp=$(curl -sf -X POST "${HA_URL}/api/config/config_entries/flow/${flow_id}" \
  "${auth[@]}" \
  -d "{\"broker\":\"${BROKER}\",\"port\":${BROKER_PORT},\"username\":\"${MQTT_USER}\",\"password\":\"${HA_MQTT_PASS}\"}" 2>/dev/null) \
  || die "提交连接参数失败" 2

result_type=$(echo "$submit_resp" | jq -r '.type // empty')
case "$result_type" in
  create_entry)
    ok "MQTT config entry 创建成功：$(echo "$submit_resp" | jq -r '.title // "MQTT"')"
    echo
    echo "    Discovery 默认已开启。audio-cry-detect 微服务连上 broker 后会自动注册："
    echo "      - binary_sensor.<cam>_crying        （啼哭开关）"
    echo "      - binary_sensor.bm_audio_cry_detect_health （音频服务健康）"
    echo "    摄像头实体由 Frigate 经 MQTT discovery 提供（需 Frigate 也连同一 broker）。"
    echo
    echo "    浏览器：设置 → 设备与服务 → MQTT 可查看。"
    exit 0
    ;;
  form)
    err=$(echo "$submit_resp" | jq -r '.errors.base // "未知错误"')
    die "连接 broker 失败（HA 实测连接未通过）：$err。检查 broker 地址/端口/凭据是否正确" 2
    ;;
  *)
    die "flow 返回未预期的 type=$result_type，响应：$submit_resp" 2
    ;;
esac
