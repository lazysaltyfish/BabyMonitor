# YAMNet 模型权重

此目录存放 YAMNet ONNX 模型与标签文件，**权重不入库**（见 `.gitignore`）。

## 生成方式

```bash
# 需要：tensorflow tensorflow-hub tf2onnx onnxruntime
python scripts/convert_yamnet_tflite_to_onnx.py \
    --out models/yamnet/yamnet.onnx \
    --labels-out models/yamnet/yamnet_labels.txt
```

生成后应有：
- `yamnet.onnx` —— 输入波形 (None,)，输出概率 (None, 521)
- `yamnet_labels.txt` —— 521 类标签，每行一个

## 注意

- 首次运行需联网（从 TF Hub 拉权重、从 GitHub 拉标签 CSV）。
- 输入约束：**16 kHz 单声道 S16LE PCM，0.96s 片段**（见 `docs/DESIGN.md` §5.2.3）。
- 若用 mel 输入版本的 YAMNet，请同步修改 `services/audio-cry-detect/src/yamnet_inference.py` 的预处理。
