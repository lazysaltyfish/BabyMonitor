#!/usr/bin/env bash
# 给 Home Assistant 注入 Frigate 集成 config entry（注册 camera 实体到 HA）
#
# 背景：Frigate 0.14+ 移除了 MQTT discovery 的 home_assistant: true，
# camera 实体现由「HA Frigate 集成」（第三方 custom_component）提供。
# 本脚本假设 frigate 集成已装到 /config/custom_components/frigate（见部署文档）。
#
# 前置：
#   1. HA 已启动，Frigate 容器正常（http://127.0.0.1:5000/api/version 可达）
#   2. frigate 集成已装到 custom_components（本仓库已内置安装步骤）
#   3. HA 长期访问令牌（交互输入，不进 history）
#
# 用法： bash scripts/init_ha_frigate.sh
set -uo pipefail
cd "$(dirname "$0")/.."
[[ -f .env ]] && { set -a; source .env; set +a; }

HA_HOST="${HA_HOST:-127.0.0.1}"
HA_PORT="${HA_PORT:-8123}"
HA_URL="http://${HA_HOST}:${HA_PORT}"
FRIGATE_URL="${FRIGATE_URL:-http://127.0.0.1:5000}"

die() { echo "[ERR] $*" >&2; exit "${2:-2}"; }
info() { echo "[..] $*"; }
ok()   { echo "[OK] $*"; }

command -v curl >/dev/null || die "缺少 curl" 1
command -v jq   >/dev/null || die "缺少 jq" 1

if [[ -z "${HASS_TOKEN:-}" ]]; then
  echo "需要 HA 长期访问令牌（HA → 左下角头像 → 长期访问令牌 → 创建）。"
  read -r -s -p "粘贴令牌: " HASS_TOKEN </dev/tty; echo
  [[ -n "$HASS_TOKEN" ]] || die "未输入令牌" 1
fi
auth=(-H "Authorization: Bearer ${HASS_TOKEN}" -H "Content-Type: application/json")

info "验证令牌..."
curl -sf "${HA_URL}/api/" "${auth[@]}" >/dev/null || die "HA 不可达或令牌无效" 2
ok "令牌有效"

# 幂等
if curl -sf "${HA_URL}/api/config/config_entries/entry" "${auth[@]}" 2>/dev/null | jq -e 'any(.domain=="frigate")' >/dev/null; then
  ok "Frigate 集成已存在，跳过"; exit 0
fi

info "创建 Frigate 集成（url=${FRIGATE_URL}）..."
# Frigate flow 是单步：提交 url + validate_ssl，内部会用 async_get_stats 实测
resp=$(curl -sf -X POST "${HA_URL}/api/config/config_entries/flow" "${auth[@]}" \
  -d "{\"handler\":\"frigate\",\"url\":\"${FRIGATE_URL}\",\"validate_ssl\":true}" 2>/dev/null) \
  || die "发起 flow 失败" 2

type=$(echo "$resp" | jq -r '.type // empty')
case "$type" in
  create_entry)
    title=$(echo "$resp" | jq -r '.title // "Frigate"')
    ok "Frigate 集成创建成功：${title}"
    echo "    camera.nursery_cam_01 及检测传感器会自动注册到 HA。"
    echo "    浏览器：设置 → 设备与服务 → Frigate 查看设备。"
    exit 0 ;;
  form)
    err=$(echo "$resp" | jq -r '.errors.base // "未知"')
    die "flow 返回表单（连接测试未通过）：$err。确认 Frigate 在 ${FRIGATE_URL} 可达" 2 ;;
  *)
    die "flow 返回 type=$type，响应：$resp" 2 ;;
esac
