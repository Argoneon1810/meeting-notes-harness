"""말버릇: 시리즈의 모든 화자를 같은 잣대로 세어 보인다. 파일을 쓰지 않는다."""
from __future__ import annotations

from meeting_notes import knowledge, speech, store, topics
from meeting_notes.paths import meeting_dirs

NOT_YET = ("needs-transcript", "needs-speakers")


def do_speech(a) -> int:
    people = [p["name"] for p in knowledge.load(a.series, "people")]
    if not people:
        raise ValueError(f"등록된 사람이 없습니다: {a.series}. 화자 확인을 먼저 합니다")
    meetings: dict[str, dict[str, speech.Sample]] = {}
    for folder in meeting_dirs():
        m = store.load(folder)
        if m.get("series") != a.series or m.get("status") in NOT_YET:
            continue
        names = {s["person"] for s in m["speakers"] if s.get("confirmed") and s["person"] in people}
        meetings[m["id"]] = speech.measure(topics.turns_of(folder), names)
    if not meetings:
        raise ValueError(f"화자를 확인한 회의가 없습니다: {a.series}")
    found = speech.findings(meetings)
    print(f"잰 회의: {', '.join(meetings)}\n")
    for name in people:
        samples = [s[name] for s in meetings.values() if name in s]
        measurable = sum(s.chars >= speech.MIN_CHARS for s in samples)
        print(f"{name}: {sum(s.turns for s in samples)}차례, {sum(s.chars for s in samples)}글자, "
              f"잴 수 있는 회의 {measurable}개")
        mine = [f for f in found if f.person == name]
        if measurable < speech.MIN_MEETINGS:
            print(f"  잴 글이 적음(회의 {speech.MIN_MEETINGS}개에서 {speech.MIN_CHARS}글자씩 있어야 함). "
                  "말버릇이 없다는 뜻이 아님")
        elif not mine:
            print("  되풀이되는 차이 없음. 말버릇이 없다는 뜻이 아님")
        for f in mine:
            values = ", ".join(f"{x:.0f}:{y:.0f}" for x, y in zip(f.mine, f.others))
            print(f"  [{f.strength}] {f.habit} — 본인:남 {values} — {', '.join(f.where)}")
    print("\n단위: 1만 글자당 횟수('한 차례의 글자 수'는 글자 수). 화자끼리 견준 차이일 뿐, 누가 보통인지는 모릅니다.\n"
          "목소리의 크기, 억양, 말끝을 흐리는 것은 글에 남지 않아 세지 못합니다.\n"
          "후보를 보일 때는 한 사람만이 아니라 모두의 것을 함께 보입니다(references/learn.md).")
    return 0


def register(sub) -> None:
    p = sub.add_parser("speech", help="시리즈의 모든 화자의 말버릇을 같은 잣대로 센다(파일을 쓰지 않음)")
    p.add_argument("--series", required=True)
    p.set_defaults(func=do_speech)
