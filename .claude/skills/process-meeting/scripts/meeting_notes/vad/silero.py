"""Silero VAD 어댑터(ONNX 모델 + `onnxruntime`, `numpy`). `.venv`의 파이썬에서만 불린다.

Silero는 0.032초(512 샘플)마다 말일 확률을 낸다. 확률이 곧 계약의 점수다(0.5 이상 말, 0.1 미만 확실히 아님).
계약의 0.03초 창에는 그 창의 가운데를 덮는 Silero 조각의 확률을 준다.
모델 파일 자리: 환경 변수 `MEETING_SILERO_MODEL`, 없으면 이 파이썬이 든 `.venv`의 `models/silero_vad.onnx`.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

NAME = "silero"
CHUNK, CONTEXT = 512, 64          # Silero v5: 16 kHz에서 512 샘플, 앞 조각의 끝 64 샘플을 붙인다


def model_path() -> Path:
    if given := os.environ.get("MEETING_SILERO_MODEL"):
        return Path(given)
    return Path(sys.prefix) / "models" / "silero_vad.onnx"


def available() -> str | None:
    try:
        from importlib.metadata import version
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except Exception:
        return None
    if not model_path().is_file():
        return None
    return f"onnx {model_path().stat().st_size}B, onnxruntime {version('onnxruntime')}"


def scores(pcm: bytes, rate: int, frame: int) -> list[float]:
    import numpy as np
    import onnxruntime as ort
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    session = ort.InferenceSession(str(model_path()), providers=["CPUExecutionProvider"])
    state = np.zeros((2, 1, 128), np.float32)
    context = np.zeros((1, CONTEXT), np.float32)
    sr = np.array(rate, np.int64)
    count = len(x) // CHUNK
    prob = np.zeros(max(count, 1), np.float32)
    for k in range(count):
        piece = x[k * CHUNK:(k + 1) * CHUNK][None, :]
        out, state = session.run(None, {"input": np.concatenate([context, piece], 1), "state": state, "sr": sr})
        prob[k] = out[0, 0]
        context = piece[:, -CONTEXT:]
    n = len(x) // frame
    middle = ((np.arange(n) + 0.5) * frame / CHUNK).astype(int).clip(0, max(count - 1, 0))
    return [round(float(p), 3) for p in prob[middle]]
