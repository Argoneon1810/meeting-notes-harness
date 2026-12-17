"""입구: 훑기, 음성 줄이기, 회의로 넣기, 머리 틀, 나눈 글 잇기."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from meeting_notes import (
    external_stt,
    frontmatter,
    loudness,
    media,
    media_lifecycle,
    pairing,
    prep_record,
    scan,
    store,
    transcript,
    types,
)
from meeting_notes.files import move_new, sha256, write_text
from meeting_notes.paths import AUDIO_SUFFIXES, INBOX, inside, relative
from meeting_notes.video import lut1, probe


@dataclass(frozen=True)
class _ResolvedOriginal:
    path: Path
    sha256: str
    has_video: bool
    prep_rec: dict | None
    run_key: str | None
    lut1_dict: dict | None
    cuts_id: str | None
    to_move: tuple[Path, ...]


def do_importers(a) -> int:
    st = external_stt.inspect_registry()
    print(f"설정 파일({st.source}): {st.config_path} ({'있음' if st.exists else '없음'})")
    if st.rejected_reason:
        print(f"거부됨: {st.rejected_reason}")
        return 2
    if not st.importers:
        print("등록된 사용자 정의 파서 없음(내장 중립 타임스탬프 파서만 활성).")
        return 0
    for s in st.importers:
        print(f"- {s.id} [{s.priority}] {', '.join(s.extensions)} -> {s.command} (timeout {s.timeout_seconds}s)")
    return 0


def do_scan(a) -> int:
    events = scan.run()
    print("\n".join(events) or "새로 들어온 것이 없습니다.")
    return 0


def do_audio(a) -> int:
    src = inside(Path(a.file))
    if src.suffix.lower() not in AUDIO_SUFFIXES:
        print(f"줄일 음성이 아닙니다: {src.name}")
        return 2
    pair = pairing.find(src)
    if pair.verdict == "paired":
        print(f"줄이지 않음 — 짝이 있습니다. {pair.reason}")
        return 0
    if pair.verdict == "ambiguous" and not a.user_says_new:
        print(f"줄이지 않음 — 짝인지 애매합니다. {pair.reason}\n"
              "사용자에게 묻고, 새 녹음이라고 답하면 --user-says-new를 붙입니다.")
        return 3
    level = loudness.measure(src)
    for c in media.to_opus_chunks(src, INBOX, src.stem, loudness.NORMALIZE if level.normalize else None):
        print(f"줄임: {relative(c.path)} ({c.path.stat().st_size / 1e6:.1f}MB, 시작 {transcript.stamp(int(c.start))})")
    print(f"정규화 {'함' if level.normalize else '안 함'}(평균 {level.mean_db} dB, 최대 {level.max_db} dB). "
          f"원본 {relative(src)}({src.stat().st_size / 1e6:.0f}MB)은 그대로 있습니다. "
          "길이가 같은 것을 확인했으니 사용자가 지워도 됩니다.")
    return 0


def _chunk_problem(audio: list[Path]) -> str | None:
    """겹치는 조각은 한 녹음의 c01부터 빠짐없이, 다른 음성과 섞지 않고 넣어야 시각이 맞는다."""
    chunks = [p for p in audio if media.CHUNK.search(p.stem)]
    if not chunks:
        return None
    if len(chunks) != len(audio):
        return "겹치는 조각(.cNN.opus)은 다른 음성과 한 회의로 섞어 넣지 않습니다."
    bases = {media.CHUNK.sub("", p.stem) for p in chunks}
    if len(bases) != 1:
        return f"조각이 한 녹음의 것이 아닙니다: {', '.join(sorted(bases))}"
    numbers = sorted(int(media.CHUNK.search(p.stem)[1]) for p in chunks)
    if numbers != list(range(1, len(numbers) + 1)):
        return f"조각이 c01부터 빠짐없이 있어야 합니다(받은 것: {', '.join(f'c{n:02d}' for n in numbers)})."
    return None


def _audio_rows(audio: list[Path]) -> tuple[list[tuple[Path, dict]], float]:
    """넣을 음성마다 (파일, 시각 칸)과 전체 길이. 겹치는 조각(`.cNN.opus`)은 이름에서 시작과 쓰는 구간을 안다."""
    chunks = sorted((p for p in audio if media.CHUNK.search(p.stem)), key=lambda p: p.name)
    plain = [p for p in audio if p not in chunks]
    rows, start = [], 0.0
    for p in plain:
        rows.append((p, {"start": round(start)}))
        start += media.duration(p)
    total = start
    if chunks:
        last = chunks[-1]
        last_start = media.chunk_window(int(media.CHUNK.search(last.stem)[1]) - 1, float("inf"))[0]
        span = last_start + media.duration(last)
        for p in chunks:
            begin, keep_from, keep_to = media.chunk_of(p.name, span)
            rows.append((p, {"start": round(begin, 3), "keep_from": keep_from, "keep_to": keep_to}))
        total = max(total, span)
    return rows, total


def _run_key_for_output(rec: dict, output_name: str) -> str | None:
    for name, files in rec.get("targets", {}).items():
        if output_name in files and name in rec.get("runs", {}):
            return name
    return None


def _prevalidate_docs(docs: list[Path], given: str) -> None:
    for md in docs:
        head = frontmatter.read(md)
        kind = head.get("kind") or given
        if kind not in ("transcript", "reference"):
            raise ValueError(f"{relative(md)}이 글인지 참고인지 모릅니다. 사용자에게 묻고 --kind를 붙입니다.")
        name = str(head.get("source_name") or "")
        txt = INBOX / name
        if name and txt.exists() and sha256(txt) != head.get("source_hash"):
            raise ValueError(f"{relative(txt)}이 바꾼 뒤에 고쳐졌습니다. 멈춥니다.")
        if kind == "transcript":
            _, bad = transcript.parse(frontmatter.body_text(md))
            if bad:
                raise ValueError(f"글의 형식이 다릅니다: {bad[0]}")


def _prevalidate_create(series: str, name: str, date: str, origin: str, recording: str) -> None:
    types.of({"type": recording})
    for label, value in (("시리즈", series), ("이름", name)):
        if not store.SLUG.match(value):
            raise ValueError(f"{label}은 영문 소문자·숫자·하이픈으로 씁니다: {value}")
    if not store.DATE.match(date):
        raise ValueError(f"날짜는 YYYY-MM-DD로 씁니다: {date}")
    if origin not in store.ORIGINS:
        raise ValueError(f"출처는 {store.ORIGINS} 가운데 하나입니다: {origin}")
    folder = store.meeting_dir(series, f"{date}-{name}")
    if folder.exists():
        raise FileExistsError(f"이미 있는 회의입니다: {folder.name}")


def _resolve_original(
    docs: list[Path],
    audio: list[Path],
    video_arg: str,
    prep_run_arg: str,
) -> tuple[_ResolvedOriginal | None, dict[Path, dict]]:
    """디스크 변경 전에 대표 원본 녹음 1개·중간물 목록·`lut1`·`audio` 메타를 계산·검증한다."""
    audio_meta: dict[Path, dict] = {}
    found: list[tuple[Path, dict | None, str | None]] = []

    if video_arg:
        vpath = inside(Path(video_arg))
        if not vpath.is_file():
            raise ValueError(f"지정한 원본 파일이 없습니다: {video_arg}")
        if vpath.parent.resolve() != INBOX.resolve():
            raise ValueError(
                f"새 회의 편입 시 원본은 inbox/에 있어야 합니다: {relative(vpath)} "
                "(processing/ 안의 원본을 다시 편입하려면 inbox/로 되돌린 뒤 진행하세요)."
            )
        rec = prep_record.of_original(vpath)
        rk: str | None = prep_run_arg or None
        if rk:
            if not rec or rk not in rec.get("runs", {}):
                raise ValueError(f"{vpath.name}의 전처리 기록에 실행 키 '{rk}'가 없습니다.")
        elif rec:
            ext_keys = [k for k in rec.get("runs", {}) if k.startswith("external")]
            if len(ext_keys) == 1 and not audio:
                rk = ext_keys[0]
            elif len(rec.get("runs", {})) == 1:
                rk = next(iter(rec["runs"]))
            elif len(ext_keys) > 1 and not audio:
                raise ValueError(
                    f"{vpath.name}에 복수 external 전처리 실행이 있습니다({', '.join(ext_keys)}). "
                    "--prep-run <키>를 함께 지정해 주세요."
                )
        found.append((vpath, rec, rk))

    for p in audio:
        info: dict = {}
        prep = prep_record.of_output(p)
        if prep:
            rk = prep_run_arg or _run_key_for_output(prep, p.name)
            run = prep_record.run_of(prep, p.name)
            info["original_name"] = prep["original"]
            info["original_sha256"] = prep["original_sha256"]
            info["prep"] = run.get("cut") or run.get("settings", "")
            if run.get("removed"):
                info["audit"] = (run.get("audit") or {}).get("result", "미검사")
            orig_path = INBOX / str(prep["original"])
            if orig_path.is_file():
                found.append((orig_path, prep, rk))
        else:
            base = media.CHUNK.sub("", p.stem.split(".part")[0])
            originals = [
                o for o in sorted(INBOX.iterdir())
                if o.is_file() and o.suffix.lower() in AUDIO_SUFFIXES and o.stem == base
            ] if INBOX.exists() else []
            if originals:
                orig_path = originals[0]
                info["original_name"] = orig_path.name
                info["original_sha256"] = sha256(orig_path)
                found.append((orig_path, None, None))
        audio_meta[p] = info

    if not found:
        for md in docs:
            if frontmatter.read(md).get("kind") == "transcript":
                matched = pairing.find_for_transcript(md, prep_run=prep_run_arg or None)
                if matched:
                    found.append(matched)
        if prep_run_arg and not found:
            raise ValueError(f"--prep-run '{prep_run_arg}'에 대응하는 전처리 기록을 inbox/에서 찾지 못했습니다.")

    by_path: dict[Path, tuple[dict | None, str | None]] = {}
    for orig_p, rec, rk in found:
        resolved = orig_p.resolve()
        if resolved not in by_path or (by_path[resolved][0] is None and rec is not None):
            by_path[resolved] = (rec, rk)
    if len(by_path) > 1:
        names = ", ".join(sorted(p.name for p in by_path))
        raise ValueError(f"서로 다른 원본 녹음 2개 이상은 한 회의로 묶지 않습니다: {names}")
    if not by_path:
        return None, audio_meta

    orig_path, (prep_rec, run_key) = next(iter(by_path.items()))
    orig_sha = str(prep_rec["original_sha256"]) if prep_rec and prep_rec.get("original_sha256") else sha256(orig_path)
    if owner := media_lifecycle.find_existing_processing_owner(orig_sha):
        raise ValueError(f"이 원본({orig_path.name})은 이미 회의 {owner}의 processing/에 보관 중입니다.")

    orig_has_video = probe.has_video(orig_path)
    lut_dict: dict | None = None
    cid: str | None = None
    effective_run: str | None = run_key
    if orig_has_video:
        inherited = prep_record.lut1_of(prep_rec, run_key) if (prep_rec and run_key) else None
        if inherited is not None:
            parsed = lut1.OffsetLut.from_dict(inherited)
            lut1.verify_integrity(parsed, expected_sha256=orig_sha)
            lut_dict = parsed.to_dict()
            cid = parsed.cuts_id
        else:
            offsets = probe.stream_offsets(orig_path)
            dur = media.duration(orig_path)
            ident = lut1.build_identity(
                dur,
                original_sha256=orig_sha,
                av_offset_sec=offsets.av_offset_sec,
                video_pts_offset_sec=offsets.video_pts_offset_sec,
            )
            lut_dict = ident.to_dict()
            cid = ident.cuts_id
            effective_run = None

    exclude = {p.name for p in audio} | {p.name for p in docs}
    for md in docs:
        if sname := str(frontmatter.read(md).get("source_name") or ""):
            exclude.add(sname)
    intermediates = media_lifecycle.collect_prep_intermediates(orig_path, exclude_names=exclude)
    to_move = tuple([orig_path, *intermediates])
    return (
        _ResolvedOriginal(
            path=orig_path,
            sha256=orig_sha,
            has_video=orig_has_video,
            prep_rec=prep_rec,
            run_key=effective_run,
            lut1_dict=lut_dict,
            cuts_id=cid,
            to_move=to_move,
        ),
        audio_meta,
    )


def _move_document(folder: Path, md: Path, given: str, m: dict, moved: list[tuple[Path, Path]]) -> None:
    head = frontmatter.read(md)
    kind = head.get("kind") or given
    if kind not in ("transcript", "reference"):
        raise ValueError(f"{relative(md)}이 글인지 참고인지 모릅니다. 사용자에게 묻고 --kind를 붙입니다.")
    name = str(head.get("source_name") or "")
    txt = INBOX / name
    if name and txt.exists():
        if sha256(txt) != head.get("source_hash"):
            raise ValueError(f"{relative(txt)}이 바꾼 뒤에 고쳐졌습니다. 멈춥니다.")
        dst = folder / "source" / name
        move_new(txt, dst)
        moved.append((txt, dst))
        m["sources"].append({"name": name, "path": f"source/{name}", "sha256": head["source_hash"], "kind": kind,
                             "origin": head.get("origin") or m["origin"]})
    if kind == "transcript":
        turns, bad = transcript.parse(frontmatter.body_text(md))
        if bad:
            raise ValueError(f"글의 형식이 다릅니다: {bad[0]}")
        m["speakers"] = [{"label": s, "person": "", "confirmed": False}
                         for s in dict.fromkeys(t.speaker for t in turns)]
        m["status"] = "needs-speakers"
    md_dst = folder / store.DOCUMENTS[kind]
    move_new(md, md_dst)
    moved.append((md, md_dst))


def do_file(a) -> int:
    docs = [inside(Path(p)) for p in a.md]
    audio = [inside(Path(p)) for p in a.audio]
    if not docs and not audio:
        print("--md나 --audio 가운데 하나는 있어야 합니다.")
        return 2
    kinds = [frontmatter.read(p).get("kind") for p in docs]
    if docs and not a.origin and not any(frontmatter.read(p).get("origin") for p in docs):
        print("글의 출처를 모릅니다. 사용자에게 묻고 --origin을 붙입니다.")
        return 2
    origin = a.origin or ("external" if "transcript" in kinds else "agent")
    duration = a.duration
    for p in docs:
        if not (frontmatter.read(p).get("kind") or a.kind):
            print(f"{relative(p)}이 글인지 참고인지 모릅니다. 사용자에게 묻고 --kind를 붙입니다.")
            return 2
        duration = duration or str(frontmatter.read(p).get("duration") or "")
    if "transcript" not in kinds and not a.unaudited:
        for p in audio:
            prep = prep_record.of_output(p)
            run = prep_record.run_of(prep, p.name) if prep else {}
            if run.get("removed") and not run.get("audit"):
                print(f"{p.name}은 전처리에서 잘라 낸 소리를 아직 아무도 듣지 않았습니다. 받아쓸 음성으로 넣기 전에, 듣는 모델이 "
                      f"inbox/{run['removed']['file']}을 듣고 `audit inbox/{prep['original']}`으로 적습니다(말이 있었으면 "
                      "`prep --no-cut`으로 다시 만든 것을 넣습니다). 들을 수 없는 하네스에서 그래도 넣으려면 --unaudited.")
                return 2
    for p in audio:                                    # 잘린 곳에 말이 있었다고 적힌 것은 어떤 경우에도 받지 않는다
        prep = prep_record.of_output(p)
        run = prep_record.run_of(prep, p.name) if prep else {}
        if (run.get("audit") or {}).get("result") == "speech":
            print(f"{p.name}은 잘라 낸 소리에 말이 있었다고 검사됐습니다. "
                  f"`prep inbox/{prep['original']} --for <용도> --no-cut`으로 만든 <원본>.prep-full.*을 넣습니다.")
            return 2
    if problem := _chunk_problem(audio):
        print(problem)
        return 2

    # 1단계: 사전 검증·계산(디스크 변경 없음)
    rows, total = _audio_rows(audio)
    if not duration and audio:
        duration = transcript.stamp(int(total))
    _prevalidate_docs(docs, a.kind)
    _prevalidate_create(a.series, a.name, a.date, origin, a.type)
    resolved_orig, audio_meta = _resolve_original(docs, audio, a.video, a.prep_run)

    # 2단계: 원본·중간물 선행 이동 (INBOX → PROCESSING/{시리즈}__{회의}/)
    meeting_id = f"{a.date}-{a.name}"
    pdir = media_lifecycle.processing_dir(a.series, meeting_id)
    moved_proc: list[tuple[Path, Path]] = []
    if resolved_orig is not None:
        moved_proc = media_lifecycle.move_to_processing(list(resolved_orig.to_move), pdir)

    # 3단계: 회의 폴더 생성 + 문서/source 이동 + 단일 meeting.json 저장 (예외 시 전면 원복)
    moved_meeting: list[tuple[Path, Path]] = []
    folder: Path | None = None
    try:
        folder = store.create(a.series, a.name, a.date, a.title or a.name, origin, duration, a.type)
        m = store.load(folder)
        for p in docs:
            _move_document(folder, p, a.kind, m, moved_meeting)
        for p, times in rows:
            row = {"name": p.name, "path": f"source/{p.name}", "sha256": sha256(p), **times, **audio_meta.get(p, {})}
            dst = folder / "source" / p.name
            move_new(p, dst)
            moved_meeting.append((p, dst))
            m["audio"].append(row)
        if resolved_orig is not None:
            pdir_rel = f"processing/{pdir.name}"
            size_bytes = media_lifecycle.dir_size(pdir)
            m["media"] = {
                "processing_dir": pdir_rel,
                "original_name": resolved_orig.path.name,
                "original_sha256": resolved_orig.sha256,
                "has_video": resolved_orig.has_video,
                "state": "active",
                "size_bytes": size_bytes,
                "trashed_at": None,
                "freed_bytes": 0,
            }
            if resolved_orig.has_video and resolved_orig.lut1_dict is not None:
                m["video"] = {
                    "original_name": resolved_orig.path.name,
                    "media_path": f"{pdir_rel}/{resolved_orig.path.name}",
                    "original_sha256": resolved_orig.sha256,
                    "cuts_id": resolved_orig.cuts_id,
                    "prep_run": resolved_orig.run_key,
                    "lut1": resolved_orig.lut1_dict,
                }
        store.save(folder, m)
        store.sync(folder)
    except BaseException:
        failed_meeting = media_lifecycle.rollback_moves(moved_meeting)
        if folder is not None and folder.exists():
            if not failed_meeting:
                # store.create가 만든 meeting.json과 빈 폴더만 정리(사용자 파일 영구 삭제 금지)
                (folder / "meeting.json").unlink(missing_ok=True)
                src_dir = folder / "source"
                if src_dir.is_dir() and not any(src_dir.iterdir()):
                    src_dir.rmdir()
                if not any(folder.iterdir()):
                    folder.rmdir()
            else:
                stuck = ", ".join(str(dst) for _, dst, _ in failed_meeting)
                print(
                    f"경고: 원복에 실패한 파일이 있어 회의 폴더를 지우지 않고 보존했습니다: {stuck}",
                    file=sys.stderr,
                )
        if moved_proc:
            failed_proc = media_lifecycle.rollback_moves(moved_proc, [pdir])
            if failed_proc:
                stuck = ", ".join(str(dst) for _, dst, _ in failed_proc)
                print(
                    f"경고: processing/ 원복에 실패한 파일을 보존했습니다: {stuck}",
                    file=sys.stderr,
                )
        raise

    saved = store.load(folder)
    recording = types.of(saved)
    if resolved_orig is not None:
        size_str = media_lifecycle.format_bytes(int(saved["media"]["size_bytes"]))
        print(
            f"미디어 이동: inbox/{resolved_orig.path.name} → {saved['media']['processing_dir']}/ "
            f"({size_str} · 완료(done) 후 허락 시 휴지통 정리)"
        )
    print(f"넣음: {relative(folder)} (종류 {recording.label}, 출처 {origin}, 단계 {saved['status']})\n"
          f"minutes.md의 틀: resources/{recording.template}")
    return 0


def do_template(a) -> int:
    folder = store.find(a.meeting)
    if a.kind not in store.DOCUMENTS:
        print(f"모르는 종류입니다: {a.kind}")
        return 2
    print(frontmatter.render(store.fields(folder, a.kind)), end="")
    return 0


def do_received(a) -> int:
    """받아쓴 글을 확인하고 화자 목록을 만든다. 나눈 글이 있으면 시작 시각을 더해 잇는다."""
    folder = store.find(a.meeting)
    path = folder / store.DOCUMENTS["transcript"]
    m = store.load(folder)
    if m["status"] != "needs-transcript":
        print(f"이미 받아쓴 회의입니다(단계 {m['status']}). 글을 덮지 않습니다.")
        return 2
    parts = transcript.part_files(folder)
    if parts:
        if path.exists() or len(parts) != len(m["audio"]):
            print("transcript.md가 이미 있거나, 나눈 글의 수가 음성의 수와 다릅니다.")
            return 2
        pieces = []
        for p, row in zip(parts, m["audio"]):
            got, bad = transcript.parse(frontmatter.body_text(p))
            if bad:
                print(f"{p.name}의 형식이 다릅니다 — {bad[0]}")
                return 1
            pieces.append((got, row))
        turns, edges = transcript.join(pieces)
        write_text(path, frontmatter.render(store.fields(folder, "transcript")) + "\n" + transcript.render(turns))
        if edges:
            print("겹친 조각을 경계 시각에서 이었습니다. 경계마다 앞뒤 조각의 줄을 보고, 같은 말이 두 번 들어갔거나 "
                  "빠졌으면 transcript.md를 고칩니다. 화자 이름 뒤의 #N은 조각 번호입니다. 같은 사람은 `unify`로 묶습니다.")
            print("\n".join(edges))
        else:
            print("나눈 글을 이었습니다. 조각마다 화자 번호가 따로이므로 화자를 확인할 때 조각의 경계를 살핍니다.")
    if not path.exists() or frontmatter.state(path) != "ok":
        print("transcript.md가 없거나 머리가 없습니다. 받아쓴 글은 처음부터 머리가 있는 md로 씁니다.")
        return 1
    turns, bad = transcript.parse(frontmatter.body_text(path))
    if bad or not turns:
        print("\n".join(bad[:10]) or "말이 한 줄도 없습니다.")
        return 1
    m["speakers"] = [{"label": s, "person": "", "confirmed": False} for s in dict.fromkeys(t.speaker for t in turns)]
    m["status"] = "needs-speakers"
    store.save(folder, m)
    store.sync(folder)
    print(f"받음: {len(turns)}줄, 화자 {', '.join(s['label'] for s in m['speakers'])}. 다음은 화자 확인입니다.")
    return 0


def register(sub) -> None:
    p = sub.add_parser("importers", help="외부 STT 사용자 정의 파서 설정 파일과 등록 상태를 본다")
    p.set_defaults(func=do_importers)
    p = sub.add_parser("scan", help="새로 들어온 것을 찾는다(세션 시작 훅과 같은 일)")
    p.set_defaults(func=do_scan)
    p = sub.add_parser("audio", help="짝이 없는 음성만 Opus로 줄인다. 원본은 지우지 않는다")
    p.add_argument("file")
    p.add_argument("--user-says-new", action="store_true", help="애매할 때 사용자가 새 녹음이라고 답한 경우만")
    p.set_defaults(func=do_audio)
    p = sub.add_parser("file", help="inbox의 글이나 음성을 회의 하나로 넣는다")
    p.add_argument("--md", action="append", default=[])
    p.add_argument("--audio", action="append", default=[])
    p.add_argument("--video", default="", help="원본 영상(또는 음성) 파일 경로(inbox/…)")
    p.add_argument("--prep-run", default="", help="복수 전처리 실행 키 중 선택(예: external, external:full)")
    p.add_argument("--series", required=True)
    p.add_argument("--name", required=True, help="영문 소문자 이름")
    p.add_argument("--date", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--type", default=types.DEFAULT, choices=list(types.TYPES), help="녹음의 종류. 없으면 회의")
    p.add_argument("--origin", choices=store.ORIGINS)
    p.add_argument("--duration", default="", help="MM:SS")
    p.add_argument("--kind", default="", choices=["", "transcript", "reference"], help="머리에 종류가 없는 md일 때만")
    p.add_argument("--unaudited", action="store_true",
                   help="잘린 조각을 아직 듣지 않은 전처리본을 그래도 넣는다(들을 수 없는 하네스에서만). 회의에 '미검사'로 남는다")
    p.set_defaults(func=do_file)
    p = sub.add_parser("template", help="그 회의 문서의 머리를 낸다")
    p.add_argument("meeting")
    p.add_argument("kind")
    p.set_defaults(func=do_template)
    p = sub.add_parser("received", help="받아쓴 transcript.md를 확인하고 다음 단계로 넘긴다")
    p.add_argument("meeting")
    p.set_defaults(func=do_received)
