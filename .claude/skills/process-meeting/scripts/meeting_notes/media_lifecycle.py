"""영상·음성 통일 원본 미디어 생명주기 어댑터(표준 라이브러리 전용 + `.venv` `send2trash` 서브프로세스).

- 편입 시 공통 루트 `inbox/` → `processing/{시리즈}__{회의}/`로 단일 이동(부분 실패 원복)
- `M move` 시 처리 폴더 이름 동반 변경 및 `meeting.json` 경로 갱신
- 휴지통 복원 감지(`is_restored`, 읽기 전용) 및 `trashed → active` 단일 상태 갱신(`sync_if_restored`)
- 사용자 허락 시 `.venv` `send2trash` 서브프로세스로 폴더 전체 OS 휴지통 이동(영구 삭제 폴백 절대 금지)
"""
from __future__ import annotations

import subprocess
from datetime import datetime
from pathlib import Path

from meeting_notes import paths, prep_record, store
from meeting_notes.files import load_json, move_new, save_json

TRASH_TIMEOUT_SEC = 120
INSTALL_HINT = ".venv/Scripts/python.exe -m pip install send2trash"


class MediaLifecycleError(RuntimeError):
    """원본 미디어 보관·휴지통 정리 과정에서 사용자 조치가 필요한 오류."""


def processing_dir_name(series: str, meeting_id: str) -> str:
    return f"{series}__{meeting_id}"


def processing_dir(series: str, meeting_id: str) -> Path:
    return paths.PROCESSING / processing_dir_name(series, meeting_id)


def format_bytes(size: int) -> str:
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{int(value)}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024.0
    return f"{size}B"


def dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def collect_prep_intermediates(original: Path, *, exclude_names: set[str] | None = None) -> list[Path]:
    """같은 원본에 속한 미편입 출력(`.opus`·`.md`)이 `INBOX`에 남지 않을 때만 전처리 중간물을 함께 모은다."""
    exclude = exclude_names or set()
    rec = prep_record.of_original(original)
    if not rec:
        return []
    inbox = original.parent
    # 다른 용도로 아직 inbox에 남아 있는 미편입 전처리 출력 확인
    for out_name in rec.get("outputs", []):
        if out_name in exclude:
            continue
        p = inbox / out_name
        if p.suffix.lower() == paths.OPUS and p.exists():
            return []
        if p.suffix.lower() == ".mp3":
            # mp3에 대응하는 미편입 md가 아직 inbox에 있으면 중간물을 남겨 둔다
            for md in inbox.glob("*.md"):
                if md.name not in exclude and md.stem == p.stem:
                    return []

    items: list[Path] = []
    rec_path = prep_record.path_for(original)
    if rec_path.is_file() and rec_path.name not in exclude:
        items.append(rec_path)
    for run in rec.get("runs", {}).values():
        rem = (run.get("removed") or {}).get("file")
        if rem and rem not in exclude:
            rem_path = inbox / rem
            if rem_path.is_file() and rem_path not in items:
                items.append(rem_path)
    for out_name in rec.get("outputs", []):
        if out_name in exclude:
            continue
        p = inbox / out_name
        if p.suffix.lower() == ".mp3" and p.is_file() and p not in items:
            items.append(p)
    return items


def move_to_processing(files: list[Path], target_dir: Path) -> list[tuple[Path, Path]]:
    """파일들을 `target_dir`로 옮기고 실패 시 선행 이동 파일을 모두 원래 자리로 되돌린다."""
    existed = target_dir.exists()
    moved: list[tuple[Path, Path]] = []
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        for src in files:
            if not src.exists():
                continue
            dst = target_dir / src.name
            move_new(src, dst)
            moved.append((src, dst))
    except BaseException:
        rollback_moves(moved, [] if existed else [target_dir])
        raise
    return moved


