"""결정 대장(decisions.md). 뒤에 더하기만 하고, 이미 적힌 것은 고치거나 지우지 않는다."""
from __future__ import annotations

import datetime as dt
import re

from meeting_notes import store
from meeting_notes.files import read_text
from meeting_notes.paths import ROOT

PATH = ROOT / "decisions.md"
BY = ("에이전트", "사용자")
HEAD = ("# 결정 대장\n\n"
        "언제, 무엇에 대해, 무슨 결정을, 왜 내렸는지. `meeting.py decide`와 `meeting.py knowledge`가 뒤에 더한다. "
        "적힌 것은 고치지 않고, 바뀌면 새 번호로 적는다.\n\n"
        "**사용자**는 이 작업장의 사용자, **에이전트**는 그때 이 작업장에서 일한 세션이다. 읽는 이는 그 대화를 보지 못한 사람이다.\n")
ENTRY = re.compile(r"^## (D\d{4}) · (\S+ \S+) · (\S+)$")
SERIES = "시리즈"
WHOLE = "프로젝트 전체"                # 시리즈의 이름은 영문 소문자라 이것과 겹치지 않는다
UNSAID = "시리즈 안 적힘"              # 시리즈 칸이 생기기 전에 적힌 결정
LABELS = (("series", SERIES), ("about", "무엇에 대해"), ("decision", "결정"), ("why", "왜"), ("evidence", "근거"),
          ("rejected", "고르지 않은 것"), ("undo", "되돌리는 법"))
REQUIRED = ("series", "about", "decision", "why", "evidence")
REPLACES, DECIDED = "바꾼 앞선 결정", "정한 때(나중에 적음)"


def entries() -> list[dict]:
    out: list[dict] = []
    for line in read_text(PATH).splitlines() if PATH.exists() else []:
        if m := ENTRY.match(line):
            out.append({"id": m[1], "at": m[2], "by": m[3]})
        elif out and line.startswith("- ") and ": " in line:
            label, text = line[2:].split(": ", 1)
            out[-1][label] = text
    return out


def known_series(series: str) -> str:
    """있는 시리즈만 받는다. 잘못 친 이름으로 적히면 나중에 그 시리즈에서 찾을 수 없다."""
    names = store.series_names()
    if series not in names:
        raise ValueError(f"없는 시리즈입니다: {series} (있는 것: {', '.join(names) or '없음'})")
    return series


def concerns(entry: dict, series: str) -> bool:
    """그 시리즈에서 볼 결정인가. 시리즈가 적히지 않은 옛 것은 숨기지 않고 보는 쪽이 가린다."""
    return entry.get(SERIES, UNSAID) in (series, WHOLE, UNSAID)


def prepared(by:str = "에이전트", replaces: str = "", decided: str = "", **texts: str) -> dict:
    """적기 전에 모양을 확인한다. 줄바꿈을 없애 항목 하나가 다른 항목처럼 보이지 않게 한다."""
    row = {k: " ".join(str(texts.get(k) or "").split()) for k, _ in LABELS}
    if missing := [label for k, label in LABELS if k in REQUIRED and not row[k]]:
        raise ValueError(f"대장에 적을 것이 비었습니다: {', '.join(missing)}")
    if row["series"] != WHOLE:
        known_series(row["series"])
    if by not in BY:
        raise ValueError(f"누가 정했는지는 {' / '.join(BY)} 가운데 하나입니다: {by}")
    if replaces and replaces not in {e["id"] for e in entries()}:
        raise ValueError(f"대장에 없는 결정입니다: {replaces}")
    if decided:
        dt.date.fromisoformat(decided)
    return {**row, "by": by, "replaces": replaces, "decided": decided}


def append(row: dict) -> str:
    """`prepared`가 낸 것을 대장 끝에 더하고 번호를 낸다."""
    number = f"D{max((int(e['id'][1:]) for e in entries()), default=0) + 1:04d}"
    lines = [f"## {number} · {dt.datetime.now():%Y-%m-%d %H:%M} · {row['by']}", ""]
    lines += [f"- {label}: {row[k]}" for k, label in LABELS if row[k]]
    lines += [f"- {label}: {row[k]}" for k, label in (("replaces", REPLACES), ("decided", DECIDED)) if row[k]]
    new = not PATH.exists()
    with open(PATH, "a", encoding="utf-8", newline="\n") as f:
        f.write((HEAD if new else "") + "\n" + "\n".join(lines) + "\n")
    return number
