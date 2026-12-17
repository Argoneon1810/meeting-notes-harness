"""`SlideDetector` 구현체(`OpenCvSlideDetector`) 호스트(표준 라이브러리 전용).

`meeting_notes/vad/find.py`와 동일하게 `.venv` 파이썬 서브프로세스로 `worker.py`를 호출하며,
작업은 `processing/.../.slides-work-*` 임시 폴더에서 수행한 뒤 완료 시에만 `frames/`로 원자 이동한다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from meeting_notes import paths
from meeting_notes.video import contract

WORKER = Path(__file__).resolve().parent / "worker.py"
INSTALL_HINT = ".venv/Scripts/python.exe -m pip install opencv-python-headless Pillow imagehash"
SCAN_TIMEOUT_SEC = 1800


def _worker_python() -> Path:
    py = paths.venv_python(("MEETING_VIDEO_PYTHON", "MEETING_VAD_PYTHON"))
    if py is None:
        raise contract.VideoDependencyError(
            f"2단계 영상 스캔을 위한 .venv 파이썬을 찾지 못했습니다. 설치: {INSTALL_HINT}"
        )
    return py


def _call_worker(py: Path, args: list[str], *, timeout: int = SCAN_TIMEOUT_SEC) -> dict:
    try:
        p = subprocess.run(
            [str(py), "-X", "utf8", "-I", str(WORKER), *args],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"2단계 영상 워커 실행 실패: {e}") from e

    lines = [x for x in p.stdout.decode("utf-8", "replace").strip().splitlines() if x.strip()]
    if not lines:
        err = p.stderr.decode("utf-8", "replace").strip()[-300:]
        raise RuntimeError(f"2단계 영상 워커 출력이 비어 있습니다: {err}")
    try:
        data = json.loads(lines[-1])
    except ValueError as e:
        err = p.stderr.decode("utf-8", "replace").strip()[-300:]
        raise RuntimeError(f"2단계 영상 워커 응답을 읽지 못했습니다: {err}") from e

    if data.get("missing"):
        raise contract.VideoDependencyError(
            f".venv에 영상 패키지가 누락되었습니다({', '.join(data['missing'])}). 설치: {INSTALL_HINT}"
        )
    if p.returncode != 0 or data.get("error"):
        raise RuntimeError(f"2단계 영상 워커 실패: {data.get('error', p.returncode)}")
    return data


def ensure_worker_ready() -> Path:
    """기동 점검: `.venv` 파이썬과 필수 영상 패키지 존재 여부를 확인한다."""
    py = _worker_python()
    res = _call_worker(py, ["check"], timeout=30)
    if not res.get("ok"):
        raise contract.VideoDependencyError(f".venv 영상 패키지 점검 실패. 설치: {INSTALL_HINT}")
    return py


def downscale_batch(items: list[dict], *, max_side: int = 1280) -> dict[str, str]:
    """`refine-tmp/` 1280px 다운스케일을 `.venv` 워커 단일 호출로 처리한다."""
    if not items:
        return {}
    py = ensure_worker_ready()
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False) as tf:
        json.dump(items, tf, ensure_ascii=False)
        spec_path = Path(tf.name)
    try:
        res = _call_worker(py, ["downscale", str(spec_path), str(max_side)], timeout=300)
        return dict(res.get("paths", {}))
    finally:
        spec_path.unlink(missing_ok=True)


class OpenCvSlideDetector:
    """`SlideDetector` 프로토콜 구현체: `.venv` OpenCV 4분류 변화율 스캐너."""

    def detect(
        self,
        video_path: Path,
        frames_dir: Path,
        *,
        original_sha256: str,
        params: dict | None = None,
    ) -> contract.SlideIndex:
        py = ensure_worker_ready()
        frames_dir.parent.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=".slides-work-", dir=frames_dir.parent))
        backup_dir: Path | None = None
        try:
            raw = _call_worker(
                py,
                ["scan", str(video_path), str(work_dir), json.dumps(params or {}, ensure_ascii=False)],
            )
            status = str(raw["status"])
            if status == "aborted_too_many_frames":
                return contract.SlideIndex(
                    version=contract.SCHEMA_VERSION,
                    status="aborted_too_many_frames",
                    original_sha256=original_sha256,
                    duration_sec=float(raw["duration_sec"]),
                    params=dict(raw.get("params", {})),
                    frames=(),
                )
            # 원자적 frames_dir 교체
            if frames_dir.exists():
                backup_dir = frames_dir.parent / f".slides-old-{work_dir.name}"
                frames_dir.rename(backup_dir)
            work_dir.rename(frames_dir)
            if backup_dir and backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)

            rel_dir = paths.relative(frames_dir)
            candidates = tuple(
                contract.SlideCandidate(
                    frame_id=str(f["frame_id"]),
                    slide_index=int(f["slide_index"]),
                    original_sec=float(f["original_sec"]),
                    role=str(f["role"]),
                    change_score=float(f["change_score"]),
                    dhash=str(f["dhash"]),
                    file=f"{rel_dir}/{f['frame_id']}.jpg",
                )
                for f in raw.get("frames", [])
            )
            index = contract.SlideIndex(
                version=contract.SCHEMA_VERSION,
                status="ok",
                original_sha256=original_sha256,
                duration_sec=float(raw["duration_sec"]),
                params=dict(raw.get("params", {})),
                frames=candidates,
            )
            return contract.validate_slide_index(index.to_dict())
        except BaseException:
            if backup_dir and backup_dir.exists() and not frames_dir.exists():
                try:
                    backup_dir.rename(frames_dir)
                except OSError:
                    pass
            raise
        finally:
            if work_dir.exists():
                shutil.rmtree(work_dir, ignore_errors=True)