def rollback_moves(
    moved: list[tuple[Path, Path]],
    cleanup_dirs: list[Path] | None = None,
) -> list[tuple[Path, Path, str]]:
    """이동 목록 `(src, dst)`를 역순으로 원복하고 비어 있는 임시 폴더를 정리한다.

    원복에 실패한 항목은 조용히 버리지 않고 `[(src, dst, err), ...]`로 돌려준다.
    """
    failed: list[tuple[Path, Path, str]] = []
    for src, dst in reversed(moved):
        if dst.exists() and not src.exists():
            try:
                src.parent.mkdir(parents=True, exist_ok=True)
                dst.rename(src)
            except OSError as e:
                failed.append((src, dst, str(e)))
    for d in cleanup_dirs or []:
        try:
            if d.exists() and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass
    return failed


def find_existing_processing_owner(original_sha256: str) -> str | None:
    """이미 다른 회의의 `processing/`에 활성 보관 중인 동일 원본이 있으면 `시리즈/회의`를 돌려준다."""
    if not original_sha256:
        return None
    for d in paths.meeting_dirs():
        m = store.load(d)
        med = m.get("media")
        if not isinstance(med, dict):
            continue
        if med.get("original_sha256") != original_sha256:
            continue
        if med.get("state") != "trashed" or is_restored(m):
            return store.full_name(d)
    return None


def rename_processing_dir(folder: Path, old_series: str, old_id: str, new_series: str, new_id: str) -> bool:
    """회의 이동(`M move`)에 맞춰 `processing/` 폴더명과 `meeting.json`·`slides.raw.json` 경로를 갱신한다."""
    m = store.load(folder)
    med = m.get("media")
    if not isinstance(med, dict):
        return False
    old_name = processing_dir_name(old_series, old_id)
    new_name = processing_dir_name(new_series, new_id)
    if old_name == new_name:
        return False
    old_dir = paths.PROCESSING / old_name
    new_dir = paths.PROCESSING / new_name
    # 이미 휴지통으로 이동되어 디스크에 없는 경우, OS 휴지통 복원 경로(옛 이름)와 일치를 유지한다
    if med.get("state") == "trashed" and not old_dir.exists():
        return False
    renamed = False
    if old_dir.exists():
        if new_dir.exists():
            raise MediaLifecycleError(f"대상 처리 폴더가 이미 있습니다: processing/{new_name}")
        old_dir.rename(new_dir)
        renamed = True

    try:
        med["processing_dir"] = f"processing/{new_name}"
        if isinstance(m.get("video"), dict) and m["video"].get("original_name"):
            m["video"]["media_path"] = f"processing/{new_name}/{m['video']['original_name']}"
        store.save(folder, m)
    except BaseException:
        if renamed and new_dir.exists() and not old_dir.exists():
            try:
                new_dir.rename(old_dir)
            except OSError:
                pass
        raise

    raw_path = folder / "video" / "slides.raw.json"
    if raw_path.is_file():
        raw = load_json(raw_path, None)
        if isinstance(raw, dict) and isinstance(raw.get("frames"), list):
            old_prefix = f"processing/{old_name}/"
            new_prefix = f"processing/{new_name}/"
            changed = False
            for f in raw["frames"]:
                fp = str(f.get("file", ""))
                if fp.startswith(old_prefix):
                    f["file"] = new_prefix + fp[len(old_prefix):]
                    changed = True
            if changed:
                save_json(raw_path, raw)
    return True


def is_restored(m: dict) -> bool:
    """읽기 전용 복원 감지: `media.state == 'trashed'`인데 원래 경로에 원본 파일이 돌아왔는가."""
    med = m.get("media")
    if not isinstance(med, dict) or med.get("state") != "trashed":
        return False
    pdir = str(med.get("processing_dir") or "")
    oname = str(med.get("original_name") or "")
    if not pdir or not oname:
        return False
    return (paths.COMMON_ROOT / pdir / oname).is_file()


def sync_if_restored(folder: Path, m: dict | None = None) -> bool:
    """`trashed → active` 상태 갱신의 단일 소유자(`M frame`, `M media-purge`에서만 호출)."""
    data = m if m is not None else store.load(folder)
    if not is_restored(data):
        return False
    pdir = paths.COMMON_ROOT / str(data["media"]["processing_dir"])
    data["media"]["state"] = "active"
    data["media"]["size_bytes"] = dir_size(pdir)
    store.save(folder, data)
    return True


