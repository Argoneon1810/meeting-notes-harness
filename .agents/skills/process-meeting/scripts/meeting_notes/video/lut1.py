"""1단계 오프셋 룩업테이블(LUT) 순수 도메인(표준 라이브러리 전용).

무음 제거 전처리로 압축된 오디오 시각(`kept_sec`)을 원본 영상의 비디오 스트림 0초 기준 시각(`orig_sec`)으로
밀리초 정밀도 O(log N) 역매핑한다.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from typing import Iterable, Protocol

LUT_VERSION = 1
DEFAULT_MARGIN_SEC = 1.0
CONTIGUITY_TOL_SEC = 0.002
CUT_BOUNDARY_TOL_SEC = 0.02
AV_OFFSET_WARN_SEC = 0.5

_CUTS_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_HMS_RE = re.compile(r"^(\d+):([0-5]\d):([0-5]\d(?:\.\d+)?)$")
_MS_RE = re.compile(r"^(\d+):([0-5]\d(?:\.\d+)?)$")
_SEC_RE = re.compile(r"^(\d+(?:\.\d+)?)$")


class RawClipLike(Protocol):
    start: int
    end: int
    length: int
    offset: int


@dataclass(frozen=True)
class ClipSpan:
    kept_start: float
    kept_end: float
    orig_start: float
    orig_end: float
    shift: float

    def to_dict(self) -> dict:
        return {
            "kept_start": self.kept_start,
            "kept_end": self.kept_end,
            "orig_start": self.orig_start,
            "orig_end": self.orig_end,
            "shift": self.shift,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ClipSpan:
        try:
            ks = float(data["kept_start"])
            ke = float(data["kept_end"])
            os_ = float(data["orig_start"])
            oe = float(data["orig_end"])
            sh = float(data["shift"])
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"LUT 세그먼트 형식이 잘못되었습니다: {e}") from e
        if ke < ks or oe < os_:
            raise ValueError(f"LUT 세그먼트 구간이 역전되었습니다: kept=[{ks}, {ke}], orig=[{os_}, {oe}]")
        return cls(kept_start=ks, kept_end=ke, orig_start=os_, orig_end=oe, shift=sh)


@dataclass(frozen=True)
class OffsetLut:
    version: int
    original_sha256: str
    cuts_id: str
    av_offset_sec: float
    video_pts_offset_sec: float
    margin_sec: float
    segments: tuple[ClipSpan, ...]

    @property
    def total_kept_duration(self) -> float:
        return self.segments[-1].kept_end if self.segments else 0.0

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "original_sha256": self.original_sha256,
            "cuts_id": self.cuts_id,
            "av_offset_sec": self.av_offset_sec,
            "video_pts_offset_sec": self.video_pts_offset_sec,
            "margin_sec": self.margin_sec,
            "segments": [s.to_dict() for s in self.segments],
        }

    @classmethod
    def from_dict(cls, data: dict) -> OffsetLut:
        if not isinstance(data, dict):
            raise ValueError("LUT 데이터가 딕셔너리가 아닙니다.")
        version = data.get("version")
        if version != LUT_VERSION:
            raise ValueError(f"지원하지 않는 LUT 버전입니다: {version}")
        raw_segs = data.get("segments")
        if not isinstance(raw_segs, list) or not raw_segs:
            raise ValueError("LUT 세그먼트가 비어 있습니다.")
        segs = tuple(ClipSpan.from_dict(s) for s in raw_segs)
        for prev, cur in zip(segs, segs[1:]):
            if cur.kept_start < prev.kept_start:
                raise ValueError("LUT 세그먼트가 kept_start 오름차순이 아닙니다.")
            if abs(prev.kept_end - cur.kept_start) > CONTIGUITY_TOL_SEC:
                raise ValueError(
                    f"LUT 세그먼트가 연속되지 않습니다: {prev.kept_end} -> {cur.kept_start}"
                )
        sha = str(data.get("original_sha256", "")).strip()
        cid = str(data.get("cuts_id", "")).strip()
        if not sha:
            raise ValueError("LUT에 original_sha256이 없습니다.")
        if cid != "identity" and not _CUTS_ID_RE.match(cid):
            raise ValueError(f"LUT cuts_id 형식이 잘못되었습니다: {cid}")
        margin = float(data.get("margin_sec", DEFAULT_MARGIN_SEC))
        if margin < 0:
            raise ValueError(f"LUT margin_sec은 0 이상이어야 합니다: {margin}")
        return cls(
            version=LUT_VERSION,
            original_sha256=sha,
            cuts_id=cid,
            av_offset_sec=float(data.get("av_offset_sec", 0.0)),
            video_pts_offset_sec=float(data.get("video_pts_offset_sec", 0.0)),
            margin_sec=margin,
            segments=segs,
        )


@dataclass(frozen=True)
class LookupResult:
    kept_sec: float
    orig_sec: float
    is_integer_stamp: bool
    shift: float
    clamped: bool = False


def parse_timestamp(text: str) -> tuple[float, bool]:
    """시각 문자열(`HH:MM:SS(.mmm)`, `MM:SS(.mmm)`, 초) → `(초, is_integer_stamp)`."""
    raw = text.strip()
    if not raw:
        raise ValueError("시각 문자열이 비어 있습니다.")
    is_int = "." not in raw
    if m := _HMS_RE.match(raw):
        sec = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        return sec, is_int
    if m := _MS_RE.match(raw):
        sec = int(m[1]) * 60 + float(m[2])
        return sec, is_int
    if m := _SEC_RE.match(raw):
        return float(m[1]), is_int
    raise ValueError(f"해석할 수 없는 시각 형식입니다: {text!r} (예: 12:34, 01:12:34.500, 754)")


def _merge_intervals(intervals: Iterable[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    ordered = sorted((float(a), float(b)) for a, b in intervals if b > a)
    if not ordered:
        return []
    merged = [ordered[0]]
    for a, b in ordered[1:]:
        pa, pb = merged[-1]
        if a <= pb + tol:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))
    return merged


def _validate_cuts_complement(segments: tuple[ClipSpan, ...], cuts: list[tuple[float, float]]) -> None:
    merged_cuts = _merge_intervals(cuts, CUT_BOUNDARY_TOL_SEC)
    if not merged_cuts:
        return
    # 1) 생존 구간이 절단 구간과 유의미하게 겹치지 않아야 한다.
    for seg in segments:
        for ca, cb in merged_cuts:
            overlap = min(seg.orig_end, cb) - max(seg.orig_start, ca)
            if overlap > CUT_BOUNDARY_TOL_SEC:
                raise ValueError(
                    f"생존 클립 [{seg.orig_start:.3f}, {seg.orig_end:.3f}]이 절단 구간 "
                    f"[{ca:.3f}, {cb:.3f}]과 {overlap:.3f}초 겹칩니다."
                )
    # 2) 인접 생존 구간 사이의 빈틈(앞부분 포함)이 절단 구간 경계와 일치해야 한다.
    kept_orig = _merge_intervals(((s.orig_start, s.orig_end) for s in segments), CUT_BOUNDARY_TOL_SEC)
    gaps: list[tuple[float, float]] = []
    if kept_orig[0][0] > CUT_BOUNDARY_TOL_SEC:
        gaps.append((0.0, kept_orig[0][0]))
    for (_, prev_end), (cur_start, _) in zip(kept_orig, kept_orig[1:]):
        if cur_start - prev_end > CUT_BOUNDARY_TOL_SEC:
            gaps.append((prev_end, cur_start))
    for ga, gb in gaps:
        matched = any(
            abs(ca - ga) <= CUT_BOUNDARY_TOL_SEC and abs(cb - gb) <= CUT_BOUNDARY_TOL_SEC
            for ca, cb in merged_cuts
        )
        if not matched:
            raise ValueError(
                f"생존 클립 사이의 빈 구간 [{ga:.3f}, {gb:.3f}]이 plan.cuts와 일치하지 않습니다."
            )
    # 3) 끝부분 절단 구간을 제외한 모든 절단 구간이 생존 클립 사이 빈틈으로 설명되어야 한다.
    last_orig_end = kept_orig[-1][1]
    for ca, cb in merged_cuts:
        if ca >= last_orig_end - CUT_BOUNDARY_TOL_SEC:
            continue
        matched = any(
            abs(ca - ga) <= CUT_BOUNDARY_TOL_SEC and abs(cb - gb) <= CUT_BOUNDARY_TOL_SEC
            for ga, gb in gaps
        )
        if not matched:
            raise ValueError(
                f"plan.cuts 구간 [{ca:.3f}, {cb:.3f}]에 대응하는 생존 클립 경계가 없습니다."
            )


def build_from_clips(
    clip_spans: Iterable[RawClipLike],
    sample_rate: int,
    first_start: int,
    *,
    original_sha256: str,
    cuts_id: str,
    cuts: list[tuple[float, float]] | None = None,
    av_offset_sec: float = 0.0,
    video_pts_offset_sec: float = 0.0,
    margin_sec: float = DEFAULT_MARGIN_SEC,
) -> OffsetLut:
    """`soundcraft-cli` 실측 클립 튜플에서 1단계 LUT를 생성한다(폴백 없음)."""
    if sample_rate <= 0:
        raise ValueError(f"sample_rate는 양수여야 합니다: {sample_rate}")
    ordered = sorted(clip_spans, key=lambda c: c.start)
    if not ordered:
        raise ValueError("LUT 생성용 생존 클립(clip_spans)이 비어 있습니다.")
    if not original_sha256:
        raise ValueError("original_sha256이 비어 있습니다.")
    if cuts_id != "identity" and not _CUTS_ID_RE.match(cuts_id):
        raise ValueError(f"cuts_id는 8자리 16진수 또는 'identity'여야 합니다: {cuts_id}")

    segs: list[ClipSpan] = []
    prev_kept_end_raw: float | None = None
    for c in ordered:
        if c.end <= c.start or c.length <= 0:
            raise ValueError(f"잘못된 클립 샘플 범위입니다: {c}")
        if c.start < first_start:
            raise ValueError(f"클립 시작({c.start})이 first_start({first_start})보다 앞섭니다.")
        if abs((c.end - c.start) - c.length) > max(1, int(CONTIGUITY_TOL_SEC * sample_rate)):
            raise ValueError(f"클립 길이({c.length})가 start..end({c.end - c.start})와 다릅니다.")
        kept_start_raw = (c.start - first_start) / sample_rate
        kept_end_raw = (c.end - first_start) / sample_rate
        if prev_kept_end_raw is not None and abs(prev_kept_end_raw - kept_start_raw) > CONTIGUITY_TOL_SEC:
            raise ValueError(
                f"편집 오디오 클립이 연속되지 않습니다: {prev_kept_end_raw:.6f}s -> {kept_start_raw:.6f}s"
            )
        prev_kept_end_raw = kept_end_raw
        orig_start_raw = c.offset / sample_rate
        orig_end_raw = (c.offset + c.length) / sample_rate
        shift_raw = orig_start_raw - kept_start_raw
        segs.append(
            ClipSpan(
                kept_start=round(kept_start_raw, 3),
                kept_end=round(kept_end_raw, 3),
                orig_start=round(orig_start_raw, 3),
                orig_end=round(orig_end_raw, 3),
                shift=round(shift_raw, 3),
            )
        )
    seg_tuple = tuple(segs)
    if cuts:
        _validate_cuts_complement(seg_tuple, cuts)
    return OffsetLut(
        version=LUT_VERSION,
        original_sha256=original_sha256,
        cuts_id=cuts_id,
        av_offset_sec=round(float(av_offset_sec), 6),
        video_pts_offset_sec=round(float(video_pts_offset_sec), 6),
        margin_sec=float(margin_sec),
        segments=seg_tuple,
    )


def build_identity(
    duration_sec: float,
    *,
    original_sha256: str,
    av_offset_sec: float = 0.0,
    video_pts_offset_sec: float = 0.0,
    margin_sec: float = DEFAULT_MARGIN_SEC,
) -> OffsetLut:
    """무음 절단이 없는 경로(`--no-cut`, VAD 없음, `plan.cuts==[]`, `M audio`, 직접 업로드)의 항등 LUT."""
    if duration_sec <= 0:
        raise ValueError(f"duration_sec은 양수여야 합니다: {duration_sec}")
    if not original_sha256:
        raise ValueError("original_sha256이 비어 있습니다.")
    end = round(float(duration_sec), 3)
    return OffsetLut(
        version=LUT_VERSION,
        original_sha256=original_sha256,
        cuts_id="identity",
        av_offset_sec=round(float(av_offset_sec), 6),
        video_pts_offset_sec=round(float(video_pts_offset_sec), 6),
        margin_sec=float(margin_sec),
        segments=(ClipSpan(kept_start=0.0, kept_end=end, orig_start=0.0, orig_end=end, shift=0.0),),
    )


def to_original(lut: OffsetLut, timestamp: str | float, *, part_start: float = 0.0) -> LookupResult:
    """전처리 오디오 시각 → 원본 영상 비디오 스트림 0초 기준 시각(`orig_sec`)."""
    if isinstance(timestamp, str):
        t, is_int = parse_timestamp(timestamp)
    else:
        t, is_int = float(timestamp), False
    t += float(part_start)
    if t < 0.0:
        raise ValueError(f"시각은 0 이상이어야 합니다: {t:.3f}초")
    total = lut.total_kept_duration
    if t > total + lut.margin_sec:
        raise ValueError(
            f"시각 {t:.3f}초가 전처리 오디오 길이({total:.3f}초 + 허용 오차 {lut.margin_sec:.1f}초)를 넘었습니다."
        )
    clamped = False
    if t > total:
        t = total
        clamped = True
    starts = [s.kept_start for s in lut.segments]
    idx = max(0, bisect_right(starts, t) - 1)
    seg = lut.segments[idx]
    orig_sec = max(0.0, round(t + seg.shift + lut.av_offset_sec, 3))
    return LookupResult(
        kept_sec=round(t, 3),
        orig_sec=orig_sec,
        is_integer_stamp=is_int,
        shift=seg.shift,
        clamped=clamped,
    )


def verify_integrity(
    lut: OffsetLut,
    *,
    expected_sha256: str | None = None,
    expected_cuts_id: str | None = None,
) -> None:
    """LUT의 `original_sha256`과 8자 `cuts_id` 무결성을 검증한다."""
    if expected_sha256 is not None and lut.original_sha256 != expected_sha256:
        raise ValueError(
            f"원본 영상 해시가 일치하지 않습니다(LUT: {lut.original_sha256[:12]}, 기대: {expected_sha256[:12]})."
        )
    if expected_cuts_id is not None and lut.cuts_id != expected_cuts_id:
        raise ValueError(
            f"전처리 절단 지문(cuts_id)이 일치하지 않습니다(LUT: {lut.cuts_id}, 기대: {expected_cuts_id})."
        )
