"""WebRTC VAD 어댑터(`webrtcvad-wheels`). `.venv`의 파이썬에서만 불린다.

WebRTC는 창마다 말/아님만 내고, 엄격함 단계가 0(가장 예민)~3(가장 엄격)이다. 계약의 점수로 바꾸는 법:
가장 엄격한 단계(3)도 말이라 하면 1.0(말), 덜 엄격한 단계에서만 말이라 하면 0.2~0.4(말인지 모름),
가장 예민한 단계(0)도 아니라 하면 0.0(확실히 말 아님).
"""
from __future__ import annotations

NAME = "webrtc"
BY_MODE = {3: 1.0, 2: 0.4, 1: 0.3, 0: 0.2}


def score_of(modes_saying_speech: set[int]) -> float:
    """말이라고 한 단계들 → 계약의 점수. 시험하기 쉽게 엔진과 떼어 둔다."""
    for mode in (3, 2, 1, 0):
        if mode in modes_saying_speech:
            return BY_MODE[mode]
    return 0.0


def available() -> str | None:
    try:
        from importlib.metadata import version
        import webrtcvad  # noqa: F401
        return version("webrtcvad-wheels")
    except Exception:
        return None


def scores(pcm: bytes, rate: int, frame: int) -> list[float]:
    import webrtcvad
    vads = {m: webrtcvad.Vad(m) for m in range(4)}
    out = []
    for i in range(len(pcm) // (frame * 2)):
        chunk = pcm[i * frame * 2:(i + 1) * frame * 2]
        said = set()
        for m in (3, 2, 1, 0):
            if vads[m].is_speech(chunk, rate):
                said = {m}
                break
        out.append(score_of(said))
    return out
