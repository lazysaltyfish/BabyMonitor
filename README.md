# 宝宝安全健康智能监控系统（Intel 平台）

> ⚠️ **重要：本系统不是医疗器械，不是婴儿猝死综合征（SIDS）预防设备，也不能替代医用级生理监护仪。**
> 详见 [设计文档 §0 安全免责声明](docs/DESIGN.md)。本系统定位为**辅助提醒工具**，存在不可避免的漏报风险，不得作为婴幼儿唯一监护手段。

基于家用 RTSP/ONVIF 摄像头的私有化、低延迟、**容灾优先**的婴儿安全辅助监控系统。架构与完整设计见 [`docs/DESIGN.md`](docs/DESIGN.md)（v1.1 修订版）。

> **实施状态**：MVP 已端到端验证（视频拉流预览、音频哭声检测、HA 看板、看门狗）。T2 本地蜂鸣器暂未接入硬件，报警当前走 T1 手机推送 + T3 看门狗。V2 防窒息微服务为脚手架占位（`alarm_fsm.py` 已完整实现，模型相关模块待训练后填充，见 [`services/anti-suffocation/README.md`](services/anti-suffocation/README.md)）。

## 架构一览

```
摄像头 ──► Frigate(硬解/Motion/ROI/录像/go2rtc) ┐
   │                                            ├──► Mosquitto MQTT ──► Home Assistant ──► 报警(T1推送/T3看门狗)
   └─音频──► 音频微服务(YAMNet 哭声检测)────────┘                                          (容灾优先，fail-loud)
                                                              T2 蜂鸣器：设计预留，当前未接入硬件
```

- **MVP**：CPU 拉流预览、CPU 哭声检测、ROI 动态事件、HA 看板、手机推送报警、看门狗
- **V2**（未启用）：iGPU 硬解、OpenVINO 独立微服务做睡姿/防窒息周期推理、全家联动

## 目录结构

```
BabyMonitor/
├── docs/DESIGN.md              # 设计文档（实施依据）
├── docker-compose.yml          # 服务编排
├── .env.example                # 环境变量模板
├── config/
│   ├── frigate/                # Frigate 配置（硬解/ROI/go2rtc）
│   ├── mosquitto/              # MQTT（强制鉴权）
│   └── homeassistant/          # HA 配置（自动化/看板/免责）
├── services/
│   ├── audio-cry-detect/       # 音频哭声检测微服务（MVP）
│   ├── anti-suffocation/       # 防窒息推理微服务（V2，预留）
│   └── shared/                 # 共享 MQTT 契约
├── models/                     # 模型权重（不入库）
└── scripts/                    # 部署/运维脚本
    ├── gen_mosquitto_passwords.sh       # 生成 MQTT 密码文件
    ├── healthcheck.sh                  # 健康检查 + 看门狗（cron）
    ├── install_ha_frigate_integration.sh # 安装 Frigate HA 集成（第三方组件）
    ├── init_ha_mqtt.sh                 # 创建 HA MQTT 集成 config entry
    ├── init_ha_frigate.sh              # 创建 HA Frigate 集成 config entry
    ├── convert_yamnet_tflite_to_onnx.py # YAMNet 模型转换
    └── verify_inference.py             # 推理验证
```

## 快速开始（MVP）

### 前置条件
- 宿主机：Debian 12（推荐）/ Ubuntu 24.04，已装 Docker + Docker Compose v2
- 摄像头：支持 RTSP（含音频流更佳），与宿主机同局域网
- Intel iGPU（N100 及以上；MVP 仅 CPU 亦可，V2 硬解需要）

### 步骤

