"""영상 인덱스 저장소 및 조회 리졸버.

- 1차(묶음 2): `ensure_active_video`, `probe-decision.json`, `frame-lookups.jsonl`, `FrameExtractor` 폴백
- 2차(묶음 3): `slides.raw.json`·`slides.refined.json` 읽기/쓰기, `duplicate_of` 연쇄/순환 검증,
  통합 뷰 결정적 `valid_from`/`valid_to` 재계산(중복 흡수 vs 비-장표 빈 구간 분리),
  `pending_frames`(`refine-tmp/` 1280px 온디맨드·300장 상한), 통합 뷰(`lut2-refined`/`lut2-raw`/`lut2-mixed`) 조회
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from meeting_notes import media_lifecycle, paths, store
from meeting_notes.files import load_json, save_json, sha256
from meeting_notes.video import contract, lut1, scanner

MAX_FRAME_RETURN = 4
REFINE_AUTO_CAP = 300
REFINE_MAX_SIDE = 1280


def video_dir(folder: Path) -> Path:
    return folder / "video"


def raw_index_path(folder: Path) -> Path:
    return video_dir(folder) / "slides.raw.json"


def refined_index_path(folder: Path) -> Path:
    return video_dir(folder) / "slides.refined.json"


def ensure_active_video(folder: Path) -> tuple[dict, Path, lut1.OffsetLut, bool]:
    """회의의 영상 LUT 무결성과 `processing/` 활성 상태를 확인한다."""
    m = store.load(folder)
    restored = media_lifecycle.sync_if_restored(folder, m)
    if restored:
        m = store.load(folder)
    med = m.get("media")
    if isinstance(med, dict) and med.get("state") == "trashed":
        freed = media_lifecycle.format_bytes(int(med.get("freed_bytes", 0)))
        trashed_at = med.get("trashed_at") or "완료 시점"
        raise media_lifecycle.MediaLifecycleError(
            f"이 회의의 원본 영상과 임시 프레임은 {trashed_at} 완료 처리로 OS 휴지통으로 이동되었습니다"
            f"({freed} 회수). 필요 시 휴지통에서 복원하세요."
        )
    vid = m.get("video")
    if not isinstance(vid, dict) or not isinstance(vid.get("lut1"), dict):
        raise media_lifecycle.MediaLifecycleError(
            f"이 회의({store.full_name(folder)})에는 1단계 영상 LUT가 없습니다."
        )
    lut = lut1.OffsetLut.from_dict(vid["lut1"])
    lut1.verify_integrity(
        lut,
        expected_sha256=str(vid.get("original_sha256", "")),
        expected_cuts_id=str(vid.get("cuts_id", "")),
    )
    media_path = paths.COMMON_ROOT / str(vid.get("media_path", ""))
    return m, media_path, lut, restored


def save_probe_decision(folder: Path, report: contract.ProbeReport) -> Path:
    validated = contract.validate_probe_report(report.to_dict())
    dst = video_dir(folder) / "probe-decision.json"
    save_json(dst, validated.to_dict())
    return dst


def save_raw_index(folder: Path, index: contract.SlideIndex) -> Path:
    validated = contract.validate_slide_index(index.to_dict())
    dst = raw_index_path(folder)
    save_json(dst, validated.to_dict())
    return dst


def load_raw_index(folder: Path, expected_sha256: str) -> contract.SlideIndex | None:
    path = raw_index_path(folder)
    if not path.is_file():
        return None
    idx = contract.validate_slide_index(load_json(path, {}))
    if idx.original_sha256 != expected_sha256:
        raise ValueError(
            f"slides.raw.json의 original_sha256이 회의 원본과 다릅니다"
            f"({idx.original_sha256[:12]} != {expected_sha256[:12]})."
        )
    return idx


def load_refined_index(folder: Path, expected_sha256: str) -> contract.RefinedIndex | None:
    rpath = refined_index_path(folder)
    raw_p = raw_index_path(folder)
    if not rpath.is_file() or not raw_p.is_file():
        return None
    ref = contract.validate_refined_index(load_json(rpath, {}))
    if ref.original_sha256 != expected_sha256:
        raise ValueError("slides.refined.json의 original_sha256이 회의 원본과 다릅니다.")
    actual_raw_sha = sha256(raw_p)
    if ref.raw_sha256 != actual_raw_sha:
        raise ValueError(
            "slides.refined.json의 raw_sha256이 현재 slides.raw.json과 일치하지 않습니다. "
            "재스캔 후 정제를 다시 실행해 주세요."
        )
    return ref


def _resolve_duplicate_chains(
    raw_ids: set[str],
    refined_map: dict[str, dict],
) -> tuple[dict[str, dict], list[str]]:
    """`duplicate_of` 연쇄 제외 자동 루트 해석 및 순환 참조 → 비-장표 제외(`duplicate_of=None`) 승격."""
    resolved = {fid: dict(v) for fid, v in refined_map.items()}
    warnings: list[str] = []
    for fid, rec in resolved.items():
        if rec["keep"] or rec.get("duplicate_of") is None:
            continue
        orig_target = rec["duplicate_of"]
        cur = orig_target
        visited = {fid}
        while cur is not None:
            if cur not in raw_ids:
                warnings.append(f"{fid}: duplicate_of 대상 {cur}이 없어 비-장표 제외로 승격합니다.")
                cur = None
                break
            if cur in visited:
                warnings.append(f"{fid}: duplicate_of 순환 참조({orig_target})가 감지되어 비-장표 제외로 승격합니다.")
                cur = None
                break
            visited.add(cur)
            target_rec = resolved.get(cur)
            if target_rec is None or target_rec["keep"]:
                break
            next_dup = target_rec.get("duplicate_of")
            if next_dup is None:
                warnings.append(f"{fid}: duplicate_of 대상 {cur}이 비-장표로 제외되어 비-장표 제외로 승격합니다.")
                cur = None
                break
            cur = next_dup
        if cur != orig_target and cur is not None:
            warnings.append(f"{fid}: 연쇄 제외로 duplicate_of를 {orig_target} → {cur}로 해석했습니다.")
        rec["duplicate_of"] = cur
    return resolved, warnings


def recompute_unified_view(
    raw_index: contract.SlideIndex,
    refined_map: dict[str, dict],
) -> dict:
    """`slides.raw.json` 전체 위에 `refined_map`을 덮어쓴 통합 뷰의 `valid_from`/`valid_to`와 빈 구간을 결정적으로 산출."""
    raw_ids = {f.frame_id for f in raw_index.frames}
    resolved_ref, warnings = _resolve_duplicate_chains(raw_ids, refined_map)

    groups: dict[int, list[contract.SlideCandidate]] = {}
    for f in raw_index.frames:
        groups.setdefault(f.slide_index, []).append(f)
    ordered_sids = sorted(groups)
    for sid in ordered_sids:
        groups[sid].sort(key=lambda c: c.original_sec)

    events: list[tuple[str, float, int]] = []  # ("valid" | "gap", start_sec, slide_index)
    valid_starts: dict[int, float] = {}
    for sid in ordered_sids:
        frames = groups[sid]
        kept_in_group: list[contract.SlideCandidate] = []
        excluded_in_group: list[tuple[contract.SlideCandidate, dict]] = []
        for f in frames:
            rec = resolved_ref.get(f.frame_id)
            if rec is None or rec["keep"]:
                kept_in_group.append(f)
            else:
                excluded_in_group.append((f, rec))
        if kept_in_group:
            kept_ids = {f.frame_id for f in kept_in_group}
            start_sec = min(f.original_sec for f in kept_in_group)
            for f, rec in excluded_in_group:
                if f.role in ("post", "first") and rec.get("duplicate_of") in kept_ids:
                    start_sec = min(start_sec, f.original_sec)
            valid_starts[sid] = start_sec
            events.append(("valid", start_sec, sid))
        else:
            all_dup = all(rec.get("duplicate_of") is not None for _, rec in excluded_in_group)
            if not all_dup:
                gap_start = min(f.original_sec for f in frames)
                events.append(("gap", gap_start, sid))

    end_bound = max(
        float(raw_index.duration_sec),
        max((f.original_sec for f in raw_index.frames), default=0.0),
    )
    valid_ranges: dict[int, tuple[float, float]] = {}
    empty_gaps: list[tuple[float, float]] = []
    for i, (kind, start_sec, sid) in enumerate(events):
        next_start = events[i + 1][1] if i + 1 < len(events) else end_bound
        end_sec = max(start_sec, next_start)
        if kind == "valid":
            valid_ranges[sid] = (round(start_sec, 3), round(end_sec, 3))
        else:
            empty_gaps.append((round(start_sec, 3), round(end_sec, 3)))

    items: list[dict] = []
    for f in raw_index.frames:
        rec = resolved_ref.get(f.frame_id)
        is_refined = rec is not None
        keep = True if not is_refined else bool(rec["keep"])
        dup = None if not is_refined else rec.get("duplicate_of")
        vf, vt = valid_ranges.get(f.slide_index, (None, None)) if keep else (None, None)
        items.append(
            {
                "frame_id": f.frame_id,
                "slide_index": f.slide_index,
                "original_sec": f.original_sec,
                "role": f.role,
                "file": f.file,
                "keep": keep,
                "duplicate_of": dup,
                "valid_from": vf,
                "valid_to": vt,
                "label": "" if not is_refined else str(rec.get("label", "")),
                "keywords": [] if not is_refined else list(rec.get("keywords", [])),
                "origin": "refined" if is_refined else "raw",
            }
        )
    return {"items": items, "empty_gaps": empty_gaps, "warnings": warnings}


def merge_refined(
    folder: Path,
    batch_data: dict | list,
    *,
    refined_by: str | None = None,
    replace: bool = False,
) -> tuple[contract.RefinedIndex, list[str]]:
    """배치 정제 결과를 `slides.refined.json`에 업서트 병합하고 통합 뷰 유효 구간을 재계산·저장한다."""
    m, _, _, _ = ensure_active_video(folder)
    orig_sha = str(m["video"]["original_sha256"])
    raw_idx = load_raw_index(folder, orig_sha)
    if raw_idx is None or raw_idx.status != "ok":
        raise media_lifecycle.MediaLifecycleError("정제할 유효한 slides.raw.json이 없습니다.")
    raw_ids = {f.frame_id for f in raw_idx.frames}
    validated_batch = contract.validate_refine_batch(batch_data, raw_ids)

    existing_map: dict[str, dict] = {}
    existing_by = "unknown"
    if not replace:
        existing = load_refined_index(folder, orig_sha)
        if existing is not None:
            existing_by = existing.refined_by
            for e in existing.entries:
                existing_map[e.frame_id] = {
                    "frame_id": e.frame_id,
                    "keep": e.keep,
                    "duplicate_of": e.duplicate_of,
                    "label": e.label,
                    "keywords": list(e.keywords),
                }
    for row in validated_batch:
        existing_map[row["frame_id"]] = row

    view = recompute_unified_view(raw_idx, existing_map)
    entries = tuple(
        contract.RefinedEntry(
            frame_id=it["frame_id"],
            slide_index=it["slide_index"],
            original_sec=it["original_sec"],
            role=it["role"],
            keep=it["keep"],
            duplicate_of=it["duplicate_of"],
            valid_from=it["valid_from"],
            valid_to=it["valid_to"],
            label=it["label"],
            keywords=tuple(it["keywords"]),
        )
        for it in view["items"]
        if it["frame_id"] in existing_map
    )
    out = contract.RefinedIndex(
        version=contract.SCHEMA_VERSION,
        original_sha256=orig_sha,
        raw_sha256=sha256(raw_index_path(folder)),
        refined_by=refined_by if refined_by else existing_by,
        refined_count=len(entries),
        total_count=len(raw_idx.frames),
        entries=entries,
    )
    validated_out = contract.validate_refined_index(out.to_dict())
    save_json(refined_index_path(folder), validated_out.to_dict())
    return validated_out, view["warnings"]


def pending_frames(folder: Path, *, max_side: int = REFINE_MAX_SIDE) -> dict:
    """미정제 `frame_id`와 긴 변 `1280px` 임시 사본(`refine-tmp/`) 경로 목록을 JSON 구조로 돌려준다."""
    m, _, _, _ = ensure_active_video(folder)
    orig_sha = str(m["video"]["original_sha256"])
    raw_idx = load_raw_index(folder, orig_sha)
    if raw_idx is None or raw_idx.status != "ok":
        raise media_lifecycle.MediaLifecycleError("미정제 목록을 조회할 유효한 slides.raw.json이 없습니다.")
    existing = load_refined_index(folder, orig_sha)
    done_ids = {e.frame_id for e in existing.entries} if existing else set()

    pdir = paths.COMMON_ROOT / str(m["media"]["processing_dir"])
    tmp_dir = pdir / "refine-tmp"
    todo = [f for f in raw_idx.frames if f.frame_id not in done_ids]
    downscale_specs = [
        {
            "frame_id": f.frame_id,
            "src": str(paths.COMMON_ROOT / f.file),
            "dst": str(tmp_dir / f"{f.frame_id}.jpg"),
        }
        for f in todo
        if (paths.COMMON_ROOT / f.file).is_file()
    ]
    mapped = scanner.downscale_batch(downscale_specs, max_side=max_side) if downscale_specs else {}
    pending_list = []
    for f in todo:
        img_path = mapped.get(f.frame_id)
        rel = paths.relative(Path(img_path)) if img_path else f.file
        pending_list.append(
            {
                "frame_id": f.frame_id,
                "slide_index": f.slide_index,
                "original_sec": f.original_sec,
                "role": f.role,
                "image": rel,
            }
        )
    return {
        "meeting": store.full_name(folder),
        "total_count": len(raw_idx.frames),
        "refined_count": len(done_ids),
        "pending_count": len(pending_list),
        "auto_cap": REFINE_AUTO_CAP,
        "over_cap": len(raw_idx.frames) > REFINE_AUTO_CAP,
        "pending": pending_list,
    }


def append_lookup_log(folder: Path, hit: contract.FrameHit) -> Path:
    log_path = video_dir(folder) / "frame-lookups.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "query_at": hit.query_at,
        "orig_sec": hit.orig_sec,
        "source": hit.source,
        "returned_files": [f.file for f in hit.frames],
    }
    with open(log_path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return log_path


def _lookup_stage2(
    folder: Path,
    orig_sha: str,
    orig_sec: float,
    is_integer_stamp: bool,
    win: tuple[float, float],
    *,
    raw_only: bool,
) -> tuple[str, tuple[contract.FrameItem, ...]] | None:
    raw_idx = load_raw_index(folder, orig_sha)
    if raw_idx is None or raw_idx.status != "ok" or not raw_idx.frames:
        return None
    refined_map: dict[str, dict] = {}
    if not raw_only:
        ref = load_refined_index(folder, orig_sha)
        if ref is not None:
            for e in ref.entries:
                refined_map[e.frame_id] = {
                    "frame_id": e.frame_id,
                    "keep": e.keep,
                    "duplicate_of": e.duplicate_of,
                    "label": e.label,
                    "keywords": list(e.keywords),
                }

    view = recompute_unified_view(raw_idx, refined_map)
    # 비-장표 빈 구간 우선 분기: 기준점이 빈 구간 안이면 7초 조회 창 겹침과 무관하게 즉시 ffmpeg-fallback
    if not raw_only:
        probe_sec = orig_sec + (0.5 if is_integer_stamp else 0.0)
        for gs, ge in view["empty_gaps"]:
            if gs <= probe_sec < ge:
                return None

    matched_by_slide: dict[int, list[dict]] = {}
    for it in view["items"]:
        if not it["keep"] or it["valid_from"] is None or it["valid_to"] is None:
            continue
        if it["valid_to"] < win[0] or it["valid_from"] > win[1]:
            continue
        if not (paths.COMMON_ROOT / it["file"]).is_file():
            continue
        matched_by_slide.setdefault(it["slide_index"], []).append(it)

    if not matched_by_slide:
        return None

    def _slide_distance(sid: int) -> float:
        sample = matched_by_slide[sid][0]
        vf, vt = sample["valid_from"], sample["valid_to"]
        if vf <= orig_sec <= vt:
            return 0.0
        return min(abs(orig_sec - vf), abs(orig_sec - vt))

    selected: list[dict] = []
    for sid in sorted(matched_by_slide, key=lambda s: (_slide_distance(s), s)):
        for it in sorted(matched_by_slide[sid], key=lambda r: r["original_sec"]):
            if len(selected) >= MAX_FRAME_RETURN:
                break
            selected.append(it)
        if len(selected) >= MAX_FRAME_RETURN:
            break

    origins = {it["origin"] for it in selected}
    if origins == {"refined"}:
        source = "lut2-refined"
    elif origins == {"raw"}:
        source = "lut2-raw"
    else:
        source = "lut2-mixed"

    items = tuple(
        contract.FrameItem(
            file=it["file"],
            original_sec=it["original_sec"],
            origin=it["origin"],
            frame_id=it["frame_id"],
            slide_index=it["slide_index"],
            role=it["role"],
            valid_from=it["valid_from"],
            valid_to=it["valid_to"],
            label=it["label"] or None,
            keywords=tuple(it["keywords"]),
        )
        for it in selected
    )
    return source, items


def lookup_frame(
    folder: Path,
    at: str,
    extractor: contract.FrameExtractor,
    *,
    part: int = 0,
    window: float = 2.0,
    raw: bool = False,
    force_ffmpeg: bool = False,
) -> tuple[contract.FrameHit, bool]:
    """1단계 LUT 역매핑 → 2단계 통합 뷰(빈 구간 우선 폴백·최대 4장) → `FrameExtractor` 단건 폴백."""
    m, video_path, lut, restored = ensure_active_video(folder)
    part_start = 0.0
    if part:
        audio = m.get("audio") or []
        if not 1 <= part <= len(audio):
            raise ValueError(f"--part는 1~{len(audio)} 범위여야 합니다.")
        part_start = float(audio[part - 1]["start"])

    res = lut1.to_original(lut, at, part_start=part_start)
    radius = lut.margin_sec + float(window)
    delta = 1.0 if res.is_integer_stamp else 0.0
    win = (round(max(0.0, res.orig_sec - radius), 3), round(res.orig_sec + radius + delta, 3))
    extract_sec = round(res.orig_sec + (0.5 if res.is_integer_stamp else 0.0), 3)

    if not force_ffmpeg:
        stage2 = _lookup_stage2(
            folder,
            str(m["video"]["original_sha256"]),
            res.orig_sec,
            res.is_integer_stamp,
            win,
            raw_only=raw,
        )
        if stage2 is not None:
            source, items = stage2
            hit = contract.FrameHit(
                query_at=at,
                kept_sec=res.kept_sec,
                orig_sec=res.orig_sec,
                is_integer_stamp=res.is_integer_stamp,
                window=win,
                source=source,
                frames=items,
            )
            append_lookup_log(folder, hit)
            return hit, restored

    if not video_path.is_file():
        raise media_lifecycle.MediaLifecycleError(
            f"원본 영상 파일이 디스크에 없습니다: {paths.relative(video_path)}"
        )
    pdir = paths.COMMON_ROOT / str(m["media"]["processing_dir"])
    extracted = extractor.extract(
        video_path,
        extract_sec,
        pdir / "cache",
        video_pts_offset_sec=lut.video_pts_offset_sec,
    )
    item = contract.FrameItem(
        file=paths.relative(extracted),
        original_sec=extract_sec,
        origin="ffmpeg-fallback",
    )
    hit = contract.FrameHit(
        query_at=at,
        kept_sec=res.kept_sec,
        orig_sec=res.orig_sec,
        is_integer_stamp=res.is_integer_stamp,
        window=win,
        source="ffmpeg-fallback",
        frames=(item,),
    )
    append_lookup_log(folder, hit)
    return hit, restored
