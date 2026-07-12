# 测试套件

测试数量以 pytest collection 为准，不维护容易过期的“各子系统固定项数”表：

```bash
uv run --extra dev pytest --collect-only -q
```

新增、参数化或删除测试后应重新运行 collection；不要用文档快照判断覆盖完整性。

## 运行

```bash
# 完整测试；缺少外置模型/运行库时，依赖它们的 e2e 会明确 skip
uv run --extra dev pytest -q

# 详细输出
uv run --extra dev pytest -v

# 不运行带 e2e marker 的测试
uv run --extra dev pytest -m "not e2e" -q

# 只运行真实音频模型 e2e
uv run --extra dev pytest tests/test_e2e_cry_detection.py -v

# 只运行 disposable MQTT broker smoke
uv run --extra dev pytest tests/test_mqtt_broker_e2e.py -v

# 覆盖率
uv run --extra dev pytest --cov
```

## 覆盖范围

| 范围 | 测试文件 | 主要验证 |
|---|---|---|
| V2 AlarmFSM | `test_alarm_fsm.py` | CLEAR/PENDING/ALARM、持续时间、unknown 复位与回调；不代表视频模型可用 |
| RTSP 音频源 | `test_audio_source.py` | PCM 分片、FFmpeg 命令、EOF、状态、退避重连和停止清理 |
| 推理后端 | `test_backends.py` | 后端工厂、OpenVINO 设备回退、ONNX Runtime provider 选择和输出形状 |
| 算法 YAML | `test_config.py` | 环境占位展开和本地算法配置边界 |
| 外部环境 | `test_external_config.py` | 必需值、默认值、TLS、端口、prefix 与 camera ID 验证 |
| 健康聚合 | `test_health.py` | 流状态、推理 stale、诊断数据和恢复 |
| 主程序装配 | `test_main_wiring.py` | 环境设置注入、健康发布、signal/集中清理和无本地基础设施默认值 |
| mel frontend | `test_mel_frontend.py` | 输出形状、padding、dtype、确定性与 Qualcomm 语义校准 |
| MQTT 客户端 | `test_mqtt_client.py` | 线程安全 lifecycle、LWT、readiness marker、legacy Discovery 清理、availability、state/event、health/stats、重连、TLS 与幂等失败清理 |
| MQTT broker smoke | `test_mqtt_broker_e2e.py` | Docker 随机 host port；独立验证 delayed-broker 自动重连/新 retained/graceful stop，以及同一持续运行 broker 上 seed 旧 retained 后由 fresh observer 确认删除；Docker/image 不可用时明确 skip |
| MQTT 契约 | `test_mqtt_contract.py` | 可配置 topic、payload、QoS 约定和 service ID |
| 模型工具 | `test_model_tooling.py` | 官方 YAMNet class map URL 与包逗号 `display_name` 解析 |
| 仓库边界 | `test_repository_boundary.py` | 不携带外部基础设施资产、无运行时直连、CPU 基础 Compose、MQTT readiness HEALTHCHECK 和文档边界 |
| crying 平滑 | `test_smoothing.py` | 连续帧进入、持续低值退出和阈值边界 |
| YAMNet 适配 | `test_yamnet_inference.py` | 类别解析、置信度聚合和 PCM 归一化 |
| 真实音频管道 | `test_e2e_cry_detection.py` | fixture 格式，以及依赖就绪时的 wav → mel → OpenVINO → probability |

## e2e 的真实边界

`test_e2e_cry_detection.py` 的测试按能力分为：

- `test_wav_is_valid_cry_audio` 只检查仓库中的 WAV fixture 格式与能量，不需要模型；
- 模型管道测试通过 `yamnet_model` fixture 加载真实 YAMNet ONNX、标签文件和 OpenVINO；任一依赖缺失时会明确 skip；
- 依赖齐全时，它们验证合法概率、确定性、静音与信号差异、整段滑窗运行以及真实哭声峰值。

这组测试的端到端范围止于 **WAV → mel → 本地模型推理 → 置信度**。它不启动摄像头 RTSP、Docker、真实 broker、HA 或 Frigate，也不验证消息跨网络送达、HA 实体创建、自动化或通知。disposable broker smoke 只启动临时 Mosquitto 容器，不连接用户 MQTT、HA 或其他真实基础设施。仓库没有 HA 实体创建、自动化或通知的自动 e2e，测试文档不得把它们描述为已覆盖。

模型权重不入库。要运行依赖模型的管道测试，需要：

- `models/yamnet/yamnet.onnx`
- `models/yamnet/yamnet_labels.txt`
- 可导入的 OpenVINO 运行库
- `tests/fixtures/baby_cry_41169.wav`（已入库）

## 重型运行库与超时保护

普通单元测试不应真实加载 OpenVINO、ONNX Runtime 或 TensorFlow。后端测试通过 fake 模块与依赖注入验证适配逻辑，避免为纯逻辑测试占用大量内存；真实加载只留在显式 e2e 路径。

`pyproject.toml` 为单测设置 10 秒 timeout。测试循环读取时使用有 EOF 的真实 buffer 或受控 fake，避免无界 `MagicMock.read()` 造成无限循环。
