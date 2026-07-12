# anti-suffocation（V2 scaffold）

> ⚠️ **本目录不是可用的防窒息产品。BabyMonitor 不是医疗器械，不能替代医用监护仪或人工看护。**

该目录保留未来视频姿态研究的接口骨架，当前不由根目录 `docker-compose.yml` 部署，也不产生 Home Assistant 实体。

## 当前状态

| 模块 | 状态 |
|---|---|
| `alarm_fsm.py` | 已实现并有单元测试；覆盖持续危险、告警、清除和 unknown 复位 |
| `main.py` | scaffold；只记录占位信息并展示 FSM 初始状态，不进入推理循环 |
| `frame_source.py` | scaffold；视频帧生成器未实现 |
| `openvino_inference.py` | scaffold；没有装载或执行可用模型 |
| `pose_classifier.py` | scaffold；检测结果聚合未实现 |
| `mqtt_client.py` | scaffold；视频实体与 alarm 发布未实现 |
| `health.py` | scaffold；视频处理健康监控未实现 |

仓库没有经过真实婴儿场景验证的 `face_down` / `covered` 模型。特别是顶视画面中的口鼻遮挡很难可靠区分；在收集数据、训练、独立评测并完成整条管道前，不得宣称具备防窒息检测能力。

## 未来实现必须复用的外部配置边界

未来代码必须消费与当前音频服务相同的环境契约，而不是在 `config.example.yaml` 或源码中写外部地址与凭据：

- `CAMERA_ID`
- `MQTT_HOST`、`MQTT_PORT`
- `MQTT_USERNAME`、`MQTT_PASSWORD`
- `MQTT_TLS`、`MQTT_CA_CERT`
- `MQTT_DISCOVERY_PREFIX`、`MQTT_TOPIC_PREFIX`

视频 RTSP 变量目前**尚未加入**根目录 `.env.example`，因为视频服务尚未实现。未来实现应先以测试驱动方式把该变量加入统一环境加载与 `.env.example`，再从本地算法 YAML 中移除 `camera.id` 等部署值。配置不应假定 broker、摄像头、HA 或 Frigate 位于特定主机。

未来 MQTT 实现还必须沿用 [`docs/DESIGN.md`](../../docs/DESIGN.md) 的语义：

- retained availability 与 LWT；
- non-retained periodic health/stats；
- retained current pose/alarm state；
- non-retained transition event；
- retained MQTT Discovery；
- camera/service 派生的 unique ID；
- 不依赖固定 HA `entity_id`，不直接调用 HA 或 Frigate。

## 研究与交付门槛

V2 不是“放入一个模型文件即可启用”。在成为可部署功能前至少需要：

1. 定义真实场景数据、标注规范、隐私与保留策略；
2. 训练并导出兼容的模型，记录版本、输入预处理和类别语义；
3. 在独立验证集上预先定义并测量召回、误报和延迟，单独报告 `face_down` 与 `covered`；
4. 实现帧源、预处理、推理、分类、健康和 MQTT 边界；
5. 验证周期推理不依赖运动门控，并验证故障时不会把 unknown 当作安全；
6. 增加真实视频管道与 MQTT 行为测试，再决定是否加入 Compose。

现有 FSM 的持续时间和状态转换只是防抖机制，不证明视觉分类正确，也不能弥补摄像头遮挡、模型漏检或主机故障。
