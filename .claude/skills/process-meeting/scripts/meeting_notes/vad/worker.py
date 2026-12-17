"""`.venv`의 파이썬에서 도는 VAD 일꾼. 하네스의 파이썬이 이것을 따로 불러 JSON 한 줄을 받는다.

    <venv 파이썬> worker.py list                 → {"engines": {"webrtc": "2.0.14.post1", ...}}
    <venv 파이썬> worker.py score <엔진> <pcm>    → {"engine", "version", "scores": [...]}
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))      # 같은 폴더의 어댑터만 불러온다

import silero  # noqa: E402
import webrtc  # noqa: E402

ADAPTERS = {m.NAME: m for m in (webrtc, silero)}
RATE, FRAME = 16000, 480                                         # contract.py와 같은 값


def main(argv: list[str]) -> int:
    if argv[:1] == ["list"]:
        found = {name: v for name, m in ADAPTERS.items() if (v := m.available())}
        print(json.dumps({"engines": found}))
        return 0
    if len(argv) == 3 and argv[0] == "score" and argv[1] in ADAPTERS:
        adapter = ADAPTERS[argv[1]]
        version = adapter.available()
        if not version:
            print(json.dumps({"error": f"{argv[1]}을 쓸 수 없습니다"}))
            return 1
        pcm = Path(argv[2]).read_bytes()
        print(json.dumps({"engine": adapter.NAME, "version": version, "scores": adapter.scores(pcm, RATE, FRAME)}))
        return 0
    print(json.dumps({"error": "쓰는 법: list | score <엔진> <pcm 파일>"}))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
