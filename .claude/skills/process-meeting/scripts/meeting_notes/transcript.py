"""공통 글의 형식. 어디서 온 글이든 `[MM:SS] 화자: 말` 한 줄씩이다(60분을 넘으면 60, 61로 이어 쓴다)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

LINE = re.compile(r"^\[(\d{2,3}):([0-5]\d)\] ([^:\n]{1,40}): (.+)$")


@dataclass(frozen=True)
class Turn:
    seconds: int
    speaker: str
    text: str


def stamp(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def render(turns: list[Turn]) -> str:
    return "".join(f"[{stamp(t.seconds)}] {t.speaker}: {t.text}\n" for t in turns)


def parse(text: str) -> tuple[list[Turn], list[str]]:
    """(차례, 형식에 어긋난 줄). 빈 줄과 제목 줄은 건너뛴다."""
    turns, bad = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        m = LINE.match(line)
        if m:
            turns.append(Turn(int(m[1]) * 60 + int(m[2]), m[3].strip(), m[4].strip()))
        else:
            bad.append(f"{n}행: {line[:60]}")
    return turns, bad


def shift(turns: list[Turn], seconds: int) -> list[Turn]:
    return [Turn(t.seconds + seconds, t.speaker, t.text) for t in turns]


def rename(turns: list[Turn], names: dict[str, str]) -> list[Turn]:
    return [Turn(t.seconds, names.get(t.speaker, t.speaker), t.text) for t in turns]


PART = re.compile(r"^transcript\.part(\d+)\.md$")
UNCLEAR = re.compile(r"\[(불명|작은 소리[^\]]*)\]")
EDGE = 15                         # 경계 앞뒤로 보여 줄 초


def part_files(folder: Path) -> list[Path]:
    """`transcript.partN.md`를 번호 차례로(part10이 part2보다 앞에 오지 않게)."""
    found = [(int(m[1]), p) for p in folder.glob("transcript.part*.md") if (m := PART.match(p.name))]
    return [p for _, p in sorted(found)]


def join(pieces: list[tuple[list[Turn], dict]]) -> tuple[list[Turn], list[str]]:
    """조각마다 (조각의 처음을 0초로 쓴 글, 음성 칸) → (이은 글, 경계마다 보여 줄 줄).

    음성 칸에 `keep_from`/`keep_to`(겹치는 조각)가 있으면 그 구간의 줄만 쓰고, 화자 이름 뒤에 `#조각 번호`를 붙인다.
    없으면(옛 방식으로 나눈 것) 시작 시각만 더해 그대로 잇는다.
    """
    overlapped = len(pieces) > 1 and all("keep_from" in row for _, row in pieces)
    out: list[Turn] = []
    shifted = [shift(turns, int(round(row["start"]))) for turns, row in pieces]
    for n, (turns, (_, row)) in enumerate(zip(shifted, pieces), 1):
        if not overlapped:
            out += turns
            continue
        last = n == len(pieces)
        out += [Turn(t.seconds, f"{t.speaker}#{n}", t.text) for t in turns
                if row["keep_from"] <= t.seconds and (t.seconds < row["keep_to"] or last)]
    edges = []
    if overlapped:
        for n in range(1, len(pieces)):
            at = pieces[n - 1][1]["keep_to"]
            edges.append(f"--- 경계 {stamp(int(at))} (조각 {n} → {n + 1})")
            for k in (n - 1, n):
                edges += [f"  조각{k + 1} [{stamp(t.seconds)}] {t.speaker}: {t.text}" for t in shifted[k]
                          if at - EDGE <= t.seconds < at + EDGE]
    return out, edges


def unclear(turns: list[Turn]) -> list[Turn]:
    """`[불명]`, `[작은 소리: …]`가 든 줄."""
    return [t for t in turns if UNCLEAR.search(t.text)]
