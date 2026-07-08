# 测试套件

99 项单测，覆盖 MVP 全部 feature + V2 防窒息状态机 + 推理后端抽象。运行 < 1s，峰值内存 ~57MB。

## 运行

```bash
# 用项目 venv（已装 pytest + pytest-mock + pytest-cov + pytest-timeout）
.venv/bin/python -m pytest tests/ -v

# 仅单测（默认即单测）
.venv/bin/python -m pytest tests/

# 带覆盖率
.venv/bin/python -m pytest tests/ --cov
```

## 测试清单（按 feature）

| feature | 测试文件 | 项数 | 覆盖点 |
|---|---|---|---|
| MQTT 契约 | `test_mqtt_contract.py` | 8 | topic 构造、payload schema、心跳/看门狗常量 |
| 配置加载 | `test_config.py` | 11 | `${ENV}` 展开（字符串/列表/字典/嵌套/未设置）、真实配置加载 |
| 哭声平滑 | `test_smoothing.py` | 11 | 进入/退出 crying、连续帧防抖、5s 退出计时、阈值边界 |
| 音频拉流 | `test_audio_source.py` | 11 | PCM 分片字节计算、`_pump` 切片边界、EOF、ffmpeg 命令构造 |
| YAMNet 推理 | `test_yamnet_inference.py` | 10 | 哭声类别解析（子串/大小写）、置信度聚合、PCM 归一化纯函数、未匹配报错 |
| 推理后端 | `test_backends.py` | 8 | 工厂分发/未知后端报错、onnxruntime EP 过滤、openvino device 回退、输出形状 |
| 健康监测 | `test_health.py` | 7 | 状态优先级（disconnected>degraded>healthy）、推理 stale、恢复 |
| MQTT 客户端 | `test_mqtt_client.py` | 9 | LWT 注册、HA Discovery、crying 发布(RETAIN/event)、心跳 |
| 防窒息 FSM | `test_alarm_fsm.py` | 15 | PENDING/ALARM/CLEAR 转换、10s 持续、unknown 复位、回调 |

## 关键工程教训：OOM 根因与规避

**事故**：首版 `test_yamnet_inference.py` 通过 `import src.yamnet_inference` 连带 `import onnxruntime`——onnxruntime 是 ~1GB 内存的 C++ 库，单测只为验证纯 Python 逻辑（标签解析），却把整个推理运行时拖入内存，导致受限机器 OOM 系统崩溃。

**修复**：v1.2 起 `yamnet_inference.py` 不再直接 `import onnxruntime`，而是委托给 `backends` 抽象层。测试通过 mock `get_backend`（`patched_get_backend` fixture）注入 `FakeBackend`，**真实 onnxruntime/openvino 库永不加载**。后端单测（`test_backends.py`）同样用 `sys.modules` 注入假 `onnxruntime`/`openvino` 模块。内存从 ~1GB 降至 ~57MB。

**原则**：单测验证逻辑，不验证重型运行时库。涉及 `onnxruntime`/`openvino`/`tensorflow` 等重型 import 的被测模块，必须在测试中用 `sys.modules` 拦截，或通过抽象层注入 fake 实现。

## 兜底保障

- `pyproject.toml` 配 `pytest-timeout`：单测超 10s 即终止（防挂起占内存）。
- `_pump` 等含循环的代码，测试用真实 `io.BytesIO`（会 EOF）而非裸 `MagicMock`（read 返回 truthy mock 会无限循环 + 内存膨胀）。

## E2E（规划）

V2 阶段补充：用 mock RTSP 音频源（生成已知 PCM）+ 真实 mosquitto 容器，验证哭声事件端到端流到 MQTT topic。无真实摄像头/模型权重即可跑。
