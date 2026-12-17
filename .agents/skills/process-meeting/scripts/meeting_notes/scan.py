"""새로 들어온 것을 찾는다: txt를 md로, 머리 없는 md에 머리를, 짝 없는 음성은 알리기만.

세션 시작 훅과 `meeting.py scan`이 함께 쓴다. 두 번 돌려도 결과가 같아야 한다.
"""
from __future__ import annotations

from pathlib import Path

from meeting_notes import external_stt, frontmatter, media, media_lifecycle, pairing, paths, prep_record, store, transcript
from meeting_notes.files import load_json, sha256, write_text
from meeting_notes.paths import AUDIO_SUFFIXES, INBOX, OPUS, meeting_dirs, relative

KIND_BY_NAME = {v: k for k, v in store.DOCUMENTS.items()}
INBOX_README = "README.md"


def _hashes_in_inbox() -> set[str]:
    return {str(frontmatter.read(p).get("source_hash", "")) for p in INBOX.glob("*.md") if frontmatter.state(p) == "ok"}


def convert_txt(events: list[str]) -> None:
    known, waiting = store.known_hashes(), _hashes_in_inbox()
    for txt in sorted(INBOX.glob("*.txt")):
        digest = sha256(txt)
        if digest in waiting:
            continue
        if digest in known:
            events.append(f"중복: {relative(txt)}은 이미 회의 {known[digest]}에 있습니다. 건드리지 않았습니다.")
            continue
        md = txt.with_suffix(".md")
        if md.exists():
            events.append(f"확인 필요: {relative(md)}이 이미 있어 {relative(txt)}을 바꾸지 않았습니다.")
            continue
        doc = external_stt.read_external_text(txt)
        if doc is None:
            events.append(f"확인 필요: {relative(txt)}의 형식을 모릅니다. 바꾸지 않았습니다.")
            continue
        head = frontmatter.render({
            "kind": doc.kind, "origin": doc.origin, "title": doc.title, "date": doc.date,
            "duration": transcript.stamp(doc.duration), "source_hash": digest,
            "status": "needs-speakers" if doc.kind == "transcript" else "", "source_name": txt.name,
            "date_from": doc.date_from, "speakers_given": doc.speakers})
        write_text(md, head + "\n" + (transcript.render(doc.turns) if doc.kind == "transcript" else doc.body))
        events.append(f"바꿈: {relative(txt)} → {relative(md)} ({'글' if doc.kind == 'transcript' else '외부 요약 참고'}, 원본은 그대로)")


def ensure_frontmatter(events: list[str]) -> None:
    targets: list[tuple[Path, dict]] = []
    for md in sorted(INBOX.glob("*.md")):
        if md.name != INBOX_README:
            targets.append((md, {"title": md.stem}))
    for d in meeting_dirs():
        for md in sorted(d.glob("*.md")):
            targets.append((md, store.fields(d, KIND_BY_NAME.get(md.name, "")) if (d / "meeting.json").exists()
                            else {"id": d.name, "series": d.parents[1].name, "kind": KIND_BY_NAME.get(md.name, "")}))
    for md, fields in targets:
        state = frontmatter.state(md)
        if state == "broken":
            events.append(f"확인 필요: {relative(md)}의 머리가 깨져 있어 건드리지 않았습니다.")
        elif state == "missing" and frontmatter.insert(md, fields):
            events.append(f"머리를 넣음: {relative(md)} (모르는 칸은 비움)")


def report_audio(events: list[str]) -> None:
    for p in sorted(INBOX.iterdir()):
        if p.suffix.lower() not in AUDIO_SUFFIXES:
            continue
        try:
            pair = pairing.find(p)
        except (media.MediaError, OSError) as e:
            events.append(f"확인 필요: {relative(p)} — {e}")
            continue
        if pair.verdict == "none" and prep_record.of_output(p):
            events.append(f"대기: {relative(p)} — 외부 STT에 올릴 전처리본. 외부 도구에서 받은 글을 inbox에 넣으면 "
                          "이 파일과 짝이 됩니다.")
        elif pair.verdict == "none":
            events.append(f"새 음성: {relative(p)} — 짝이 없습니다. 처리 첫 단계에서 전처리(`meeting.py prep`)하거나 `meeting.py audio`로 줄입니다.")
        elif pair.verdict == "ambiguous":
            events.append(f"확인 필요: {relative(p)} — 짝인지 애매합니다({pair.reason}). 줄이지 말고 사용자에게 묻습니다.")


