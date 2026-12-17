"""듣는 일을 돕는 명령: 음량 재기, 잘린 조각 검사 적기, 알아듣지 못한 곳 모으기, 다시 들을 구간 잘라 내기,
조각마다 따로 붙은 화자 이름 묶기. 듣는 것은 음성을 들을 수 있는 모델이 하고, 스크립트는 자리를 짚고 적기만 한다."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from meeting_notes import frontmatter, loudness, media, prep_record, store, transcript
from meeting_notes.files import write_text
from meeting_notes.paths import inside, relative

RANGE = re.compile(r"^(\d{1,3}):([0-5]\d)(?:-(\d{1,3}):([0-5]\d))?$")
CONTEXT = 2.0                     # 다시 들을 구간 앞뒤로 더 자르는 초
RELISTEN_DIR = "relisten"


def _seconds(mm: str, ss: str) -> int:
    return int(mm) * 60 + int(ss)


def do_level(a) -> int:
    lv = loudness.measure(inside(Path(a.file)))
    print(f"평균 {lv.mean_db} dB, 최대 {lv.max_db} dB, 차이 {lv.gap:.1f} dB → "
          f"정규화 {'함' if lv.normalize else '안 함'}(기준 {loudness.GAP_DB:g} dB)")
    return 0


def do_audit(a) -> int:
    """듣는 모델이 잘린 조각 모음을 들은 결과를 적는다. 시각은 모음 파일의 시각으로 받는다."""
    src = inside(Path(a.original))
    record = prep_record.of_original(src)
    if record is None:
        print(f"이 원본의 전처리 기록이 없습니다: {relative(src)}")
        return 2
    runs = {k: r for k, r in record.get("runs", {}).items() if r.get("removed")}
    if not runs:
        print("잘린 조각이 없어 검사할 것이 없습니다.")
        return 0
    if a.clean == bool(a.speech):
        print("--clean(말이 없었음)과 --speech MM:SS,…(말이 들린 모음의 시각) 가운데 하나만 씁니다.")
        return 2
    pieces = next(iter(runs.values()))["removed"]["pieces"]
    found = []
    for item in (a.speech or "").split(","):
        if not item.strip():
            continue
        m = RANGE.match(item.strip())
        if not m:
            print(f"시각은 MM:SS로 씁니다: {item}")
            return 2
        t = _seconds(m[1], m[2])
        hit = next(((s, e, at) for s, e, at in pieces if at <= t <= at + (e - s) + 0.3), None)
        found.append({"mix": transcript.stamp(t),
                      "original": transcript.stamp(int(hit[0] + (t - hit[2]))) if hit else "모음 밖"})
    audit = {"result": "speech" if found else "clean", "speech": found, "by": a.by}
    keys = prep_record.set_audit(src, audit)
    if found:
        print(f"적음({', '.join(keys)}): 잘린 조각에 말이 있었음 — " +
              ", ".join(f"모음 {f['mix']} = 원본 {f['original']}" for f in found))
        for k in keys:
            target = k.split(":")[0]
            print(f"  `prep {relative(src)} --for {target} --no-cut`으로 자르지 않은 것을 다시 만들어 그것을 씁니다.")
    else:
        print(f"적음({', '.join(keys)}): 잘린 조각에 말이 없었음.")
    return 0


def _parts_or_whole(folder: Path) -> list[tuple[str, list[transcript.Turn]]]:
    """이은 글이 있으면 그것(이은 뒤 고친 것이 보이게), 없으면 조각 글들."""
    whole = folder / store.DOCUMENTS["transcript"]
    if whole.exists():
        return [(whole.name, transcript.parse(frontmatter.body_text(whole))[0])]
    return [(p.name, transcript.parse(frontmatter.body_text(p))[0]) for p in transcript.part_files(folder)]


def do_unclear(a) -> int:
    folder = store.find(a.meeting)
    count = 0
    for name, turns in _parts_or_whole(folder):
        for t in transcript.unclear(turns):
            print(f"{name} [{transcript.stamp(t.seconds)}] {t.speaker}: {t.text}")
            count += 1
    print(f"알아듣지 못한 곳 {count}줄. `clip`으로 잘라 다시 듣고, 들리면 그 글을 고칩니다. 끝내 안 들리면 그대로 둡니다.")
    return 0


def _row_at(audio: list[dict], t: float) -> dict:
    """이은 글의 시각 t를 담은 음성. 겹치는 조각은 쓰는 구간으로, 옛 방식은 다음 음성의 시작까지로 가른다."""
    for i, r in enumerate(audio):
        start = r.get("keep_from", r["start"])
        end = r.get("keep_to", audio[i + 1]["start"] if i + 1 < len(audio) else float("inf"))
        if start <= t < end:
            return r
    return audio[-1]


def do_clip(a) -> int:
    folder = store.find(a.meeting)
    out_dir = folder / RELISTEN_DIR
    if a.clean:
        shutil.rmtree(out_dir, ignore_errors=True)
        print(f"지움: {relative(out_dir)}")
        return 0
    m = RANGE.match(a.at or "")
    if not m:
        print("--at MM:SS 또는 MM:SS-MM:SS로 씁니다.")
        return 2
    begin = _seconds(m[1], m[2])
    end = _seconds(m[3], m[4]) if m[3] else begin + 10
    if end <= begin:
        print("--at의 끝이 시작보다 뒤여야 합니다.")
        return 2
    audio = store.load(folder).get("audio", [])
    if not audio:
        print("이 회의에는 음성이 없습니다.")
        return 2
    if a.part:
        if not 1 <= a.part <= len(audio):
            print(f"--part는 1~{len(audio)}입니다.")
            return 2
        row, local = audio[a.part - 1], begin                       # 조각 글의 시각(조각의 처음이 0초)
    else:
        row = _row_at(audio, begin)
        local = begin - row["start"]                               # 이은 글의 시각
    src = folder / row["path"]
    out_dir.mkdir(exist_ok=True)
    dst = out_dir / f"{Path(row['name']).stem}_{transcript.stamp(begin).replace(':', '')}.mp3"
    start = max(0.0, local - CONTEXT)
    media.clip(src, dst, start, end - begin + 2 * CONTEXT, None if a.plain else loudness.RELISTEN)
    print(f"만듦: {relative(dst)} — {row['name']}의 {transcript.stamp(int(start))}부터 "
          f"{end - begin + 2 * CONTEXT:.0f}초({'필터 없음' if a.plain else '다시 듣기 필터'}). "
          "다 들은 뒤 `clip <회의> --clean`으로 지웁니다.")
    return 0


def do_unify(a) -> int:
    """조각마다 따로 붙은 화자 이름을 하나로 묶는다(`화자1#3=화자2#1`: 앞의 것을 뒤의 것으로)."""
    folder = store.find(a.meeting)
    m = store.load(folder)
    path = folder / store.DOCUMENTS["transcript"]
    if m.get("status") != "needs-speakers" or not path.exists():
        print("받아쓴 글을 이은 뒤(화자 확인 전)에만 묶습니다.")
        return 2
    turns, bad = transcript.parse(frontmatter.body_text(path))
    if bad:                                    # 다시 쓰면 이 줄들이 사라진다. 먼저 고치게 한다
        print("transcript.md에 형식이 다른 줄이 있어 묶지 않았습니다. 먼저 고칩니다:\n" + "\n".join(bad[:10]))
        return 1
    labels = {t.speaker for t in turns}
    names = {}
    for pair in a.same:
        old, _, new = pair.partition("=")
        if old not in labels or new not in labels or old == new:
            print(f"글에 없는 이름이거나 같은 이름입니다: {pair}")
            return 2
        if old in names:
            print(f"한 이름을 두 곳으로 묶을 수 없습니다: {old}")
            return 2
        names[old] = new
    if set(names) & set(names.values()):
        print("묶이는 이름이 다른 이름의 묶일 곳이기도 합니다(사슬이나 맞바꾸기). 한 번에 한 방향으로만 묶습니다: "
              + ", ".join(sorted(set(names) & set(names.values()))))
        return 2
    turns = transcript.rename(turns, names)
    write_text(path, frontmatter.render(store.fields(folder, "transcript")) + "\n" + transcript.render(turns))
    kept = dict.fromkeys(t.speaker for t in turns)
    by_label = {s["label"]: s for s in m["speakers"]}
    m["speakers"] = [by_label.get(x, {"label": x, "person": "", "confirmed": False}) for x in kept]
    store.save(folder, m)
    store.sync(folder)
    print(f"묶음: {', '.join(f'{k} → {v}' for k, v in names.items())}. 화자 {len(m['speakers'])}명.")
    return 0


def register(sub) -> None:
    p = sub.add_parser("level", help="음성의 평균·최대 음량과 정규화할지를 보인다")
    p.add_argument("file")
    p.set_defaults(func=do_level)
    p = sub.add_parser("audit", help="잘린 조각 모음을 들은 결과를 전처리 기록에 적는다")
    p.add_argument("original", help="전처리한 원본(inbox/… 또는 processing/…)")
    p.add_argument("--clean", action="store_true", help="잘린 조각에 말이 없었음")
    p.add_argument("--speech", default="", help="말이 들린 모음의 시각 MM:SS[,MM:SS…]")
    p.add_argument("--by", default="", help="들은 모델이나 사람")
    p.set_defaults(func=do_audit)
    p = sub.add_parser("unclear", help="받아쓴 글에서 [불명]·[작은 소리] 자리를 모은다")
    p.add_argument("meeting")
    p.set_defaults(func=do_unclear)
    p = sub.add_parser("clip", help="다시 들을 구간을 다시 듣기 필터로 잘라 낸다")
    p.add_argument("meeting")
    p.add_argument("--at", default="", help="MM:SS 또는 MM:SS-MM:SS")
    p.add_argument("--part", type=int, default=0, help="조각 글(transcript.partN.md)의 시각이면 그 번호")
    p.add_argument("--plain", action="store_true", help="필터 없이")
    p.add_argument("--clean", action="store_true", help="잘라 낸 것을 모두 지운다")
    p.set_defaults(func=do_clip)
    p = sub.add_parser("unify", help="조각마다 따로 붙은 같은 사람의 화자 이름을 묶는다")
    p.add_argument("meeting")
    p.add_argument("--same", action="append", required=True, help="화자1#3=화자2#1 (앞의 것을 뒤의 것으로)")
    p.set_defaults(func=do_unify)
