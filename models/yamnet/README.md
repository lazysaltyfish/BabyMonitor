# YAMNet 模型权重

此目录存放 YAMNet ONNX 模型与标签文件，**权重不入库**（见 `.gitignore`）。

## 当前默认：Qualcomm mel 输入版

`config.example.yaml` 默认 `input_mode: mel`，使用高通 AI Lab 发布的
`YamNet.onnx`（<https://huggingface.co/qualcomm/YamNet>）。

该模型的输入是**已算好的 log-mel 频谱 `(1,1,96,64)`**，而非原始波形
（波形版 YAMNet 会把 mel 预处理 bake 进图）。音频微服务用
`src/mel_frontend.py` 把 16kHz PCM → log-mel 频谱，参数严格对齐
Qualcomm 官方预处理（等价 VGGish：`Spectrogram(n_fft=512, power=1, center=True)`
+ `MelScale(htk)`，详见 `mel_frontend.py` 顶部 docstring）。

### 部署所需文件

```bash
# 1. 从 HuggingFace 下载 YamNet.onnx，改名为约定路径：
cp <下载的 YamNet.onnx> models/yamnet/yamnet.onnx

# 2. 下载 TensorFlow 官方 521 类 class map：
curl -L --fail --silent --show-error \
  https://raw.githubusercontent.com/tensorflow/models/master/research/audioset/yamnet/yamnet_class_map.csv \
  -o models/yamnet/yamnet_class_map.csv

# 3. 取 display_name 列，生成一行一个标签的 UTF-8 文件：
python - <<'PY'
import csv
from pathlib import Path

source = Path("models/yamnet/yamnet_class_map.csv")
target = Path("models/yamnet/yamnet_labels.txt")
with source.open(encoding="utf-8", newline="") as stream:
    labels = [row["display_name"] for row in csv.DictReader(stream)]
assert len(labels) == 521, f"expected 521 labels, got {len(labels)}"
target.write_text("\n".join(labels) + "\n", encoding="utf-8")
PY
```

生成后应有：

- `yamnet.onnx` —— 输入 log-mel 频谱 `(1,1,96,64)`，输出 521 类概率 `(1,521)`
- `yamnet_labels.txt` —— 521 类标签（`Speech` / `Crying, sobbing` / `Screaming` / `Wail, moan` 等）

### 输入约束（关键易踩坑点）

- 采样率 **16 kHz**，单声道，S16LE；
- Qualcomm 版 chunk 长度 **0.98s = 15680 samples**（`app.py` 的 `CHUNK_LENGTH=0.98`）。
  注意 `config.example.yaml` 的 `chunk_seconds: 0.96`（音频源切片）与它不同 ——
  `mel_frontend.py` 会把不足 15680 的样本**零填充**到 0.98s，故 0.96s 切片可用；
  e2e 测试则直接用 0.98s chunk 对齐模型语义。当前生产 `audio_source.py` 每 0.96s
  产生一个 **non-overlap** 片段；`hop_seconds: 0.48` 只用于平滑窗口容量，不会让
  音频源每 0.48s 回调。默认 6 个连续高置信生产片段约需 5.76s。

## 备选：波形输入版（tflite 转换）

如需 YAMNet 官方 TF/Keras 的波形输入版（mel 预处理 bake 进图），
用转换脚本，**并把 config 的 `input_mode` 改回 `waveform`**：

```bash
pip install "tensorflow==2.15.1" "tensorflow-hub<0.17" tf2onnx "onnx==1.15.0" "numpy<2"
python scripts/convert_yamnet_tflite_to_onnx.py \
    --out models/yamnet/yamnet.onnx \
    --labels-out models/yamnet/yamnet_labels.txt
```

- 首次运行需联网（从 TF Hub 拉权重、从 GitHub 拉标签 CSV）。
- 输入：波形 `(None,)`；输出：521 类概率。
