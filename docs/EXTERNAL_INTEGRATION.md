# 外部系统最小集成指南

BabyMonitor 不部署或修改 Mosquitto、Home Assistant、Frigate。操作者只需在已有系统中完成以下三项人工配置。示例中的 `<mqtt-host>`、`<broker-password>`、`<business-prefix>` 等都是占位符，必须替换成实际部署值；不要假定任何固定主机地址。

## 1. Mosquitto：创建 BabyMonitor 发布账户

在现有 broker 中创建 BabyMonitor 专用账户，并把用户名、密码、主机、端口和 TLS 设置填入项目 `.env`：

```dotenv
MQTT_HOST=<mqtt-host>
MQTT_PORT=<mqtt-port>
MQTT_USERNAME=babymonitor
MQTT_PASSWORD=<broker-password>
MQTT_TLS=<true-or-false>
MQTT_CA_CERT=<optional-private-ca-path>
MQTT_TOPIC_PREFIX=<business-prefix>
MQTT_DISCOVERY_PREFIX=<discovery-prefix>
```

该账户的最小 ACL 意图如下：

| 主体 | Publish | Subscribe |
|---|---|---|
| BabyMonitor 账户 | `<business-prefix>/#`、`<discovery-prefix>/#` | 不需要 |

BabyMonitor 只发布业务消息和 retained MQTT Discovery 配置，不消费 broker topic。账户创建、密码存储、ACL 语法、监听器和证书配置均按现有 Mosquitto 运维方式完成，本仓库不生成或安装这些配置。

## 2. Home Assistant：连接同一个 broker 并启用 Discovery

在 Home Assistant 已有的 MQTT 集成中填写 `<mqtt-host>`、`<mqtt-port>` 和该环境自己的 broker 凭据，并保持 MQTT Discovery 启用。HA 使用的 broker 账户必须能够订阅 `<business-prefix>/#` 与 `<discovery-prefix>/#`；这与只发布的 BabyMonitor 账户是两个权限角色。

BabyMonitor 启动后会通过 retained Discovery 自动注册哭声、可用性、处理健康、最新置信度和最近推理时间实体。无需实体 YAML；实际实体名称、看板、自动化和通知目标由该 HA 安装自行管理。

## 3. Frigate：独立配置摄像头

在现有 Frigate 中使用其当前支持的 UI 或配置流程添加摄像头、录像、区域和保留策略。Frigate 与 BabyMonitor 可以各自读取摄像头提供的流，但两者没有 BabyMonitor URL、共享帧缓存或控制链接；Frigate 是否存在不影响音频服务的 MQTT 契约。
