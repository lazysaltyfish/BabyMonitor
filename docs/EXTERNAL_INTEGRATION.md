# 外部系统最小集成指南

> ⚠️ **安全免责声明：BabyMonitor 不是医疗器械，不是 SIDS 预防设备，也不能替代医用监护仪或人工看护。系统存在误报、漏报和不可用风险。**

BabyMonitor 不部署或修改 Mosquitto、Home Assistant、Frigate。操作者只需在已有系统中完成以下三项人工配置。示例中的 `<mqtt-host>`、`<broker-password>`、`<business-prefix>` 等都是占位符，必须替换成实际部署值；不要假定任何固定主机地址。

## 1. Mosquitto：创建 BabyMonitor 发布账户

在现有 broker 中创建 BabyMonitor 专用账户，并把用户名、密码、主机、端口和 TLS 设置填入项目 `.env`：

```dotenv
MQTT_HOST=<mqtt-host>
MQTT_PORT=<mqtt-port>
MQTT_USERNAME=babymonitor
MQTT_PASSWORD=<broker-password>
MQTT_TLS=<true-or-false>
MQTT_CA_CERT=<optional-container-ca-path>
MQTT_TOPIC_PREFIX=<business-prefix>
MQTT_DISCOVERY_PREFIX=<discovery-prefix>
```

该账户的最小 ACL 意图如下：

| 主体 | Publish | Subscribe |
|---|---|---|
| BabyMonitor 账户 | `<business-prefix>/#`、`<discovery-prefix>/#` | 不需要 |

BabyMonitor 只发布业务消息和 retained MQTT Discovery 配置，不消费 broker topic。账户创建、密码存储、ACL 语法、监听器和证书配置均按现有 Mosquitto 运维方式完成，本仓库不生成或安装这些配置。

使用私有 CA 时，`MQTT_CA_CERT` 填容器内路径，并按 [README 的私有 CA 挂载示例](../README.md#私有-ca-挂载)用本地 Compose override 把宿主证书只读挂载到同一路径；基础 Compose 不会自动挂载证书。

## 2. Home Assistant：连接同一个 broker 并启用 Discovery

在 Home Assistant 已有的 MQTT 集成中填写 `<mqtt-host>`、`<mqtt-port>` 和该环境自己的 broker 凭据，并保持 MQTT Discovery 启用。HA 使用的 broker 账户必须能够订阅 `<business-prefix>/#` 与 `<discovery-prefix>/#`；这与只发布的 BabyMonitor 账户是两个权限角色。

若 `MQTT_DISCOVERY_PREFIX` 使用默认值以外的前缀，HA MQTT integration 的 Discovery prefix **必须设置为同一个值**，否则 HA 不会订阅 BabyMonitor 发布的配置 topic。设置位置与 Discovery 语义见 [Home Assistant 官方 MQTT Discovery 文档](https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery)。

BabyMonitor 启动后会通过 retained Discovery 自动注册哭声、可用性、处理健康、最新置信度和最近推理时间实体。无需实体 YAML；实际实体名称、看板、自动化和通知目标由该 HA 安装自行管理。

crying entity 已迁移到 service-scoped Discovery identity：object 为 `{service}_crying`，unique ID 为 `{camera_id}_{service}_crying`。服务启动时会先发布旧 Discovery topic 的空 retained payload tombstone。已有 HA 安装应核对 entity registry，并检查、更新仍引用旧 crying 实体的 automation。

历史版本还使用过固定 `homeassistant` 前缀和错误的 `bm` health node。服务会清理固定历史 topic 以及当前 `<discovery-prefix>` 下的等价 topic。若 BabyMonitor 账户只允许发布自定义 Discovery prefix、无权发布历史 `homeassistant/#`，应临时 ACL 授权，或由 broker 管理员执行以下精确的 empty retained tombstone（替换 `{camera_id}`、`{service}` 和连接参数）：

```bash
mosquitto_pub <broker-options> -t 'homeassistant/binary_sensor/{camera_id}/crying/config' -n -r -q 1
mosquitto_pub <broker-options> -t 'homeassistant/binary_sensor/bm/{service}_health/config' -n -r -q 1
mosquitto_pub <broker-options> -t '<discovery-prefix>/binary_sensor/{camera_id}/crying/config' -n -r -q 1
mosquitto_pub <broker-options> -t '<discovery-prefix>/binary_sensor/bm/{service}_health/config' -n -r -q 1
```

空 payload 加 retained 会删除 broker 保存的旧配置；不要向这些 topic 发布普通空字符串文本或新的 JSON。

### 人工 HA 验收清单

本次仓库验证**不连接真实 Home Assistant**；以下项目必须由操作者在自己的 HA 环境中人工确认：

- 启动 BabyMonitor 后，哭声、availability、health、confidence 和 last-inference 实体通过 Discovery 自动出现；
- 异常终止服务进程后，broker 发布 LWT `offline`，依赖 availability 的实体显示 `unavailable`；
- 在 availability 仍在线但 health reports 停止的场景中，health entity 在 60 秒 expiry 后显示 `unavailable`；
- 重启服务后，Discovery、`online` availability 与 retained 当前 crying state 恢复，实体重新可用；
- 从旧 crying/health Discovery identity 升级时，核对旧 crying/health 的 entity registry 记录以及引用旧实体的自动化。

## 3. Frigate：独立配置摄像头

在现有 Frigate 中使用其当前支持的 UI 或配置流程添加摄像头、录像、区域和保留策略。Frigate 与 BabyMonitor 可以各自读取摄像头提供的流，但两者没有 BabyMonitor URL、共享帧缓存或控制链接；Frigate 是否存在不影响音频服务的 MQTT 契约。
