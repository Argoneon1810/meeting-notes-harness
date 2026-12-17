"""음성의 짝(같은 녹음의 Opus나 글)을 찾는다. 짝이 있으면 줄이지 않고, 애매하면 사람에게 묻는다."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from meeting_notes import external_stt, frontmatter, media, prep_record, store
from meeting_notes.files import sha256
from meeting_notes.paths import INBOX, OPUS, meeting_dirs, relative

TOLERANCE = 2.0


@dataclass(frozen=True)
class Pair:
    verdict: str            # none | paired | ambiguous
    reason: str


def stem_key(name: str) -> str:
    """날짜 꼬리와 흔한 꼬리말을 떼고 견줄 이름."""
    s = re.sub(r"_(\d{8,14})", "", Path(name).stem.lower())
    s = re.sub(r"(메모|작성시간|포함|summary|transcript)", "", s)
    return re.sub(r"[\s_\-().]+", "", s)


def seconds(text: str) -> float | None:
    m = re.match(r"^(\d+):([0-5]\d)$", text or "")
    return int(m[1]) * 60 + int(m[2]) if m else None


def _candidates(audio: Path) -> list[tuple[str, str, float | None]]:
    """(무엇, 견줄 이름, 길이 초)."""
    out: list[tuple[str, str, float | None]] = []
    chunks: dict[str, list[Path]] = {}
    for p in sorted(INBOX.iterdir()) if INBOX.exists() else []:
        if p == audio or not p.is_file():
            continue
        if p.suffix.lower() == OPUS and prep_record.is_removed_mix(p):
            continue                                       # 잘린 조각 모음은 그 녹음의 짝이 아니다
        if p.suffix.lower() == OPUS and media.CHUNK.search(p.stem):
            chunks.setdefault(media.CHUNK.sub("", p.stem), []).append(p)
        elif p.suffix.lower() == OPUS:
            try:
                out.append((f"opus {relative(p)}", p.name, media.duration(p)))
            except media.MediaError:
                out.append((f"opus {relative(p)}", p.name, None))
        elif p.suffix.lower() == ".txt":
            doc = external_stt.read_external_text(p)
            if doc and doc.kind == "transcript":
                out.append((f"글 {relative(p)}", p.name, float(doc.duration)))
        elif p.suffix.lower() == ".md" and frontmatter.read(p).get("kind") == "transcript":
            out.append((f"글 {relative(p)}", p.name, seconds(str(frontmatter.read(p).get("duration", "")))))
    for base, files in chunks.items():                     # 겹치는 조각들은 한 녹음: 마지막 조각의 끝이 길이
        last = files[-1]
        try:
            start = media.chunk_window(int(media.CHUNK.search(last.stem)[1]) - 1, float("inf"))[0]
            length = start + media.duration(last)
        except media.MediaError:
            length = None
        out.append((f"opus 조각 {relative(files[0])} 외 {len(files) - 1}개", base + OPUS, length))
    for d in meeting_dirs():
        m = store.load(d)
        length = seconds(m.get("duration", ""))
        names = {m.get("title", "")} | {Path(s.get("name", "")).name for s in m.get("sources", []) + m.get("audio", [])}
        out += [(f"회의 {store.full_name(d)}", n, length) for n in sorted(names) if n]
    return out


def find(audio: Path, digest: str | None = None) -> Pair:
    known = store.known_hashes()
    if known and (hit := known.get(digest or sha256(audio))):
        return Pair("paired", f"같은 파일이 이미 회의 {hit}에 있습니다")
    if prep := prep_record.of_original(audio):
        return Pair("paired", f"전처리했습니다: {', '.join(prep['outputs'])}")
    length = media.duration(audio)
    key = stem_key(audio.name)
    doubt = []
    for what, name, other in _candidates(audio):
        same_name = bool(key) and stem_key(name) == key
        same_length = other is not None and abs(other - length) <= TOLERANCE
        if same_name and same_length:
            return Pair("paired", f"{what}: 이름과 길이가 같습니다")
        if same_name or same_length:
            doubt.append(f"{what}: {'이름만' if same_name else '길이만'} 같습니다")
    if doubt:
        return Pair("ambiguous", " / ".join(doubt))
    return Pair("none", "짝이 되는 Opus나 글이 없습니다")


def _strip_prep_tag(stem: str) -> str:
    for suffix in (f"{prep_record.TAG}-{prep_record.FULL}", prep_record.TAG):
        if stem.endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def find_for_transcript(md: Path, *, prep_run: str | None = None) -> tuple[Path, dict, str] | None:
    """외부 STT 글(`.md`)에 대응하는 `INBOX`의 `(원본 경로, .prep.json, run_key)`를 찾는다.

    1차: `source_name`의 stem과 `.prep.json` `targets[run_key]` 출력 파일명 stem의 정확 일치.
    2차: `.prep`/`.prep-full` 꼬리를 뗀 `stem_key` 일치 후보 중 `external*` 실행의 `after_seconds`가
         `.md` 머리말 `duration`과 `TOLERANCE(±2.0s)` 이내인 유일한 실행 키.
    복수 후보가 겹치면 추측하지 않고 `ValueError`로 명시 지정을 요구한다.
    """
    if not INBOX.exists():
        return None
    head = frontmatter.read(md)
    source_name = str(head.get("source_name") or "").strip()
    if not source_name:
        return None
    src_stem = Path(source_name).stem
    dur = seconds(str(head.get("duration") or ""))

    records: list[tuple[Path, dict]] = []
    for rec_path in sorted(INBOX.glob(f"*{prep_record.SUFFIX}")):
        raw = prep_record.load_json(rec_path, None)
        if not isinstance(raw, dict) or not raw.get("original"):
            continue
        orig = INBOX / str(raw["original"])
        if orig.is_file():
            valid = prep_record.of_original(orig)
            if valid:
                records.append((orig, valid))

    exact: list[tuple[Path, dict, str]] = []
    for orig, rec in records:
        for rk, outs in rec.get("targets", {}).items():
            if prep_run and rk != prep_run:
                continue
            if any(Path(out).stem == src_stem for out in outs):
                exact.append((orig, rec, rk))
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        names = ", ".join(f"{o.name}({rk})" for o, _, rk in exact)
        raise ValueError(
            f"{md.name}에 대응하는 전처리 기록이 여럿 겹칩니다({names}). "
            "`--video inbox/<원본> --prep-run <키>`로 직접 지정해 주세요."
        )

    cleaned = _strip_prep_tag(src_stem)
    key = stem_key(cleaned)
    if not key or dur is None:
        return None
    fuzzy: list[tuple[Path, dict, str]] = []
    for orig, rec in records:
        if stem_key(orig.name) != key:
            continue
        for rk, run in rec.get("runs", {}).items():
            if prep_run:
                if rk != prep_run:
                    continue
            elif not rk.startswith("external"):
                continue
            after = run.get("after_seconds")
            if after is not None and abs(float(after) - dur) <= TOLERANCE:
                fuzzy.append((orig, rec, rk))
    if len(fuzzy) == 1:
        return fuzzy[0]
    if len(fuzzy) > 1:
        names = ", ".join(f"{o.name}({rk})" for o, _, rk in fuzzy)
        raise ValueError(
            f"{md.name}에 대응하는 external 전처리 실행이 여럿 겹칩니다({names}). "
            "`--video inbox/<원본> --prep-run <키>`로 직접 지정해 주세요."
        )
    return None
