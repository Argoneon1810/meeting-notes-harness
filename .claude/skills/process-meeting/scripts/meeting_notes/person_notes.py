"""등록된 사람에게 붙는 메모. 줄(dict)만 다루고 파일은 읽지도 쓰지도 않는다.

메모는 글을 해석할 때만 참고한다. 글(transcript.md)을 고치는 근거가 아니다.
"""
from __future__ import annotations

BASES = ("사용자의 말", "글에서 셈")
NOTHING = "메모 없음(말버릇이 없다는 뜻이 아님)"


def _person(people: list[dict], name: str) -> dict | None:
    return next((p for p in people if p["name"] == name), None)


def identity(row: dict) -> tuple[str, str]:
    return row["name"], row["note"]


def existing(people: list[dict]) -> set[tuple[str, str]]:
    return {(p["name"], n["note"]) for p in people for n in p.get("notes", [])}


def checked(row: dict, people: list[dict]) -> dict:
    """모양을 확인하고 다듬은 줄을 낸다. 이름은 화자 확인으로 등록된 것만 받는다."""
    name, note = (str(row.get(k, "")).strip() for k in ("name", "note"))
    if not name or not note:
        raise ValueError(f"사람 메모에는 name과 note가 있어야 합니다: {row}")
    if row.get("basis") not in BASES:
        raise ValueError(f"사람 메모에는 basis가 있어야 합니다({' / '.join(BASES)}): {row}")
    if _person(people, name) is None:
        raise ValueError(f"등록되지 않은 사람입니다: {name}. 화자 확인으로 먼저 등록합니다")
    return {"name": name, "note": note, "basis": row["basis"]}


def attach(people: list[dict], item: dict) -> None:
    """승인된 후보를 그 사람에게 붙인다. 사람을 새로 만들지 않는다."""
    row = checked(item["row"], people)
    _person(people, row["name"]).setdefault("notes", []).append(
        {"id": item["id"], "note": row["note"], "basis": row["basis"],
         "meeting": item["meeting"], "origin": item["origin"]})


def detach(people: list[dict], item_id: str) -> dict | None:
    """메모 하나를 뗀다. 사람은 남는다. 없으면 None."""
    for p in people:
        for n in p.get("notes", []):
            if n["id"] == item_id:
                p["notes"].remove(n)
                return {"name": p["name"], **n}
    return None


def lines(people: list[dict]) -> str:
    """지식 요약에 넣을 글. 한 사람에게라도 메모가 있으면 메모 없는 사람도 함께 적는다."""
    if not any(p.get("notes") for p in people):
        return ""
    body = [f"- {p['name']}: " + ("; ".join(f"{n['note']} [{n['basis']}]" for n in p.get("notes", [])) or NOTHING)
            for p in people]
    return "사람에 대한 메모(해석에만 참고, 글을 고치는 근거가 아님):\n" + "\n".join(body)
