"""결정 대장에 적고, 앞선 결정을 본다."""
from __future__ import annotations

from meeting_notes import ledger


def do_decide(a) -> int:
    print("대장에 적음: " + ledger.append(ledger.prepared(
        by=a.by, series=ledger.WHOLE if a.whole else a.series, about=a.about, decision=a.decision, why=a.why, evidence=a.evidence, rejected=a.rejected,
        undo=a.undo, replaces=a.replaces, decided=a.decided)))
    return 0


def do_decisions(a) -> int:
    rows = ledger.entries()
    changed = {e[ledger.REPLACES]: e["id"] for e in rows if ledger.REPLACES in e}
    if a.series:
        ledger.known_series(a.series)
    for e in rows:
        if a.series and not ledger.concerns(e, a.series):
            continue
        if a.find and not any(a.find in str(v) for v in e.values()):
            continue
        print(f"{e['id']} {e['at']} {e['by']} [{e.get(ledger.SERIES, ledger.UNSAID)}] | {e.get('무엇에 대해', '')} → {e.get('결정', '')}"
              + (f" [{changed[e['id']]}에서 바뀜]" if e["id"] in changed else ""))
    if not rows:
        print("(아직 적힌 결정이 없음)")
    return 0


def register(sub) -> None:
    p = sub.add_parser("decide", help="결정을 대장(decisions.md) 끝에 적는다")
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--series", help="어느 시리즈의 결정인가")
    where.add_argument("--whole", action="store_true", help="규칙·도구처럼 프로젝트 전체의 결정")
    p.add_argument("--about", required=True, help="무엇에 대해")
    p.add_argument("--decision", required=True)
    p.add_argument("--why", required=True)
    p.add_argument("--evidence", required=True, help="시각, 파일, 사용자의 말")
    p.add_argument("--rejected", default="", help="고르지 않은 것과 까닭")
    p.add_argument("--undo", default="", help="되돌리는 법")
    p.add_argument("--replaces", default="", help="이 결정이 바꾼 앞선 결정의 번호")
    p.add_argument("--by", default="에이전트", choices=ledger.BY)
    p.add_argument("--decided", default="", help="나중에 적을 때 실제로 정한 날(YYYY-MM-DD)")
    p.set_defaults(func=do_decide)
    p = sub.add_parser("decisions", help="대장의 결정을 한 줄씩 본다")
    p.add_argument("--series", default="", help="그 시리즈와 프로젝트 전체의 것, 시리즈가 안 적힌 옛 것만")
    p.add_argument("--find", default="", help="이 말이 들어간 것만")
    p.set_defaults(func=do_decisions)
