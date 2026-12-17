"""회의 옮기기: 다른 시리즈로 옮기거나 이름을 바꾼다. 머리와 meeting.json은 스크립트가 맞춘다.

같은 시리즈에서 이름만 바꾸면 그 시리즈의 지식이 옛 이름을 가리키던 자리도 바꾼다.
다른 시리즈로 옮기면 확인된 화자를 새 시리즈의 사람으로 적고, 옛 시리즈의 지식은 건드리지 않는다
(시리즈의 지식은 섞지 않는다. 옮길 지식은 `knowledge propose`·`approve`로 새 시리즈에 다시 쌓는다).
"""
from __future__ import annotations

from meeting_notes import knowledge, media_lifecycle, store

SYSTEM_PERSON = "안내 음성"


def do_move(a) -> int:
    folder = store.find(a.meeting)
    before = store.load(folder)
    old_series, old_id = before.get("series", folder.parents[1].name), folder.name
    old_name = (
        old_id[11:]
        if len(old_id) > 11 and store.DATE.match(old_id[:10]) and old_id[10] == "-"
        else None
    )
    target = store.move(folder, a.series, a.name)
    m = store.load(target)
    try:
        media_lifecycle.rename_processing_dir(target, old_series, old_id, a.series, m["id"])
    except BaseException:
        store.move(target, old_series, old_name)
        raise
    print(f"옮김: {old_series}/{old_id} → {store.full_name(target)}")
    if a.series == old_series:
        if m["id"] != old_id and (n := knowledge.rename_meeting(a.series, old_id, m["id"])):
            print(f"지식 파일 {n}개가 가리키던 회의 이름을 바꿈")
        return 0
    new = [s["person"] for s in m.get("speakers", [])
           if s.get("confirmed") and s["person"] != SYSTEM_PERSON
           and knowledge.remember_person(a.series, s["person"], m["id"], "사람")]
    if new:
        print(f"{a.series}에 새로 적은 사람: {', '.join(new)}")
    print(f"{old_series}의 지식은 그대로 둠. 옮길 것은 knowledge propose·approve로 {a.series}에 다시 쌓습니다.")
    return 0


def register(sub) -> None:
    p = sub.add_parser("move", help="회의를 다른 시리즈로 옮기거나 이름을 바꾼다(머리와 meeting.json을 맞춤)")
    p.add_argument("meeting", help="시리즈/회의")
    p.add_argument("--series", required=True, help="옮길 시리즈(이름만 바꿀 때는 지금 시리즈)")
    p.add_argument("--name", help="날짜를 뺀 새 이름(빼면 지금 이름)")
    p.set_defaults(func=do_move)