```bash
# 1. 克隆 + 配置
cp .env.example .env
# 编辑 .env：填摄像头 RTSP URL、MQTT 凭据、RENDER_GID（getent group render）、CAM01_HOST（宿主机内网 IP）

# 2. 获取 YAMNet 哭声检测模型（音频微服务依赖，缺则容器崩溃重启）
#    默认用 Qualcomm mel 输入版（config.example.yaml 的 input_mode: mel）。
#    从 HuggingFace 下载 YamNet.onnx → 改名 yamnet.onnx，再取标签文件：
#      https://huggingface.co/qualcomm/YamNet
cp <下载的 YamNet.onnx> models/yamnet/yamnet.onnx
#    标签文件 yamnet_labels.txt：521 类，见 models/yamnet/README.md
#
#    （备选）若要波形输入版（mel 预处理 bake 进图，input_mode 改回 waveform）：
#    pip install "tensorflow==2.15.1" "tensorflow-hub<0.17" tf2onnx "onnx==1.15.0"
#    python scripts/convert_yamnet_tflite_to_onnx.py

# 3. 生成 Mosquitto 密码文件（需本地 mosquitto_passwd 或 docker，二选一）
bash scripts/gen_mosquitto_passwords.sh

# 4. 启动全栈
docker compose up -d

# 5. 健康检查
bash scripts/healthcheck.sh

# 6. 访问 Home Assistant
#    http://<宿主机IP>:8123  完成首次引导（创建管理员账号）
#
#    HA 2026.x 起，MQTT 连接和 Frigate 摄像头实体不再走 YAML，需在 HA 里建集成：
#
#    a) MQTT 集成（接收哭声/健康/看门狗实体）：
#       bash scripts/init_ha_mqtt.sh
#       （需先在 HA 界面「左下角头像→长期访问令牌」创建令牌）
#       或手动：设置→设备与服务→添加集成→MQTT，填 127.0.0.1:1883 + .env 的 HA_MQTT 凭据
#
#    b) Frigate 集成（摄像头视频流 + 检测传感器）：
#       # Frigate 集成是第三方组件，先安装到 HA：
#       bash scripts/install_ha_frigate_integration.sh
#       docker compose restart homeassistant
#       # 再建 config entry：
#       bash scripts/init_ha_frigate.sh
#       或手动：设置→设备与服务→添加集成→Frigate，填 http://127.0.0.1:5000
#
#    c) 手机装 Home Assistant Companion App 并登录
#       （哭声/看门狗报警通过它推送，notify.mobile_app_* 依赖此）

# 7. （可选）框选婴儿床 ROI
#    编辑 config/frigate/config.yml 的 cameras.*.zones.crib，然后：
#    docker compose restart frigate
```

### 看门狗（推荐加入 cron）

```bash
# 每 1 分钟跑一次看门狗；服务/网络异常触发本地警报 + MQTT 告警
* * * * * cd /path/to/BabyMonitor && bash scripts/healthcheck.sh --watchdog >> /var/log/babymonitor-watchdog.log 2>&1
```

## 报警容灾通道（见 DESIGN.md §5.4）

| 通道 | 实现 | 状态 | 失效降级 |
|---|---|---|---|
| T1 推送 | HA Companion App 高优先级通知 | ✅ 已接入 | 失败触发 T3 |
| T2 蜂鸣器 | 智能插座 + 蜂鸣器，HA 直接控制（不依赖云） | ⏸ 未接入硬件 | HA 宕机由 T3 兜底 |
| T3 看门狗 | 宿主机 cron 脚本，探测心跳/端口，本地警报音 | ✅ 已接入 | 最后防线 |

> **当前报警仅 T1 + T2**：T2 蜂鸣器设计预留（见 DESIGN.md §5.4），待接入物理硬件后启用。
> **残余风险**：宿主机单点宕机时所有通道静默。生产环境建议加 UPS + 外部冗余看门狗。

## 开发与评测

- AI 模型评测方法见 [`docs/DESIGN.md` §10](docs/DESIGN.md)
- MVP 验收清单见 [`docs/DESIGN.md` §10.2](docs/DESIGN.md)
- 项目开发里程碑见 [`docs/DESIGN.md` §11](docs/DESIGN.md)
- **基础设施约束（改 Docker/HA/Frigate 配置前必读）**：[`docs/INFRASTRUCTURE_CONSTRAINTS.md`](docs/INFRASTRUCTURE_CONSTRAINTS.md) —— 列出无法被单元测试覆盖的部署约束（host 网络、HA 2026.x schema、tzdata 等），违反会导致 recovery mode / 拉不到流 / 实体 unknown 等难排查故障

## 许可与免责

本项目仅供学习与个人家庭辅助使用。**不提供任何明示或暗示的担保**，作者不对任何因使用本系统造成的损失承担责任。本系统**不能替代医用监护设备，不得作为生命安全保障依赖**。