def report_waiting(events: list[str]) -> None:
    for md in sorted(INBOX.glob("*.md")):
        if md.name != INBOX_README and frontmatter.state(md) == "ok":
            events.append(f"대기: {relative(md)} — 시리즈를 정해 회의로 넣어야 합니다.")
    sets: dict[str, list[Path]] = {}
    for p in sorted(INBOX.glob(f"*{OPUS}")):
        if prep_record.is_removed_mix(p):
            continue                                        # 잘린 조각 모음은 회의로 넣는 것이 아니다
        sets.setdefault(media.CHUNK.sub("", p.stem), []).append(p)
    for base, files in sets.items():
        what = relative(files[0]) if len(files) == 1 else f"{relative(files[0])} 외 조각 {len(files) - 1}개(모두 함께)"
        events.append(f"대기: {what} — 줄인 음성. 같은 녹음의 글이 있으면 그 글과 함께 회의로 넣고, "
                      "없을 때만 받아씁니다.")
    for record_path in sorted(INBOX.glob(f"*{prep_record.SUFFIX}")):
        original = INBOX / str(load_json(record_path, {}).get("original", ""))
        record = prep_record.of_original(original) if original.is_file() else None
        if record and (keys := prep_record.pending_audits(record)):
            removed = record["runs"][keys[0]]["removed"]["file"]
            events.append(f"검사 필요: {relative(INBOX / removed)} — 전처리에서 잘라 낸 소리. 음성을 들을 수 있는 "
                          f"모델이 들어 보고 `audit {relative(original)}`로 결과를 적습니다({', '.join(keys)}).")
    for d in meeting_dirs():
        m = store.load(d)
        if m and m.get("status") not in ("ready", "done"):
            events.append(f"진행 중: {store.full_name(d)} — {m.get('status')} (출처 {m.get('origin')})")


def report_processing(events: list[str]) -> None:
    """`processing/` 보관·정리 허락 대기·복원·고아·미검사 상태를 읽기 전용으로 보고한다(meeting.json 미수정)."""
    dirs = meeting_dirs()
    if not dirs:
        if paths.PROCESSING.exists():
            subdirs = [p for p in paths.PROCESSING.iterdir() if p.is_dir() and not p.name.startswith(".")]
            if subdirs:
                total = sum(media_lifecycle.dir_size(p) for p in subdirs)
                events.append(
                    f"보관 중: processing/ {len(subdirs)}개 ({media_lifecycle.format_bytes(total)}) — "
                    "현재 브랜치에 회의 폴더가 없어 완료·고아 판정은 meetings 브랜치에서 확인"
                )
        return

    for d in dirs:
        m = store.load(d)
        med = m.get("media")
        if not isinstance(med, dict):
            continue
        pdir_rel = str(med.get("processing_dir") or "")
        pdir = paths.COMMON_ROOT / pdir_rel if pdir_rel else None
        size = media_lifecycle.format_bytes(
            media_lifecycle.dir_size(pdir) if pdir and pdir.exists() else int(med.get("size_bytes", 0))
        )
        name = store.full_name(d)
        if media_lifecycle.is_restored(m):
            events.append(
                f"복원 감지: {name} — {pdir_rel}/ 원본이 휴지통에서 복원되었습니다"
                "(M frame·M media-purge 시 active로 자동 재동기화)."
            )
        elif med.get("state") == "purge_pending":
            events.append(
                f"정리 허락 대기: {name} — {pdir_rel}/ ({size}) — "
                f"유일한 사본이 아니라면 M media-purge {name}로 휴지통에 보낼까요?"
            )
        elif m.get("status") == "ready" and med.get("state") == "active":
            events.append(
                f"정리 가능: {name} — {pdir_rel}/ ({size}, ready 상태) — 원하면 M media-purge {name}"
            )
        elif med.get("state") == "active":
            events.append(f"보관 중: {name} — {pdir_rel}/ ({size})")

        if pdir and pdir.is_dir():
            for rec_path in sorted(pdir.glob(f"*{prep_record.SUFFIX}")):
                raw = load_json(rec_path, {})
                orig_name = str(raw.get("original", ""))
                orig = pdir / orig_name
                rec = prep_record.of_original(orig) if orig_name and orig.is_file() else None
                if rec and (keys := prep_record.pending_audits(rec)):
                    rem = rec["runs"][keys[0]]["removed"]["file"]
                    events.append(
                        f"검사 필요: {relative(pdir / rem)} — 전처리에서 잘라 낸 소리. "
                        f"음성을 들을 수 있는 모델이 들어 보고 `audit {relative(orig)}`로 결과를 적습니다({', '.join(keys)})."
                    )

    for orphan in media_lifecycle.orphan_processing_dirs():
        size = media_lifecycle.format_bytes(media_lifecycle.dir_size(orphan))
        events.append(f"고아 처리 폴더: {relative(orphan)}/ ({size}) — 연결된 회의가 없습니다.")


def run() -> list[str]:
    INBOX.mkdir(parents=True, exist_ok=True)
    events: list[str] = []
    for step in (convert_txt, ensure_frontmatter, report_audio, report_waiting, report_processing):
        try:
            step(events)
        except Exception as e:  # 한 단계의 문제가 다른 단계를 막지 않게 한다
            events.append(f"확인 필요: {step.__name__}에서 멈춤 — {type(e).__name__}: {e}")
    return events
