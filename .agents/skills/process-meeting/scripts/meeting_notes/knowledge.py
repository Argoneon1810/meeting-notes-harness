"""시리즈의 지식. 제안은 후보로만 쌓이고, 승인된 것만 다음 회의에 쓰인다."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from meeting_notes import person_notes
from meeting_notes.files import load_json, save_json
from meeting_notes.paths import SERIES

KINDS = {
    "people": ("name", "사람"),
    "glossary": ("term", "용어"),
    "corrections": ("wrong", "자주 틀린 말"),
    "context": ("text", "열린 할 일과 결정"),
}


def folder(series: str) -> Path:
    return SERIES / series / "knowledge"


def load(series: str, kind: str) -> list[dict]:
    if kind not in KINDS and kind != "candidates":
        raise ValueError(f"모르는 종류입니다: {kind} ({', '.join(KINDS)})")
    return load_json(folder(series) / f"{kind}.json", [])


def _save(series: str, kind: str, rows: list[dict]) -> None:
    save_json(folder(series) / f"{kind}.json", rows)


def _log(series: str, action: str, row: dict) -> None:
    path = folder(series) / "log.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": dt.datetime.now().isoformat(timespec="seconds"), "action": action, **row},
                           ensure_ascii=False) + "\n")


def propose(series: str, kind: str, rows: list[dict], meeting: str, origin: str) -> list[dict]:
    key = KINDS[kind][0]
    pending = load(series, "candidates")
    known = load(series, kind)
    if kind == "people":                       # 사람은 이미 등록돼 있으니 메모가 같은지를 본다
        rows = [person_notes.checked(r, known) for r in rows]
        identity, have = person_notes.identity, person_notes.existing(known)
    else:
        identity, have = (lambda r: r[key]), {r[key] for r in known}
    have |= {identity(c["row"]) for c in pending if c["kind"] == kind}
    log = folder(series) / "log.jsonl"
    used = [json.loads(l)["id"] for l in log.read_text(encoding="utf-8").splitlines() if l] if log.exists() else []
    number = max((int(i[1:]) for i in used), default=0)
    added = []
    for row in rows:
        if not str(row.get(key, "")).strip():
            raise ValueError(f"{kind}에는 {key}가 있어야 합니다: {row}")
        if identity(row) in have:
            continue
        if kind == "corrections" and not str(row.get("right", "")).strip():
            raise ValueError(f"corrections에는 right가 있어야 합니다: {row}")
        number += 1
        item = {"id": f"k{number:04d}", "kind": kind, "row": row, "meeting": meeting, "origin": origin}
        pending.append(item)
        added.append(item)
        have.add(identity(row))
        _log(series, "propose", item)
    _save(series, "candidates", pending)
    return added


def decide(series: str, ids: list[str], approve: bool) -> list[dict]:
    pending = load(series, "candidates")
    unknown = set(ids) - {c["id"] for c in pending}
    if unknown:
        raise ValueError(f"후보에 없습니다: {', '.join(sorted(unknown))}")
    done = [c for c in pending if c["id"] in ids]
    if approve:                                # 하나라도 틀리면 아무것도 쌓기 전에 멈춘다
        people = load(series, "people")
        for c in done:
            if c["kind"] == "people":
                person_notes.checked(c["row"], people)
    for c in done:
        if approve:
            rows = load(series, c["kind"])
            if any(c["id"] in (r.get("id"), *(n["id"] for n in r.get("notes", []))) for r in rows):
                pass                           # 도중에 죽은 뒤 다시 돌린 것. 두 번 쌓지 않는다
            elif c["kind"] == "people":
                person_notes.attach(rows, c)
            else:
                rows.append({**c["row"], "id": c["id"], "meeting": c["meeting"], "origin": c["origin"]})
            _save(series, c["kind"], rows)
        _log(series, "approve" if approve else "reject", c)
    _save(series, "candidates", [c for c in pending if c["id"] not in ids])
    return done


def remove(series: str, kind: str, item_id: str) -> dict:
    rows = load(series, kind)
    if kind == "people":
        note = person_notes.detach(rows, item_id)
        if note is None:
            raise ValueError(f"{kind}에 없습니다: {item_id}")
        _save(series, kind, rows)
        _log(series, "remove", {"id": item_id, "kind": kind, "row": note})
        return note
    hit = [r for r in rows if r.get("id") == item_id]
    if not hit:
        raise ValueError(f"{kind}에 없습니다: {item_id}")
    _save(series, kind, [r for r in rows if r.get("id") != item_id])
    _log(series, "remove", {"id": item_id, "kind": kind, "row": hit[0]})
    return hit[0]


def remember_person(series: str, name: str, meeting: str, origin: str) -> bool:
    """사용자가 확인한 화자를 적는다. 새 사람이면 True."""
    rows = load(series, "people")
    for r in rows:
        if r["name"] == name:
            if meeting not in r.setdefault("meetings", []):
                r["meetings"].append(meeting)
                _save(series, "people", rows)
            return False
    rows.append({"name": name, "meetings": [meeting], "meeting": meeting, "origin": origin})
    _save(series, "people", rows)
    return True


def rename_meeting(series: str, old: str, new: str) -> int:
    """한 시리즈 안에서 회의 이름이 바뀌었을 때, 지식이 그 회의를 가리키는 자리를 새 이름으로 바꾼다.
    바꾼 파일 수를 돌려준다. log.jsonl은 지난 기록이므로 고치지 않는다."""
    def swap(value):
        if isinstance(value, dict):
            return {k: swap(v) for k, v in value.items()}
        if isinstance(value, list):
            return [swap(v) for v in value]
        return new if value == old else value
    changed = 0
    for kind in (*KINDS, "candidates"):
        rows = load(series, kind)
        fixed = swap(rows)
        if fixed != rows:
            _save(series, kind, fixed)
            changed += 1
    return changed


def brief(series: str) -> str:
    """받아쓰기와 요약의 지시에 함께 줄 글. 승인된 것만 들어간다."""
    out = []
    people = load(series, "people")
    if people:
        out.append("사람: " + ", ".join(p["name"] + (f"({p['note']})" if p.get("note") else "") for p in people))
    if notes := person_notes.lines(people):
        out.append(notes)
    terms = load(series, "glossary")
    if terms:
        out.append("용어: " + ", ".join(t["term"] + (f"({t['note']})" if t.get("note") else "") for t in terms))
    wrong = load(series, "corrections")
    if wrong:
        out.append("자주 틀린 말(들은 소리가 그럴 때만 참고): "
                   + ", ".join(f"{c['wrong']} → {c['right']}" for c in wrong))
    context = load(series, "context")
    if context:
        out.append("열린 할 일과 결정:\n" + "\n".join(f"- {c['text']} ({c['meeting']})" for c in context))
    return "\n".join(out) or "(아직 쌓인 지식이 없음)"
