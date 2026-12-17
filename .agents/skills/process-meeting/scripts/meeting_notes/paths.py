"""폴더 자리. 이 스킬이 놓인 `.agents`의 윗폴더를 프로젝트로 본다. 경로를 박아 두지 않는다.

worktree 작업 자리에서 회의를 처리하더라도 `inbox/`·`processing/`·`.venv`는
공통 git 저장소 루트(`COMMON_ROOT`)를 기준으로 일관되게 해석한다.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


def _project() -> Path:
    if given := os.environ.get("MEETING_NOTES_ROOT"):
        return Path(given)
    for p in Path(__file__).resolve().parents:
        if p.name == ".agents":
            return p.parent
    raise RuntimeError("이 스킬은 프로젝트의 .agents/skills 안에 있어야 합니다.")


def _common_root(root: Path) -> Path:
    """`MEETING_NOTES_ROOT`가 지정되면 git을 부르지 않고 그대로 쓰고, 아니면 공통 git 저장소 루트를 구한다."""
    if os.environ.get("MEETING_NOTES_ROOT"):
        return root
    try:
        p = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=root,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=5,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return root
    if p.returncode != 0 or not p.stdout.strip():
        return root
    git_common = Path(p.stdout.strip())
    if not git_common.is_absolute():
        git_common = (root / git_common).resolve()
    else:
        git_common = git_common.resolve()
    return git_common.parent


ROOT = _project()
COMMON_ROOT = _common_root(ROOT)
INBOX = COMMON_ROOT / "inbox"
PROCESSING = COMMON_ROOT / "processing"
SERIES = ROOT / "series"
AUDIO_SUFFIXES = {
    ".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".amr",
    ".mp4", ".mkv", ".mov", ".webm", ".avi",
}
OPUS = ".opus"


def meeting_dirs() -> list[Path]:
    return sorted(p for p in SERIES.glob("*/meetings/*") if p.is_dir())


def inside(path: Path) -> Path:
    """프로젝트(`ROOT`) 또는 공통 루트 `inbox/`·`processing/` 밖의 자리를 거절한다."""
    if path.is_absolute():
        full = path.resolve()
    else:
        base = COMMON_ROOT if path.parts and path.parts[0] in ("inbox", "processing") else ROOT
        full = (base / path).resolve()
    allowed = (ROOT.resolve(), INBOX.resolve(), PROCESSING.resolve())
    if not any(full.is_relative_to(anchor) for anchor in allowed):
        raise ValueError(f"프로젝트 밖의 자리입니다: {full}")
    return full


def relative(path: Path) -> str:
    full = path.resolve()
    try:
        return full.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        if full.is_relative_to(INBOX.resolve()) or full.is_relative_to(PROCESSING.resolve()):
            return full.relative_to(COMMON_ROOT.resolve()).as_posix()
        raise


def venv_python(env_vars: tuple[str, ...] = ("MEETING_VIDEO_PYTHON", "MEETING_VAD_PYTHON")) -> Path | None:
    """프로젝트 `.venv` 파이썬을 찾는다. 환경 변수가 명시 설정됐으면 무효 경로여도 조용히 폴백하지 않는다."""
    for var in env_vars:
        if given := os.environ.get(var):
            p = Path(given)
            return p if p.is_file() else None
    for anchor in (ROOT, COMMON_ROOT):
        for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
            candidate = anchor / rel
            if candidate.is_file():
                return candidate
    return None
