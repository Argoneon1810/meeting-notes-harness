"""주요 토픽(칩). 글에 실제로 나오는 말만 남기고 횟수와 처음 나온 시각을 센다."""
from __future__ import annotations

import re
from pathlib import Path

from meeting_notes import frontmatter, store, transcript


def squeeze(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def turns_of(folder: Path) -> list[transcript.Turn]:
    path = folder / store.DOCUMENTS["transcript"]
    return transcript.parse(frontmatter.body_text(path))[0] if path.exists() else []


def count(turns: list[transcript.Turn], term: str) -> tuple[int, str]:
    needle, total, first = squeeze(term), 0, ""
    for t in turns:
        n = squeeze(t.text).count(needle) if needle else 0
        if n and not first:
            first = transcript.stamp(t.seconds)
        total += n
    return total, first


def apply(folder: Path, terms: list[str], origin: str) -> list[str]:
    """칩을 더한다. 이미 있으면 출처만 더한다. 글에 없어 버린 말을 낸다."""
    turns = turns_of(folder)
    if not turns:
        raise ValueError("글(transcript.md)이 있어야 칩을 셀 수 있습니다")
    m = store.load(folder)
    by_key = {squeeze(t["term"]): t for t in m.get("topics", [])}
    dropped = []
    for raw in terms:
        term = raw.strip()
        n, first = count(turns, term)
        if not n:
            dropped.append(term)
            continue
        row = by_key.setdefault(squeeze(term), {"term": term, "origins": []})
        row.update(count=n, first=first)
        if origin not in row["origins"]:
            row["origins"].append(origin)
    m["topics"] = sorted(by_key.values(), key=lambda t: (-t["count"], t["term"]))
    store.save(folder, m)
    store.sync(folder)
    return dropped


def chips(folder: Path) -> str:
    return " ".join(f"`{t['term']}`" for t in store.load(folder).get("topics", []))
