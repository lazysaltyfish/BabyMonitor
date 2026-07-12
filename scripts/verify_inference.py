#!/usr/bin/env python3
"""
验证 OpenVINO / ONNX Runtime 推理后端在当前环境是否可用（见 docs/DESIGN.md 的「当前音频管道与限制」）。

用途：在不下载真实 YAMNet 模型的前提下，用一个现场构建的占位 ONNX
（纯 Gemm：输入 [1,15360] 波形 → 输出 [1,521] logits）验证：

1. OpenVINO 能否 import、列出设备（WSL2+Intel 核显下实测含 GPU；容器内可能仅 CPU）；
2. OpenVINO 能否直接读 ONNX（无需先转 IR）并完成推理；
3. ONNX Runtime 能否加载同一 ONNX 并完成推理；
4. 两者的平均推理延迟（50 次平均，仅量级参考，dummy 模型不代表真实 YAMNet 性能）。

用法：
    python scripts/verify_inference.py

前置：venv 已装 onnxruntime 与 openvino（见 services/audio-cry-detect/requirements.txt）。
"""
from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import time
from pathlib import Path

log = logging.getLogger("verify_inference")

# 与 YAMNet 一致的输入/输出形状（见 docs/DESIGN.md 的「当前音频管道与限制」）
SAMPLE_RATE = 16000
CHUNK_SECONDS = 0.96
NUM_SAMPLES = int(SAMPLE_RATE * CHUNK_SECONDS)  # 15360
NUM_CLASSES = 521


def build_dummy_onnx(out_path: Path) -> None:
    """用 onnxruntime+onnx 现场构建一个最小占位 ONNX：波形(15360) → 概率(521)。

    模型不学习任何东西，输出近似常量；仅供后端「能否加载/推理」验证，
    不代表真实 YAMNet 的精度或性能。
    """
    import numpy as np
    import onnx
    import onnx.helper as h
    from onnx import TensorProto

    # 纯 Gemm：输入 (1,15360) @ W(15360,521) + B(521) → logits (1,521)。
    # 不用 Softmax —— 该算子在小图上会触发 OpenVINO GPU 插件的 layout 处理 bug
    # （output layout count mismatch），让 GPU 误报失败。Gemm 在 GPU/CPU 都稳。
    inp = h.make_tensor_value_info("waveform", TensorProto.FLOAT, [1, NUM_SAMPLES])
    out = h.make_tensor_value_info("scores", TensorProto.FLOAT, [1, NUM_CLASSES])

    rng = np.random.default_rng(0)
    weight = rng.standard_normal((NUM_SAMPLES, NUM_CLASSES)).astype(np.float32) * 1e-3
    bias = np.zeros(NUM_CLASSES, dtype=np.float32)
    W = h.make_tensor("W", TensorProto.FLOAT, weight.shape, weight.flatten().tolist())
    B = h.make_tensor("B", TensorProto.FLOAT, bias.shape, bias.flatten().tolist())

    gemm = h.make_node("Gemm", ["waveform", "W", "B"], ["scores"])

    graph = h.make_graph([gemm], "dummy_yamnet", [inp], [out], [W, B])
    model = h.make_model(graph, opset_imports=[h.make_opsetid("", 13)])
    model.ir_version = 8  # 兼容 OpenVINO 老前端 + onnxruntime
    onnx.checker.check_model(model)
    onnx.save(model, str(out_path))
    log.info("已构建占位 ONNX：%s（输入 waveform[1,%d] → scores[1,%d]）",
             out_path, NUM_SAMPLES, NUM_CLASSES)


