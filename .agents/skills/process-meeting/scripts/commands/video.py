"""영상 LUT 및 통일 미디어 정리 CLI 하위 명령 (`frame`, `slides-probe`, `media-purge`).

사용자 조치가 필요한 정지(`MediaLifecycleError`, `VideoDependencyError`)는 직접 잡아
`stderr`에 안내를 출력하고 종료 코드 `2`로 끝낸다.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from meeting_notes import media_lifecycle, paths, store
from meeting_notes.files import load_json
from meeting_notes.video import contract, index_store, probe, scanner


def _handle_user_stop(exc: Exception) -> int:
    print(f"조치 필요: {exc}", file=sys.stderr)
    return 2


def do_frame(a) -> int:
    try:
        folder = store.find(a.meeting)
        extractor = probe.FfmpegFrameExtractor()
        hit, restored = index_store.lookup_frame(
            folder,
            a.at,
            extractor,
            part=a.part,
            window=a.window,
            raw=a.raw,
            force_ffmpeg=a.force_ffmpeg,
        )
    except (media_lifecycle.MediaLifecycleError, contract.VideoDependencyError) as e:
        return _handle_user_stop(e)
    if restored:
        print(
            f"복원 재동기화: {store.full_name(folder)}의 원본 미디어 상태를 trashed → active로 갱신했습니다.",
            file=sys.stderr,
        )
    print(json.dumps(hit.to_dict(), ensure_ascii=False, indent=2))
    return 0


def do_slides_probe(a) -> int:
    try:
        folder = store.find(a.meeting)
        m, video_path, lut, restored = index_store.ensure_active_video(folder)
        if restored:
            print(
                f"복원 재동기화: {store.full_name(folder)}의 원본 미디어 상태를 trashed → active로 갱신했습니다.",
                file=sys.stderr,
            )
        if a.record:
            if not a.decided_by or a.is_slides is None:
                print("--record 사용 시 --decided-by와 --is-slides(true|false)가 모두 필요합니다.", file=sys.stderr)
                return 2
            is_slides = a.is_slides == "true"
            metrics = json.loads(a.metrics) if a.metrics else None
            report = contract.ProbeReport(
                version=contract.SCHEMA_VERSION,
                original_sha256=str(m["video"]["original_sha256"]),
                decided_by=a.decided_by,
                decided_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                is_slides=is_slides,
                hint=a.hint or None,
                metrics=metrics,
                reason=a.reason or "",
            )
            saved = index_store.save_probe_decision(folder, report)
            print(f"기록함: {paths.relative(saved)} (is_slides={is_slides}, decided_by={a.decided_by})")
            return 0
        if not video_path.is_file():
            raise media_lifecycle.MediaLifecycleError(
                f"원본 영상 파일이 디스크에 없습니다: {paths.relative(video_path)}"
            )
        pdir = paths.COMMON_ROOT / str(m["media"]["processing_dir"])
        result = probe.probe_slide_likeness(
            video_path,
            pdir / "probe",
            sample_count=a.samples,
            video_pts_offset_sec=lut.video_pts_offset_sec,
        )
    except (media_lifecycle.MediaLifecycleError, contract.VideoDependencyError) as e:
        return _handle_user_stop(e)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def do_slides_index(a) -> int:
    try:
        folder = store.find(a.meeting)
        m, video_path, _, restored = index_store.ensure_active_video(folder)
        if restored:
            print(
                f"복원 재동기화: {store.full_name(folder)}의 원본 미디어 상태를 trashed → active로 갱신했습니다.",
                file=sys.stderr,
            )
        raw_p = index_store.raw_index_path(folder)
        if raw_p.is_file() and not a.force:
            print(f"이미 2단계 인덱스가 있습니다: {paths.relative(raw_p)} (덮어쓰려면 --force)")
            return 0
        probe_p = index_store.video_dir(folder) / "probe-decision.json"
        if probe_p.is_file() and not a.force:
            pdec = load_json(probe_p, {})
            if pdec.get("is_slides") is False:
                print("장표 위주 영상이 아니라고 기록되어 스캔을 건너뜁니다(강제 실행은 --force).")
                return 0
        if not video_path.is_file():
            raise media_lifecycle.MediaLifecycleError(
                f"원본 영상 파일이 디스크에 없습니다: {paths.relative(video_path)}"
            )
        pdir = paths.COMMON_ROOT / str(m["media"]["processing_dir"])
        detector = scanner.OpenCvSlideDetector()
        index = detector.detect(
            video_path,
            pdir / "frames",
            original_sha256=str(m["video"]["original_sha256"]),
        )
        saved = index_store.save_raw_index(folder, index)
    except (media_lifecycle.MediaLifecycleError, contract.VideoDependencyError) as e:
        return _handle_user_stop(e)
    if index.status == "aborted_too_many_frames":
        print(
            f"서킷 브레이커 중단({paths.relative(saved)}): 후보 프레임이 상한을 넘어 2단계 스캔을 멈췄습니다. "
            "1단계 ffmpeg 단건 폴백으로 조회합니다.",
            file=sys.stderr,
        )
        return 0
    cap_note = ""
    if len(index.frames) > index_store.REFINE_AUTO_CAP:
        cap_note = f" (주의: {index_store.REFINE_AUTO_CAP}장 초과 — 경량 모델 자동 정제 생략 대상)"
    print(f"인덱싱 완료: {paths.relative(saved)} (후보 {len(index.frames)}장{cap_note})")
    return 0


def do_slides_refine(a) -> int:
    try:
        folder = store.find(a.meeting)
        if a.pending:
            info = index_store.pending_frames(folder)
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        if not a.file:
            print("--pending 또는 --file <배치 JSON> 가운데 하나를 지정하세요.", file=sys.stderr)
            return 2
        batch_path = paths.inside(Path(a.file))
        if not batch_path.is_file():
            raise media_lifecycle.MediaLifecycleError(f"배치 JSON 파일이 없습니다: {a.file}")
        try:
            batch_data = json.loads(batch_path.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            raise ValueError(f"배치 JSON을 읽지 못했습니다({a.file}): {e}") from e
        refined, warnings = index_store.merge_refined(
            folder,
            batch_data,
            refined_by=a.refined_by or None,
            replace=a.replace,
        )
    except (media_lifecycle.MediaLifecycleError, contract.VideoDependencyError) as e:
        return _handle_user_stop(e)
    for w in warnings:
        print(f"경고: {w}", file=sys.stderr)
    print(
        f"정제 반영: {paths.relative(index_store.refined_index_path(folder))} "
        f"({refined.refined_count}/{refined.total_count}, 모델 {refined.refined_by})"
    )
    return 0


def do_media_purge(a) -> int:
    modes = int(bool(a.meeting)) + int(bool(a.done)) + int(bool(a.ready))
    if modes != 1:
        print("대상은 <회의>, --done, --ready 중 정확히 하나만 지정합니다.", file=sys.stderr)
        return 2
    try:
        if a.meeting:
            targets = [store.find(a.meeting)]
        elif a.done:
            targets = [
                d for d in paths.meeting_dirs()
                if (store.load(d).get("media") or {}).get("state") == "purge_pending"
            ]
        else:
            targets = [
                d for d in paths.meeting_dirs()
                if store.load(d).get("status") == "ready"
                and (store.load(d).get("media") or {}).get("state") == "active"
            ]
        if not targets:
            print("휴지통으로 옮길 대상 회의가 없습니다.")
            return 0
        for folder in targets:
            _, msg = media_lifecycle.purge_meeting(folder)
            print(msg)
    except (media_lifecycle.MediaLifecycleError, contract.VideoDependencyError) as e:
        return _handle_user_stop(e)
    return 0


def register(sub) -> None:
    p = sub.add_parser("frame", help="1단계 LUT 역매핑으로 필요한 시점의 영상 프레임을 인출한다")
    p.add_argument("meeting", help="시리즈/회의")
    p.add_argument("--at", required=True, help="전처리 오디오 기준 시각(MM:SS, HH:MM:SS.mmm, 초)")
    p.add_argument("--part", type=int, default=0, help="조각 글(transcript.partN.md)의 로컬 시각이면 조각 번호")
    p.add_argument("--window", type=float, default=2.0, help="조회 반경 추가 창(초, 기본 2.0)")
    p.add_argument("--raw", action="store_true", help="2단계 정제 오버레이를 무시하고 원시 인덱스로 조회")
    p.add_argument("--force-ffmpeg", action="store_true", help="2단계 인덱스를 건너뛰고 ffmpeg로 단건 추출")
    p.set_defaults(func=do_frame)

    p = sub.add_parser("slides-probe", help="장표 위주 영상 여부를 판별하기 위한 샘플링·힌트 산출 또는 판정 기록")
    p.add_argument("meeting", help="시리즈/회의")
    p.add_argument("--samples", type=int, default=8, help="균등 샘플 수(6~8, 기본 8)")
    p.add_argument("--record", action="store_true", help="판정 결과를 video/probe-decision.json에 기록")
    p.add_argument("--decided-by", choices=list(contract.VALID_DECIDED_BY), help="판정 주체")
    p.add_argument("--is-slides", choices=["true", "false"], help="장표 위주 여부")
    p.add_argument("--hint", choices=list(contract.VALID_HINTS), default="", help="1차 수치 힌트")
    p.add_argument("--metrics", default="", help="metrics JSON 문자열(선택)")
    p.add_argument("--reason", default="", help="판정 이유")
    p.set_defaults(func=do_slides_probe)

    p = sub.add_parser("slides-index", help="장표 위주 영상의 전환 전후 프레임을 기계식으로 추출해 인덱스를 만든다")
    p.add_argument("meeting", help="시리즈/회의")
    p.add_argument("--force", action="store_true", help="기존 인덱스나 probe 비장표 판정을 무시하고 강제 재스캔")
    p.set_defaults(func=do_slides_index)

    p = sub.add_parser("slides-refine", help="별도 경량 비전 세션의 배치 정제 결과를 병합하거나 미정제 목록을 조회한다")
    p.add_argument("meeting", help="시리즈/회의")
    p.add_argument("--pending", action="store_true", help="미정제 frame_id 및 refine-tmp/ 1280px 경로 목록 출력")
    p.add_argument("--file", default="", help="경량 모델이 출력한 배치 정제 JSON 파일 경로")
    p.add_argument("--refined-by", default="", help="정제를 수행한 경량 비전 모델 식별자")
    p.add_argument("--replace", action="store_true", help="기존 정제 항목을 모두 교체(기본은 frame_id 단위 업서트)")
    p.set_defaults(func=do_slides_refine)

    p = sub.add_parser("media-purge", help="사용자 허락을 받은 회의의 processing/ 미디어를 OS 휴지통으로 옮긴다")
    p.add_argument("meeting", nargs="?", default="", help="시리즈/회의 (단일 대상)")
    p.add_argument("--done", action="store_true", help="완료 확정 후 정리 허락 대기(purge_pending) 회의 일괄")
    p.add_argument("--ready", action="store_true", help="ready 상태의 active 보관 회의 일괄")
    p.set_defaults(func=do_media_purge)
