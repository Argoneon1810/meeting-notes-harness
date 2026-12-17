"""회의 문서의 검사. 형식, 시각, 인용, 칩, 출처를 본다. 내용이 맞는지는 보지 못한다."""
from __future__ import annotations

import re
from pathlib import Path

from meeting_notes import frontmatter, store, topics, transcript, types
from meeting_notes.pairing import seconds

STAMP = re.compile(r"\[(\d{2,3}:[0-5]\d)(?:~(\d{2,3}:[0-5]\d))?\]")
SECTIONS = {"review": ["## 확인이 필요한 곳"]}         # minutes의 것은 녹음의 종류(types.py)가 정한다
BLOCK = re.compile(r"^### \[(\d{2,3}:[0-5]\d)~(\d{2,3}:[0-5]\d)\] \S", re.M)


def _transcript(folder: Path, errors: list[str]) -> list[transcript.Turn]:
    path = folder / store.DOCUMENTS["transcript"]
    if not path.exists():
        errors.append("transcript.md가 없습니다")
        return []
    turns, bad = transcript.parse(frontmatter.body_text(path))
    errors += [f"transcript.md 형식이 다릅니다 — {b}" for b in bad[:10]]
    if not turns:
        errors.append("transcript.md에 말이 한 줄도 없습니다")
    for a, b in zip(turns, turns[1:]):
        if b.seconds < a.seconds:
            errors.append(f"transcript.md 시각이 거꾸로입니다 — {transcript.stamp(b.seconds)}")
    end = seconds(store.load(folder).get("duration", ""))
    if turns and end is not None and turns[-1].seconds > end + 2:
        errors.append(f"transcript.md가 녹음보다 깁니다 — {transcript.stamp(turns[-1].seconds)}")
    return turns


def run(folder: Path) -> tuple[list[str], list[str]]:
    """(틀린 것, 살펴볼 것)."""
    errors: list[str] = []
    notes: list[str] = []
    m = store.load(folder)
    if not m:
        return ["meeting.json이 없습니다"], []
    for kind, name in store.DOCUMENTS.items():
        path = folder / name
        if not path.exists():
            continue
        if (state := frontmatter.state(path)) != "ok":
            errors.append(f"{name}의 머리가 {'없습니다' if state == 'missing' else '깨져 있습니다'}")
            continue
        now = frontmatter.read(path)
        for key, want in store.fields(folder, kind).items():
            if now.get(key) != want:
                errors.append(f"{name}의 {key}가 meeting.json과 다릅니다 — {now.get(key)!r}, 있어야 할 값 {want!r}")
    turns = _transcript(folder, errors)
    stamps = {transcript.stamp(t.seconds) for t in turns}
    lines = {f"[{transcript.stamp(t.seconds)}] {t.speaker}: {t.text}" for t in turns}
    end = seconds(m.get("duration", ""))
    if turns and end:
        marks = [t.seconds for t in turns] + [int(end)]
        for a, b in zip(marks, marks[1:]):
            if b - a >= 60:
                notes.append(f"{transcript.stamp(a)} 뒤로 {b - a}초 동안 글이 없습니다. 침묵인지 빠뜨린 것인지 들어 봅니다")
    for kind in ("minutes", "timeline", "review"):
        path = folder / store.DOCUMENTS[kind]
        if not path.exists() or frontmatter.state(path) != "ok":
            continue
        body = frontmatter.body_text(path)
        needed = [f"## {r}" for r in types.of(m).required] if kind == "minutes" else SECTIONS.get(kind, [])
        for title in needed:
            if title not in body.splitlines():
                errors.append(f"{path.name}에 '{title}'이 없습니다")
        for s in STAMP.finditer(body):
            if not s[2] and s[1] not in stamps and turns:
                errors.append(f"{path.name}의 시각 [{s[1]}]은 글에 없습니다")
        if kind == "timeline":
            blocks = [(seconds(a), seconds(b)) for a, b in BLOCK.findall(body)]
            if not blocks:
                errors.append("timeline.md에 '### [MM:SS~MM:SS] 제목' 구간이 없습니다")
            for (a1, b1), (a2, _) in zip(blocks, blocks[1:]):
                if a2 < a1 or a2 < b1 - 1:
                    errors.append(f"timeline.md의 구간이 뒤집히거나 겹칩니다 — {transcript.stamp(int(a2))}")
            if blocks and end and blocks[-1][1] < end - 120:
                notes.append("timeline.md가 회의의 끝까지 덮지 않습니다")
        if kind == "review" and turns:
            for line in body.splitlines():
                quote = line.removeprefix("> ").strip()
                if line.startswith("> ") and quote not in lines:
                    errors.append(f"review.md의 인용이 글과 다릅니다 — {quote[:60]}")
        if kind == "minutes" and topics.chips(folder) and topics.chips(folder) not in body:
            errors.append("minutes.md의 칩 줄이 meeting.json과 다릅니다(`meeting.py topics`가 낸 줄을 그대로 씁니다)")
    for t in m.get("topics", []):
        if turns and topics.count(turns, t["term"])[0] != t.get("count"):
            errors.append(f"칩 '{t['term']}'의 횟수가 글과 다릅니다")
    return errors, notes
