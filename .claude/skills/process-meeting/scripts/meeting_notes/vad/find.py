"""쓸 수 있는 VAD 엔진을 찾아 판정을 받는다. 하네스(이 파이썬)는 엔진을 직접 불러오지 않는다.

엔진이 든 파이썬: 환경 변수 `MEETING_VAD_PYTHON`, 없으면 프로젝트의 `.venv`.
엔진을 설치하는 일은 하지 않는다. 없으면 빈 목록을 돌려주고, 부르는 쪽이 그에 맞게 한다.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from meeting_notes.paths import venv_python
from meeting_notes.vad.contract import Verdict

WORKER = Path(__file__).resolve().parent / "worker.py"


class VadError(RuntimeError):
    pass


def python() -> Path | None:
    return venv_python(("MEETING_VAD_PYTHON",))


def _ask(args: list[str]) -> dict:
    exe = python()
    if exe is None:
        raise VadError("VAD 엔진이 든 파이썬(.venv)이 없습니다")
    p = subprocess.run([str(exe), "-X", "utf8", "-I", str(WORKER), *args], capture_output=True,
                       stdin=subprocess.DEVNULL)
    try:
        answer = json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise VadError(f"VAD 일꾼의 답을 읽지 못했습니다: {p.stderr.decode('utf-8', 'replace')[-300:]}")
    if p.returncode or "error" in answer:
        raise VadError(f"VAD 일꾼이 멈춤: {answer.get('error', p.returncode)}")
    return answer


def engines() -> dict[str, str]:
    """{엔진 이름: 판}. 파이썬이나 엔진이 없으면 빈 것."""
    if python() is None:
        return {}
    try:
        return _ask(["list"])["engines"]
    except VadError:
        return {}


def judge(pcm: Path) -> list[Verdict]:
    """쓸 수 있는 엔진 모두의 판정."""
    out = []
    for name in sorted(engines()):
        a = _ask(["score", name, str(pcm)])
        out.append(Verdict(a["engine"], a["version"], [float(s) for s in a["scores"]]))
    return out