def run_openvino(onnx_path: Path) -> tuple[str, float]:
    """用原生 OpenVINO 加载 ONNX 并推理一次，返回 (实际设备, 延迟 ms)。"""
    import numpy as np
    from openvino import Core  # 2024+ 路径；老版可用 openvino.runtime.Core

    core = Core()
    available = core.available_devices
    requested = "GPU"  # 故意请求 GPU，验证回退逻辑
    device = requested if requested in available else "CPU"
    if device != requested:
        log.info("OpenVINO：请求设备 %s 不可用（可用：%s），回退 %s",
                 requested, available, device)
    else:
        log.info("OpenVINO：可用设备 %s，使用 %s", available, device)

    compiled = core.compile_model(core.read_model(str(onnx_path)), device)
    req = compiled.create_infer_request()
    wav = np.zeros((1, NUM_SAMPLES), dtype=np.float32)

    # warmup + 计时
    req.infer({0: wav})
    t0 = time.perf_counter()
    for _ in range(50):
        req.infer({0: wav})
    elapsed_ms = (time.perf_counter() - t0) / 50 * 1000

    out = req.output_tensors[0].data
    log.info("OpenVINO 推理输出形状：%s（dummy 模型，输出非概率，不求和=1）", out.shape)
    return device, elapsed_ms


def run_onnxruntime(onnx_path: Path) -> tuple[str, float]:
    """用 onnxruntime 加载 ONNX 并推理一次，返回 (provider, 延迟 ms)。"""
    import numpy as np
    import onnxruntime as ort

    available = ort.get_available_providers()
    # 优先 OpenVINO EP（若该分发包提供），否则 CPU
    providers = [p for p in ["OpenVINOExecutionProvider", "CPUExecutionProvider"]
                 if p in available] or ["CPUExecutionProvider"]
    log.info("ONNX Runtime：可用 %s，使用 %s", available, providers)

    sess = ort.InferenceSession(str(onnx_path), providers=providers)
    input_name = sess.get_inputs()[0].name
    wav = np.zeros((1, NUM_SAMPLES), dtype=np.float32)

    # warmup + 计时
    sess.run(None, {input_name: wav})
    t0 = time.perf_counter()
    for _ in range(50):
        sess.run(None, {input_name: wav})
    elapsed_ms = (time.perf_counter() - t0) / 50 * 1000

    out = sess.run(None, {input_name: wav})[0]
    log.info("ONNX Runtime 推理输出形状：%s", np.asarray(out).shape)
    return providers[0], elapsed_ms


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="验证推理后端可用性")
    parser.add_argument("--onnx", default=None,
                        help="占位 ONNX 路径（默认临时文件）")
    args = parser.parse_args()

    print("=" * 60)
    print("推理后端验证（dummy ONNX，不代表真实 YAMNet 性能）")
    print("=" * 60)

    results: list[tuple[str, str, float]] = []  # (backend, detail, ms)

    with tempfile.TemporaryDirectory() as td:
        onnx_path = Path(args.onnx) if args.onnx else Path(td) / "dummy.onnx"
        if not onnx_path.exists() or args.onnx is None:
            try:
                build_dummy_onnx(onnx_path)
            except ImportError as e:
                print(f"[ERROR] 构建 dummy ONNX 缺少依赖：{e}", file=sys.stderr)
                return 1

        # ---- OpenVINO ----
        print("\n[1/2] OpenVINO 后端")
        try:
            dev, ms = run_openvino(onnx_path)
            print(f"  ✓ 可用，设备={dev}，单次推理 {ms:.2f} ms")
            results.append(("openvino", dev, ms))
        except Exception as e:
            print(f"  ✗ 失败：{type(e).__name__}: {e}")

        # ---- ONNX Runtime ----
        print("\n[2/2] ONNX Runtime 后端")
        try:
            prov, ms = run_onnxruntime(onnx_path)
            print(f"  ✓ 可用，provider={prov}，单次推理 {ms:.2f} ms")
            results.append(("onnxruntime", prov, ms))
        except Exception as e:
            print(f"  ✗ 失败：{type(e).__name__}: {e}")

    # ---- 汇总 ----
    print("\n" + "=" * 60)
    print("汇总")
    print("=" * 60)
    if not results:
        print("没有后端可用 —— 请检查 venv 依赖（onnxruntime / openvino）。")
        return 1
    for backend, detail, ms in results:
        print(f"  {backend:14s} ({detail:24s}) {ms:8.2f} ms/次")
    print("\n注意：dummy 模型极小，延迟主要反映框架开销，而非真实 YAMNet 计算量。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
