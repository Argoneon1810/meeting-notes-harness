"""처리: 화자 확인, 칩, 검사, 단계. 출처가 무엇이든 같은 명령이다."""
from __future__ import annotations

from meeting_notes import check, frontmatter, knowledge, media_lifecycle, store, topics, transcript

SYSTEM = "@system"
UNKNOWN = "?"


def do_speakers(a) -> int:
    folder = store.find(a.meeting)
    m = store.load(folder)
    path = folder / store.DOCUMENTS["transcript"]
    turns = topics.turns_of(folder)
    if not a.map:
        people = {p["name"]: p for p in knowledge.load(m["series"], "people")}
        print("지난 회의에서 확인된 사람: " + (", ".join(people) or "없음"))
        for s in m["speakers"]:
            mine = [t for t in turns if t.speaker in (s["label"], s["person"])]
            same = f" — 같은 이름의 사람이 있음({', '.join(people[s['label']].get('meetings', []))})" \
                if s["label"] in people else ""
            print(f"\n{s['label']}: {len(mine)}차례{same}{' [확인됨: ' + s['person'] + ']' if s['confirmed'] else ''}")
            for t in sorted(sorted(mine, key=lambda t: -len(t.text))[:4], key=lambda t: t.seconds):
                print(f"  [{transcript.stamp(t.seconds)}] {t.text[:90]}")
        print("\n사용자의 답을 받은 뒤: --map 화자1=이름 (모르면 화자1=?, 안내 음성이면 화자1=@system)")
        return 0
    given = dict(x.split("=", 1) for x in a.map)
    labels = {s["label"] for s in m["speakers"]}
    if set(given) != labels or not all(v.strip() for v in given.values()):
        print(f"화자를 모두 답해야 합니다. 있어야 할 것: {', '.join(sorted(labels))}")
        return 2
    if m["status"] != "needs-speakers":
        print(f"화자를 확인할 단계가 아닙니다({m['status']}).")
        return 2
    names = {k: {SYSTEM: "안내 음성", UNKNOWN: k}.get(v, v.strip()) for k, v in given.items()}
    if any(":" in n or len(n) > 40 for n in names.values()):
        print("이름에는 콜론을 쓰지 않고 40자 안으로 씁니다.")
        return 2
    frontmatter.replace_body(path, "\n" + transcript.render(transcript.rename(turns, names)))
    for s in m["speakers"]:
        s["person"], s["confirmed"] = names[s["label"]], given[s["label"]] != UNKNOWN
    m["status"] = "needs-summary"
    store.save(folder, m)
    store.sync(folder)
    new = [n for k, n in names.items() if given[k] not in (SYSTEM, UNKNOWN)
           and knowledge.remember_person(m["series"], n, m["id"], "사람")]
    print(f"확인됨: {', '.join(f'{k} → {n}' for k, n in names.items())}"
          + (f" / 새로 안 사람: {', '.join(new)}" if new else ""))
    return 0


def do_topics(a) -> int:
    folder = store.find(a.meeting)
    if a.terms:
        dropped = topics.apply(folder, [t for t in a.terms.split(",") if t.strip()], a.origin)
        if dropped:
            print("글에 없어 버림: " + ", ".join(dropped))
    for t in store.load(folder).get("topics", []):
        print(f"{t['term']}\t{t['count']}회\t처음 {t['first']}\t{'+'.join(t['origins'])}")
    print("\n회의록에 쓸 칩 줄:\n" + (topics.chips(folder) or "(없음)"))
    return 0


def do_check(a) -> int:
    errors, notes = check.run(store.find(a.meeting))
    for e in errors:
        print("틀림: " + e)
    for n in notes:
        print("살펴볼 것: " + n)
    print("통과" if not errors else f"틀린 것 {len(errors)}개")
    return 1 if errors else 0


def do_status(a) -> int:
    folder = store.find(a.meeting)
    m = store.load(folder)
    if not a.set:
        print(f"{m['id']}: {m['status']} (출처 {m['origin']})")
        return 0
    if a.set in ("ready", "done"):
        missing = [store.DOCUMENTS[k] for k in ("transcript", "minutes", "timeline", "review")
                   if not (folder / store.DOCUMENTS[k]).exists()]
        errors, _ = check.run(folder)
        if missing or errors:
            print("\n".join([f"없음: {x}" for x in missing] + [f"틀림: {e}" for e in errors]))
            return 1
        if m["status"] not in ("needs-summary", "ready"):
            print(f"화자를 먼저 확인합니다(지금 {m['status']}).")
            return 2
        if a.set == "done" and not a.user_reviewed:
            print("사용자가 검토했다고 답한 뒤에 --user-reviewed를 붙입니다.")
            return 2
    store.set_status(folder, a.set)
    print(f"{m['id']}: {m['status']} → {a.set}")
    if a.set == "done":
        after = store.load(folder)
        med = after.get("media")
        if isinstance(med, dict) and med.get("state") == "active":
            med["state"] = "purge_pending"
            store.save(folder, after)
            size = media_lifecycle.format_bytes(int(med.get("size_bytes", 0)))
            pdir = med.get("processing_dir", "")
            print(
                f"정리 허락 대기: {pdir}/ ({size}) — "
                f"유일한 사본이 아니라면 M media-purge {store.full_name(folder)}로 휴지통에 보낼까요?"
            )
    return 0


def do_sync(a) -> int:
    folder = store.find(a.meeting)
    store.sync(folder)
    states = {n: frontmatter.state(folder / n) for n in store.DOCUMENTS.values() if (folder / n).exists()}
    print(", ".join(f"{n}: {s}" for n, s in states.items()))
    return 0


def register(sub) -> None:
    p = sub.add_parser("speakers", help="화자를 보이고, 사용자의 답을 적는다")
    p.add_argument("meeting")
    p.add_argument("--map", action="append", default=[], metavar="화자=이름")
    p.set_defaults(func=do_speakers)
    p = sub.add_parser("topics", help="칩을 더하고 글에서 센다")
    p.add_argument("meeting")
    p.add_argument("--terms", default="", help="쉼표로 나눈 말")
    p.add_argument("--origin", default="agent", choices=["external", "agent", "사람"])
    p.set_defaults(func=do_topics)
    p = sub.add_parser("check", help="형식·시각·인용·칩·출처를 검사한다")
    p.add_argument("meeting")
    p.set_defaults(func=do_check)
    p = sub.add_parser("status", help="단계를 보거나 바꾼다")
    p.add_argument("meeting")
    p.add_argument("--set", choices=store.STATUSES)
    p.add_argument("--user-reviewed", action="store_true")
    p.set_defaults(func=do_status)
    p = sub.add_parser("sync", help="문서의 머리를 meeting.json에 맞춘다")
    p.add_argument("meeting")
    p.set_defaults(func=do_sync)