def _run_trash_subprocess(py: Path, target_dir: Path) -> subprocess.CompletedProcess:
    code = "import sys; from send2trash import send2trash; send2trash(sys.argv[1])"
    return subprocess.run(
        [str(py), "-X", "utf8", "-I", "-c", code, str(target_dir)],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=TRASH_TIMEOUT_SEC,
    )


def trash_dir(target_dir: Path) -> int:
    """`.venv` `send2trash` 서브프로세스로 `target_dir` 전체를 단일 항목으로 OS 휴지통에 보낸다.

    실패·미설치·폴더 잔존 시 영구 삭제(`rmtree`/`unlink`)로 절대 폴백하지 않고 `MediaLifecycleError`를 던진다.
    """
    if not target_dir.exists():
        raise MediaLifecycleError(f"휴지통으로 옮길 처리 폴더가 없습니다: {target_dir}")
    freed = dir_size(target_dir)
    py = paths.venv_python(("MEETING_VIDEO_PYTHON", "MEETING_VAD_PYTHON"))
    if py is None:
        raise MediaLifecycleError(
            f"휴지통 정리를 위한 .venv 파이썬을 찾지 못했습니다(영구 삭제하지 않음). 설치: {INSTALL_HINT}"
        )
    try:
        proc = _run_trash_subprocess(py, target_dir)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise MediaLifecycleError(f"OS 휴지통 서브프로세스 실행 실패(영구 삭제하지 않음): {e}") from e
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()[-300:]
        if "ModuleNotFoundError" in err and "send2trash" in err:
            raise MediaLifecycleError(
                f".venv에 send2trash가 설치되지 않았습니다(영구 삭제하지 않음). 설치: {INSTALL_HINT}"
            )
        raise MediaLifecycleError(
            f"OS 휴지통 이동 실패(종료 코드 {proc.returncode}, 영구 삭제하지 않음 — "
            f"휴지통 용량 초과·비활성 여부를 확인하세요): {err}"
        )
    if target_dir.exists():
        raise MediaLifecycleError(
            f"send2trash 실행 후에도 폴더가 남아 있습니다(영구 삭제하지 않음): {target_dir}"
        )
    return freed


def purge_meeting(folder: Path) -> tuple[bool, str]:
    """회의 1건의 `processing/` 폴더를 OS 휴지통으로 보내고 `meeting.json["media"]`를 갱신한다."""
    m = store.load(folder)
    sync_if_restored(folder, m)
    m = store.load(folder)
    med = m.get("media")
    if not isinstance(med, dict):
        return False, f"건너뜀: {store.full_name(folder)}에는 processing/ 미디어 기록이 없습니다."
    if med.get("state") == "trashed":
        return False, f"이미 휴지통으로 이동됨: {store.full_name(folder)} ({med.get('trashed_at', '')})"
    pdir_rel = str(med["processing_dir"])
    target_dir = paths.COMMON_ROOT / pdir_rel
    freed = trash_dir(target_dir)
    med["state"] = "trashed"
    med["trashed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    med["freed_bytes"] = freed
    store.save(folder, m)
    return True, f"휴지통으로 이동: {pdir_rel}/ ({format_bytes(freed)} 회수 · 휴지통에서 복구 가능)"


def orphan_processing_dirs() -> list[Path]:
    """연결된 회의 폴더(`meeting.json["media"]["processing_dir"]`)가 없는 `processing/` 하위 폴더 목록."""
    if not paths.PROCESSING.exists():
        return []
    referenced: set[str] = set()
    for d in paths.meeting_dirs():
        m = store.load(d)
        med = m.get("media")
        if isinstance(med, dict) and med.get("processing_dir"):
            referenced.add(Path(str(med["processing_dir"])).name)
    return sorted(
        p for p in paths.PROCESSING.iterdir()
        if p.is_dir() and not p.name.startswith(".") and p.name not in referenced
    )
