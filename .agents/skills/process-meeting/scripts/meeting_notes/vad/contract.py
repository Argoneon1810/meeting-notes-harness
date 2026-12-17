"""VAD(말소리 판별기) 계약. 하네스는 이것만 알고, 어느 엔진인지는 모른다.

- 입력: 16 kHz 모노 16비트(s16le) 음성 파일 하나.
- 출력: 0.03초(480 샘플) 창마다 0~1 점수 하나. 창의 수는 `샘플 수 // 480`.
- 점수의 뜻은 엔진과 상관없이 같다. 어댑터가 자기 엔진의 값을 이 뜻에 맞춰 바꾼다.
  - `SPEECH` 이상: 이 엔진이 말이라고 판정함.
  - `SURE_SILENT` 미만: 이 엔진을 가장 예민하게 써도 말이 아니라고 함.
- 엔진은 프로젝트 `.venv`의 파이썬에서 돈다(엔진이 하네스의 파이썬과 판이 다를 수 있어서).
  `worker.py`가 그 파이썬에서 돌며 JSON 한 줄로 답한다: `{"engine", "version", "scores"}`.
"""
from __future__ import annotations

from dataclasses import dataclass

RATE = 16000
FRAME = 480                      # 0.03초
SECONDS = FRAME / RATE
SPEECH = 0.5
SURE_SILENT = 0.1


@dataclass(frozen=True)
class Verdict:
    engine: str                  # 예: "webrtc", "silero"
    version: str
    scores: list[float]          # 창마다 0~1


def frames(samples: int) -> int:
    return samples // FRAME
