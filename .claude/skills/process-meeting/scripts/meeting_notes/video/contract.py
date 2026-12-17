"""2단계 영상 LUT 계약·DTO·프로토콜(표준 라이브러리 전용).

교체 가능성이 확인된 외부 어댑터 경계(`SlideDetector`, `FrameExtractor`)만 프로토콜로 분리하고,
JSON 산출물 5종(`probe-decision.json`, `slides.raw.json`, `slides.refined.json`, `M frame` 응답)의
입출력 스키마를 검증한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

SCHEMA_VERSION = 1
VALID_HINTS = ("slides", "non-slides", "borderline")
VALID_DECIDED_BY = ("user", "auto-probe", "probe-fallback")
VALID_ROLES = ("first", "pre", "post", "last")
VALID_INDEX_STATUS = ("ok", "aborted_too_many_frames")
VALID_SOURCES = ("lut2-refined", "lut2-raw", "lut2-mixed", "ffmpeg-fallback")


class VideoDependencyError(RuntimeError):
    """`.venv` 영상 패키지 미설치 등 사용자 조치가 필요한 영상 의존성 오류."""


@dataclass(frozen=True)
class ProbeReport:
    """`video/probe-decision.json` DTO."""
    version: int
    original_sha256: str
    decided_by: str
    decided_at: str
    is_slides: bool
    hint: str | None
    metrics: dict | None
    reason: str

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "original_sha256": self.original_sha256,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at,
            "is_slides": self.is_slides,
            "hint": self.hint,
            "metrics": self.metrics,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class SlideCandidate:
    """`video/slides.raw.json` 개별 프레임 후보 DTO."""
    frame_id: str
    slide_index: int
    original_sec: float
    role: str
    change_score: float
    dhash: str
    file: str

    def to_dict(self) -> dict:
        return {
            "frame_id": self.frame_id,
            "slide_index": self.slide_index,
            "original_sec": self.original_sec,
            "role": self.role,
            "change_score": self.change_score,
            "dhash": self.dhash,
            "file": self.file,
        }


@dataclass(frozen=True)
class SlideIndex:
    """`video/slides.raw.json` DTO."""
    version: int
    status: str
    original_sha256: str
    duration_sec: float
    params: dict
    frames: tuple[SlideCandidate, ...]

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "status": self.status,
            "original_sha256": self.original_sha256,
            "duration_sec": self.duration_sec,
            "params": self.params,
            "frames": [f.to_dict() for f in self.frames],
        }


@dataclass(frozen=True)
class RefinedEntry:
    """`video/slides.refined.json` 개별 항목 DTO."""
    frame_id: str
    slide_index: int
    original_sec: float
    role: str
    keep: bool
    duplicate_of: str | None
    valid_from: float | None
    valid_to: float | None
    label: str
    keywords: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "frame_id": self.frame_id,
            "slide_index": self.slide_index,
            "original_sec": self.original_sec,
            "role": self.role,
            "keep": self.keep,
            "duplicate_of": self.duplicate_of,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "label": self.label,
            "keywords": list(self.keywords),
        }


@dataclass(frozen=True)
class RefinedIndex:
    """`video/slides.refined.json` DTO."""
    version: int
    original_sha256: str
    raw_sha256: str
    refined_by: str
    refined_count: int
    total_count: int
    entries: tuple[RefinedEntry, ...]

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "original_sha256": self.original_sha256,
            "raw_sha256": self.raw_sha256,
            "refined_by": self.refined_by,
            "refined_count": self.refined_count,
            "total_count": self.total_count,
            "entries": [e.to_dict() for e in self.entries],
        }


@dataclass(frozen=True)
class FrameItem:
    """`M frame` 응답의 개별 프레임 항목."""
    file: str
    original_sec: float
    origin: str                 # "refined" | "raw" | "ffmpeg-fallback"
    frame_id: str | None = None
    slide_index: int | None = None
    role: str | None = None
    valid_from: float | None = None
    valid_to: float | None = None
    label: str | None = None
    keywords: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        out: dict = {
            "file": self.file,
            "original_sec": self.original_sec,
            "origin": self.origin,
        }
        if self.frame_id is not None:
            out["frame_id"] = self.frame_id
        if self.slide_index is not None:
            out["slide_index"] = self.slide_index
        if self.role is not None:
            out["role"] = self.role
        if self.valid_from is not None:
            out["valid_from"] = self.valid_from
        if self.valid_to is not None:
            out["valid_to"] = self.valid_to
        if self.label is not None:
            out["label"] = self.label
        if self.keywords:
            out["keywords"] = list(self.keywords)
        return out


@dataclass(frozen=True)
class FrameHit:
    """`M frame` 응답 DTO."""
    query_at: str
    kept_sec: float
    orig_sec: float
    is_integer_stamp: bool
    window: tuple[float, float]
    source: str
    frames: tuple[FrameItem, ...]

    def to_dict(self) -> dict:
        return {
            "query_at": self.query_at,
            "kept_sec": self.kept_sec,
            "orig_sec": self.orig_sec,
            "is_integer_stamp": self.is_integer_stamp,
            "window": [self.window[0], self.window[1]],
            "source": self.source,
            "frames": [f.to_dict() for f in self.frames],
        }


@runtime_checkable
class SlideDetector(Protocol):
    """2단계 기계식 장표 전환 감지기 프로토콜(교체 축)."""

    def detect(
        self,
        video_path: Path,
        frames_dir: Path,
        *,
        original_sha256: str,
        params: dict | None = None,
    ) -> SlideIndex:
        ...


@runtime_checkable
class FrameExtractor(Protocol):
    """단건 프레임 추출기 프로토콜(교체 축)."""

    def extract(
        self,
        video_path: Path,
        extract_sec: float,
        cache_dir: Path,
        *,
        video_pts_offset_sec: float = 0.0,
    ) -> Path:
        ...


def validate_probe_report(data: dict) -> ProbeReport:
    if not isinstance(data, dict):
        raise ValueError("probe-decision.json은 딕셔너리여야 합니다.")
    if data.get("version") != SCHEMA_VERSION:
        raise ValueError(f"지원하지 않는 probe-decision 버전입니다: {data.get('version')}")
    decided_by = data.get("decided_by")
    if decided_by not in VALID_DECIDED_BY:
        raise ValueError(f"decided_by 값이 잘못되었습니다: {decided_by}")
    hint = data.get("hint")
    if hint is not None and hint not in VALID_HINTS:
        raise ValueError(f"hint 값이 잘못되었습니다: {hint}")
    if not isinstance(data.get("is_slides"), bool):
        raise ValueError("is_slides는 불리언이어야 합니다.")
    sha = str(data.get("original_sha256", "")).strip()
    if not sha:
        raise ValueError("probe-decision에 original_sha256이 없습니다.")
    return ProbeReport(
        version=SCHEMA_VERSION,
        original_sha256=sha,
        decided_by=decided_by,
        decided_at=str(data.get("decided_at", "")),
        is_slides=data["is_slides"],
        hint=hint,
        metrics=data.get("metrics"),
        reason=str(data.get("reason", "")),
    )


def validate_slide_candidate(data: dict) -> SlideCandidate:
    if not isinstance(data, dict):
        raise ValueError("SlideCandidate는 딕셔너리여야 합니다.")
    role = data.get("role")
    if role not in VALID_ROLES:
        raise ValueError(f"알 수 없는 role입니다: {role}")
    fid = str(data.get("frame_id", "")).strip()
    if not fid:
        raise ValueError("frame_id가 비어 있습니다.")
    file_path = str(data.get("file", "")).strip()
    if not file_path:
        raise ValueError(f"{fid}: file 경로가 비어 있습니다.")
    return SlideCandidate(
        frame_id=fid,
        slide_index=int(data["slide_index"]),
        original_sec=float(data["original_sec"]),
        role=role,
        change_score=float(data.get("change_score", 0.0)),
        dhash=str(data.get("dhash", "")),
        file=file_path,
    )


def validate_slide_index(data: dict) -> SlideIndex:
    if not isinstance(data, dict):
        raise ValueError("slides.raw.json은 딕셔너리여야 합니다.")
    if data.get("version") != SCHEMA_VERSION:
        raise ValueError(f"지원하지 않는 slides.raw 버전입니다: {data.get('version')}")
    status = data.get("status")
    if status not in VALID_INDEX_STATUS:
        raise ValueError(f"알 수 없는 slides.raw status입니다: {status}")
    sha = str(data.get("original_sha256", "")).strip()
    if not sha:
        raise ValueError("slides.raw에 original_sha256이 없습니다.")
    raw_frames = data.get("frames")
    if not isinstance(raw_frames, list):
        raise ValueError("slides.raw frames는 목록이어야 합니다.")
    frames = tuple(validate_slide_candidate(f) for f in raw_frames)
    seen: set[str] = set()
    for f in frames:
        if f.frame_id in seen:
            raise ValueError(f"slides.raw에 중복 frame_id가 있습니다: {f.frame_id}")
        seen.add(f.frame_id)
    return SlideIndex(
        version=SCHEMA_VERSION,
        status=status,
        original_sha256=sha,
        duration_sec=float(data["duration_sec"]),
        params=dict(data.get("params", {})),
        frames=frames,
    )


def validate_refined_index(data: dict) -> RefinedIndex:
    if not isinstance(data, dict):
        raise ValueError("slides.refined.json은 딕셔너리여야 합니다.")
    if data.get("version") != SCHEMA_VERSION:
        raise ValueError(f"지원하지 않는 slides.refined 버전입니다: {data.get('version')}")
    sha = str(data.get("original_sha256", "")).strip()
    rsha = str(data.get("raw_sha256", "")).strip()
    if not sha or not rsha:
        raise ValueError("slides.refined에 original_sha256 또는 raw_sha256이 없습니다.")
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise ValueError("slides.refined entries는 목록이어야 합니다.")
    entries: list[RefinedEntry] = []
    for e in raw_entries:
        role = e.get("role")
        if role not in VALID_ROLES:
            raise ValueError(f"slides.refined role이 잘못되었습니다: {role}")
        if not isinstance(e.get("keep"), bool):
            raise ValueError(f"{e.get('frame_id')}: keep은 불리언이어야 합니다.")
        dup = e.get("duplicate_of")
        if dup is not None and not isinstance(dup, str):
            raise ValueError(f"{e.get('frame_id')}: duplicate_of는 문자열 또는 null이어야 합니다.")
        vf = e.get("valid_from")
        vt = e.get("valid_to")
        kws = e.get("keywords", [])
        if not isinstance(kws, list):
            raise ValueError(f"{e.get('frame_id')}: keywords는 목록이어야 합니다.")
        entries.append(
            RefinedEntry(
                frame_id=str(e["frame_id"]),
                slide_index=int(e["slide_index"]),
                original_sec=float(e["original_sec"]),
                role=role,
                keep=e["keep"],
                duplicate_of=dup,
                valid_from=None if vf is None else float(vf),
                valid_to=None if vt is None else float(vt),
                label=str(e.get("label", "")),
                keywords=tuple(str(k) for k in kws),
            )
        )
    return RefinedIndex(
        version=SCHEMA_VERSION,
        original_sha256=sha,
        raw_sha256=rsha,
        refined_by=str(data.get("refined_by", "unknown")),
        refined_count=int(data.get("refined_count", len(entries))),
        total_count=int(data.get("total_count", len(entries))),
        entries=tuple(entries),
    )


def validate_refine_batch(data: dict | list, valid_frame_ids: set[str]) -> list[dict]:
    """경량 비전 모델 배치 입력 검증(시각 판단 필드만 허용)."""
    items = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise ValueError("정제 배치 입력은 비어 있지 않은 목록(또는 entries 키를 가진 객체)이어야 합니다.")
    out: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("정제 배치 항목은 딕셔너리여야 합니다.")
        fid = str(item.get("frame_id", "")).strip()
        if not fid or fid not in valid_frame_ids:
            raise ValueError(f"slides.raw.json에 없는 frame_id입니다: {fid!r}")
        if fid in seen:
            raise ValueError(f"배치 안에 중복된 frame_id가 있습니다: {fid}")
        seen.add(fid)
        keep = item.get("keep")
        if not isinstance(keep, bool):
            raise ValueError(f"{fid}: keep은 불리언이어야 합니다.")
        dup = item.get("duplicate_of")
        if dup is not None:
            if not isinstance(dup, str) or dup not in valid_frame_ids:
                raise ValueError(f"{fid}: duplicate_of({dup!r})가 slides.raw.json에 없습니다.")
            if dup == fid:
                raise ValueError(f"{fid}: 자기 자신을 duplicate_of로 가리킬 수 없습니다.")
            if keep:
                raise ValueError(f"{fid}: keep=true인 항목에는 duplicate_of를 지정할 수 없습니다.")
        kws = item.get("keywords", [])
        if not isinstance(kws, list) or not all(isinstance(k, str) for k in kws):
            raise ValueError(f"{fid}: keywords는 문자열 목록이어야 합니다.")
        out.append(
            {
                "frame_id": fid,
                "keep": keep,
                "duplicate_of": dup,
                "label": str(item.get("label", "")),
                "keywords": list(kws),
            }
        )
    return out


def validate_frame_hit(data: dict) -> FrameHit:
    if not isinstance(data, dict):
        raise ValueError("FrameHit은 딕셔너리여야 합니다.")
    source = data.get("source")
    if source not in VALID_SOURCES:
        raise ValueError(f"알 수 없는 frame source입니다: {source}")
    win = data.get("window")
    if not isinstance(win, (list, tuple)) or len(win) != 2:
        raise ValueError("window는 [start, end] 2원소여야 합니다.")
    items: list[FrameItem] = []
    for f in data.get("frames", []):
        items.append(
            FrameItem(
                file=str(f["file"]),
                original_sec=float(f["original_sec"]),
                origin=str(f["origin"]),
                frame_id=f.get("frame_id"),
                slide_index=f.get("slide_index"),
                role=f.get("role"),
                valid_from=f.get("valid_from"),
                valid_to=f.get("valid_to"),
                label=f.get("label"),
                keywords=tuple(f.get("keywords", ())),
            )
        )
    return FrameHit(
        query_at=str(data["query_at"]),
        kept_sec=float(data["kept_sec"]),
        orig_sec=float(data["orig_sec"]),
        is_integer_stamp=bool(data["is_integer_stamp"]),
        window=(float(win[0]), float(win[1])),
        source=source,
        frames=tuple(items),
    )
