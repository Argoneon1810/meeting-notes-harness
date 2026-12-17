"""`ffprobe`/`ffmpeg` 외부 바이너리 어댑터.

- 1차(묶음 1): `has_video`, `stream_offsets` (비공개 `media._run` 미사용, `timeout=30`)
- 2차(묶음 2): `FfmpegFrameExtractor`(`FrameExtractor` 구현체), `probe_slide_likeness`(3분 타임아웃용
  6~8시점 샘플링·중앙 70% 크롭 SSIM/Canny 에지 밀도 3분류 힌트 산출)
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import subprocess
from dataclasses import dataclass
from pathlib import Path

from meeting_notes import media, paths

PROBE_TIMEOUT_SEC = 30
FFMPEG_TIMEOUT_SEC = 180

_SSIM_ALL_RE = re.compile(r"All:([0-9]+(?:\.[0-9]+)?)")
_YAVG_RE = re.compile(r"lavfi\.signalstats\.YAVG=([0-9]+(?:\.[0-9]+)?)")


@dataclass(frozen=True)
class StreamOffsets:
    audio_start_time: float
    video_start_time: float
    format_start_time: float

    @property
    def av_offset_sec(self) -> float:
        return round(self.audio_start_time - self.video_start_time, 6)

    @property
    def video_pts_offset_sec(self) -> float:
        return round(self.video_start_time - self.format_start_time, 6)


def _run_probe(args: list[str], timeout: int = PROBE_TIMEOUT_SEC) -> str:
    try:
        p = subprocess.run(
            ["ffprobe", *args],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except FileNotFoundError as e:
        raise media.MediaError("ffprobe를 찾지 못했습니다. ffmpeg를 설치하고 PATH에 넣어 주세요.") from e
    except subprocess.TimeoutExpired as e:
        raise media.MediaError(f"ffprobe 시간 초과({timeout}초): {' '.join(args[-2:])}") from e
    if p.returncode:
        err = p.stderr.decode("utf-8", "replace").strip()[-300:]
        raise media.MediaError(f"ffprobe 실패: {err}")
    return p.stdout.decode("utf-8", "replace")


def _run_ffmpeg(args: list[str], *, want_stderr: bool = False, timeout: int = FFMPEG_TIMEOUT_SEC) -> str:
    level = "info" if want_stderr else "error"
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", level, "-y", *args]
    try:
        p = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout)
    except FileNotFoundError as e:
        raise media.MediaError("ffmpeg를 찾지 못했습니다. ffmpeg를 설치하고 PATH에 넣어 주세요.") from e
    except subprocess.TimeoutExpired as e:
        raise media.MediaError(f"ffmpeg 시간 초과({timeout}초)") from e
    if p.returncode:
        err = p.stderr.decode("utf-8", "replace").strip()[-300:]
        raise media.MediaError(f"ffmpeg 실패: {err}")
    return (p.stderr if want_stderr else p.stdout).decode("utf-8", "replace")


def _is_real_video_stream(stream: dict) -> bool:
    if stream.get("codec_type") != "video":
        return False
    disp = stream.get("disposition") or {}
    return int(disp.get("attached_pic", 0)) == 0


def _parse_optional_float(value) -> float | None:
    if value is None or value == "" or str(value).upper() == "N/A":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def has_video(path: Path) -> bool:
    """파일에 앨범 커버(`attached_pic`)가 아닌 실제 비디오 스트림이 있는지 판별한다."""
    out = _run_probe(
        [
            "-v", "error",
            "-select_streams", "v",
            "-show_entries", "stream=codec_type,disposition",
            "-of", "json",
            str(path),
        ]
    )
    try:
        data = json.loads(out)
    except ValueError as e:
        raise media.MediaError(f"ffprobe 스트림 정보를 읽지 못했습니다: {path.name}") from e
    return any(_is_real_video_stream(s) for s in data.get("streams", []))


def stream_offsets(path: Path) -> StreamOffsets:
    """컨테이너의 오디오·비디오·포맷 `start_time`을 읽어 원점 보정 오프셋을 구한다."""
    out = _run_probe(
        [
            "-v", "error",
            "-show_entries", "format=start_time:stream=codec_type,start_time,disposition",
            "-of", "json",
            str(path),
        ]
    )
    try:
        data = json.loads(out)
    except ValueError as e:
        raise media.MediaError(f"ffprobe 오프셋 정보를 읽지 못했습니다: {path.name}") from e

    audio_start: float | None = None
    video_start: float | None = None
    for s in data.get("streams", []):
        if _is_real_video_stream(s) and video_start is None:
            video_start = _parse_optional_float(s.get("start_time"))
            if video_start is None:
                video_start = 0.0
        elif s.get("codec_type") == "audio" and audio_start is None:
            audio_start = _parse_optional_float(s.get("start_time"))
            if audio_start is None:
                audio_start = 0.0

    a_val = 0.0 if audio_start is None else audio_start
    v_val = 0.0 if video_start is None else video_start
    fmt_start = _parse_optional_float((data.get("format") or {}).get("start_time"))
    if fmt_start is None:
        fmt_start = min(a_val, v_val)
    return StreamOffsets(audio_start_time=a_val, video_start_time=v_val, format_start_time=fmt_start)


class FfmpegFrameExtractor:
    """`FrameExtractor` 프로토콜 구현체: 단건 추출 + `processing/.../cache/` 재사용."""

    def extract(
        self,
        video_path: Path,
        extract_sec: float,
        cache_dir: Path,
        *,
        video_pts_offset_sec: float = 0.0,
    ) -> Path:
        ms = max(0, round(float(extract_sec) * 1000))
        cache_dir.mkdir(parents=True, exist_ok=True)
        dst = cache_dir / f"c_{ms:08d}.jpg"
        if dst.is_file() and dst.stat().st_size > 0:
            return dst
        container_seek_sec = max(0.0, float(extract_sec) + float(video_pts_offset_sec))
        part = cache_dir / f"c_{ms:08d}.part.jpg"
        try:
            _run_ffmpeg(
                [
                    "-ss", f"{container_seek_sec:.3f}",
                    "-i", str(video_path),
                    "-frames:v", "1",
                    "-q:v", "2",
                    str(part),
                ]
            )
            if not part.is_file() or part.stat().st_size == 0:
                raise media.MediaError(f"프레임을 추출하지 못했습니다(시각 {extract_sec:.3f}초): {video_path.name}")
            os.replace(part, dst)
        finally:
            part.unlink(missing_ok=True)
        return dst


def parse_ssim_all(stderr_text: str) -> float | None:
    matches = _SSIM_ALL_RE.findall(stderr_text)
    return float(matches[-1]) if matches else None


def parse_yavg(stderr_text: str) -> float | None:
    matches = _YAVG_RE.findall(stderr_text)
    return float(matches[-1]) if matches else None


def classify_hint(static_ratio: float | None, edge_density: float | None) -> str:
    if static_ratio is None:
        return "borderline"
    if static_ratio >= 0.6 and edge_density is not None and edge_density >= 0.03:
        return "slides"
    if static_ratio <= 0.25:
        return "non-slides"
    return "borderline"


def _measure_pair_ssim(video_path: Path, t1: float, t2: float) -> float | None:
    stderr = _run_ffmpeg(
        [
            "-ss", f"{t1:.3f}", "-i", str(video_path),
            "-ss", f"{t2:.3f}", "-i", str(video_path),
            "-frames:v", "1",
            "-filter_complex",
            "[0:v]crop=iw*0.7:ih*0.7,setpts=PTS-STARTPTS[a];[1:v]crop=iw*0.7:ih*0.7,setpts=PTS-STARTPTS[b];[a][b]ssim",
            "-f", "null", "-",
        ],
        want_stderr=True,
    )
    return parse_ssim_all(stderr)


def _measure_edge_density(video_path: Path, t: float) -> float | None:
    stderr = _run_ffmpeg(
        [
            "-ss", f"{t:.3f}", "-i", str(video_path),
            "-frames:v", "1",
            "-vf", "crop=iw*0.7:ih*0.7,edgedetect=mode=canny,signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG",
            "-f", "null", "-",
        ],
        want_stderr=True,
    )
    yavg = parse_yavg(stderr)
    return None if yavg is None else round(yavg / 255.0, 6)


def probe_slide_likeness(
    video_path: Path,
    sample_dir: Path,
    *,
    sample_count: int = 8,
    video_pts_offset_sec: float = 0.0,
) -> dict:
    """3분 타임아웃용 균등 6~8시점 샘플링과 중앙 70% SSIM/Canny 에지 밀도 1차 힌트를 산출한다."""
    dur = media.duration(video_path)
    sample_dir.mkdir(parents=True, exist_ok=True)
    if dur < 1.5:
        t0 = max(0.0, dur / 2.0 + video_pts_offset_sec)
        p01 = sample_dir / "p_01.jpg"
        _run_ffmpeg(
            ["-ss", f"{t0:.3f}", "-i", str(video_path), "-frames:v", "1",
             "-vf", "scale='min(960,iw)':-2", "-q:v", "4", str(p01)]
        )
        return {
            "hint": "borderline",
            "metrics": {"sample_count": 1, "static_ratio": None, "edge_density": None},
            "samples": [paths.relative(p01)],
        }

    if dur < 10.0:
        n = max(1, min(6, int(math.floor(dur / 1.5))))
    else:
        n = max(6, min(8, int(sample_count)))

    samples: list[str] = []
    ssim_vals: list[float] = []
    edge_vals: list[float] = []
    for i in range(n):
        t = dur * (i + 1) / (n + 1)
        t2 = min(max(0.0, dur - 0.1), t + 1.0)
        seek1 = max(0.0, t + video_pts_offset_sec)
        seek2 = max(0.0, t2 + video_pts_offset_sec)
        jpg = sample_dir / f"p_{i + 1:02d}.jpg"
        _run_ffmpeg(
            ["-ss", f"{seek1:.3f}", "-i", str(video_path), "-frames:v", "1",
             "-vf", "scale='min(960,iw)':-2", "-q:v", "4", str(jpg)]
        )
        samples.append(paths.relative(jpg))
        if (s := _measure_pair_ssim(video_path, seek1, seek2)) is not None:
            ssim_vals.append(s)
        if (e := _measure_edge_density(video_path, seek1)) is not None:
            edge_vals.append(e)

    static_ratio = round(sum(1 for s in ssim_vals if s >= 0.98) / len(ssim_vals), 4) if ssim_vals else None
    edge_density = round(statistics.median(edge_vals), 4) if edge_vals else None
    hint = classify_hint(static_ratio, edge_density)
    return {
        "hint": hint,
        "metrics": {"sample_count": n, "static_ratio": static_ratio, "edge_density": edge_density},
        "samples": samples,
    }
