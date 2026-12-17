"""시리즈별 지식 쌓기."""
from __future__ import annotations

import json
from pathlib import Path

from meeting_notes import knowledge, ledger, store
from meeting_notes.paths import inside


def do_knowledge(a) -> int:
    if a.action == "brief":
        print(knowledge.brief(a.series))
    elif a.action == "list":
        for kind in [*knowledge.KINDS, "candidates"]:
            print(f"== {kind}")
            for r in knowledge.load(a.series, kind):
                print("  " + json.dumps(r, ensure_ascii=False))
    elif a.action == "propose":
        folder = store.find(a.meeting)
        m = store.load(folder)
        if m["series"] != a.series:
            raise ValueError("회의의 시리즈가 다릅니다")
        rows = json.loads(inside(Path(a.file)).read_text(encoding="utf-8"))
        for c in knowledge.propose(a.series, a.kind, rows, m["id"], a.origin or m["origin"]):
            print(f"{c['id']} [{c['kind']}] {json.dumps(c['row'], ensure_ascii=False)}")
        print("후보로만 두었습니다. learn.md의 잣대로 정하고 approve나 reject에 --why와 --evidence를 붙입니다.")
    elif a.action in ("approve", "reject", "remove"):
        _decide_and_write_down(a)
    return 0


def _decide_and_write_down(a) -> None:
    """지식을 바꾸는 일은 이유와 함께 대장에 남는다. 이유가 비면 아무것도 바꾸지 않는다."""
    if a.action == "remove" and not a.kind:
        raise ValueError("뺄 때는 --kind를 붙입니다")
    ids = a.ids.split(",")
    word = {"approve": "쌓음", "reject": "쌓지 않음", "remove": "뺌"}[a.action]
    rows = {c["id"]: c for c in knowledge.load(a.series, "candidates")}
    kinds = sorted({rows[i]["kind"] for i in ids if i in rows})
    undo = {"approve": "; ".join(f"knowledge remove --series {a.series} --kind {rows[i]['kind']} --ids {i}"
                                 for i in ids if i in rows),
            "reject": "다시 propose 하고 approve", "remove": "다시 propose 하고 approve"}[a.action]
    entry = ledger.prepared(series=a.series, about=f"{a.series}의 지식 {', '.join(kinds) or a.kind}", decision=f"{word}: {a.ids}",
                            why=a.why, evidence=a.evidence, undo=undo, by=a.by, replaces=a.replaces)
    if a.action == "remove":
        row = knowledge.remove(a.series, a.kind, a.ids)
        said = [f"{a.ids} {json.dumps(row, ensure_ascii=False)}"]
    else:
        done = knowledge.decide(a.series, ids, a.action == "approve")
        said = [f"{c['id']} {json.dumps(c['row'], ensure_ascii=False)}" for c in done]
    entry["decision"] = f"{word}: " + "; ".join(said)
    number = ledger.append(entry)
    print("\n".join(f"{word}: {s}" for s in said) + f"\n대장에 적음: {number}")


def register(sub) -> None:
    p = sub.add_parser("knowledge", help="시리즈의 지식을 보고, 제안하고, 정한다(정한 까닭은 대장에 남는다)")
    p.add_argument("action", choices=["brief", "list", "propose", "approve", "reject", "remove"])
    p.add_argument("--series", required=True)
    p.add_argument("--kind", choices=list(knowledge.KINDS))
    p.add_argument("--meeting")
    p.add_argument("--file", help="제안할 항목의 JSON 목록")
    p.add_argument("--origin", choices=["external", "agent", "사람"])
    p.add_argument("--ids", default="")
    p.add_argument("--why", default="", help="approve, reject, remove의 까닭(대장에 남음)")
    p.add_argument("--evidence", default="", help="시각, 파일, 사용자의 말")
    p.add_argument("--by", default="에이전트", choices=ledger.BY)
    p.add_argument("--replaces", default="", help="이 결정이 바꾼 앞선 결정의 번호")
    p.set_defaults(func=do_knowledge)
