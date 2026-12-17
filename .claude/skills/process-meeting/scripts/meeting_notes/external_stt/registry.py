"""사용자 정의 외부 STT 파서 레지스트리.

저장소 밖 기기 로컬 설정(`MEETING_NOTES_IMPORTERS` 또는
`~/.config/meeting-notes-harness/importers.json`)에서만 커스텀 외부 파서를 읽는다.
저장소 내부 경로는 기기 경로·비공개 어댑터 커밋 유출을 막기 위해 거부한다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from meeting_notes.external_stt.contract import ExternalDocument, ExternalSttError, parse_importer_json
from meeting_notes.external_stt.default_parser import DefaultTextImporter
from meeting_notes.files import read_text
from meeting_notes.paths import ROOT

ENV_CONFIG = "MEETING_NOTES_IMPORTERS"
DEFAULT_CONFIG = Path.home() / ".config" / "meeting-notes-harness" / "importers.json"
DEFAULT_TIMEOUT = 30
MIN_TIMEOUT = 1
MAX_TIMEOUT = 120
BLOCKED_WIN_SUFFIXES = {".bat", ".cmd"}


@dataclass(frozen=True)
class ImporterSpec:
    id: str
    command: str
    args: tuple[str, ...]
    extensions: tuple[str, ...]
    priority: str               # "prepend" | "append"
    timeout_seconds: int


@dataclass(frozen=True)
class RegistryStatus:
    config_path: Path
    source: str                 # "env" | "default"
    exists: bool
    rejected_reason: str
    importers: tuple[ImporterSpec, ...]


def _is_inside_repo(path: Path) -> bool:
    try:
        path.resolve().relative_to(ROOT.resolve())
        return True
    except ValueError:
        return False


def config_location() -> tuple[Path, str]:
    raw = os.environ.get(ENV_CONFIG, "").strip()
    if raw:
        return Path(raw).expanduser(), "env"
    return DEFAULT_CONFIG, "default"


def _validate_command(cmd: str) -> None:
    if not cmd or not cmd.strip():
        raise ExternalSttError("command가 비어 있습니다.")
    if Path(cmd).suffix.lower() in BLOCKED_WIN_SUFFIXES:
        raise ExternalSttError(f"Windows 배치 파일({cmd})은 명령 주입 위험으로 차단됩니다.")
    resolved = shutil.which(cmd)
    if resolved and Path(resolved).suffix.lower() in BLOCKED_WIN_SUFFIXES:
        raise ExternalSttError(f"PATH에서 탐색된 배치 파일({resolved})은 차단됩니다.")


def _parse_specs(data: object) -> tuple[ImporterSpec, ...]:
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ExternalSttError("importers.json은 {\"version\": 1, \"importers\": [...]} 형식이어야 합니다.")
    items = data.get("importers")
    if not isinstance(items, list):
        raise ExternalSttError("importers 필드는 배열이어야 합니다.")
    specs: list[ImporterSpec] = []
    seen: set[str] = set()
    for i, row in enumerate(items):
        if not isinstance(row, dict):
            raise ExternalSttError(f"importers[{i}]가 객체가 아닙니다.")
        imp_id = str(row.get("id") or "").strip()
        if not imp_id or imp_id in seen:
            raise ExternalSttError(f"importers[{i}].id가 비었거나 중복입니다: {imp_id!r}")
        seen.add(imp_id)
        cmd = str(row.get("command") or "").strip()
        _validate_command(cmd)
        raw_args = row.get("args") or []
        if not isinstance(raw_args, list) or not all(isinstance(x, str) for x in raw_args):
            raise ExternalSttError(f"importers[{i}].args는 문자열 배열이어야 합니다.")
        raw_exts = row.get("extensions") or [".txt"]
        if not isinstance(raw_exts, list) or not raw_exts or not all(isinstance(e, str) and e.startswith(".") for e in raw_exts):
            raise ExternalSttError(f"importers[{i}].extensions는 점(.)으로 시작하는 확장자 배열이어야 합니다.")
        priority = str(row.get("priority") or "prepend").strip()
        if priority not in ("prepend", "append"):
            raise ExternalSttError(f"importers[{i}].priority는 'prepend' 또는 'append'여야 합니다: {priority!r}")
        timeout = int(row.get("timeout_seconds") or DEFAULT_TIMEOUT)
        if not (MIN_TIMEOUT <= timeout <= MAX_TIMEOUT):
            raise ExternalSttError(f"importers[{i}].timeout_seconds는 {MIN_TIMEOUT}~{MAX_TIMEOUT} 범위여야 합니다.")
        specs.append(ImporterSpec(
            id=imp_id,
            command=cmd,
            args=tuple(raw_args),
            extensions=tuple(e.lower() for e in raw_exts),
            priority=priority,
            timeout_seconds=timeout,
        ))
    return tuple(specs)


def inspect_registry() -> RegistryStatus:
    """현재 기기의 외부 STT 설정 파일과 등록 어댑터를 읽기 전용으로 점검한다."""
    cfg, src = config_location()
    if _is_inside_repo(cfg):
        return RegistryStatus(
            config_path=cfg,
            source=src,
            exists=cfg.exists(),
            rejected_reason="저장소 내부 경로는 기기 설정 커밋 유출을 막기 위해 읽지 않습니다.",
            importers=(),
        )
    if not cfg.is_file():
        return RegistryStatus(config_path=cfg, source=src, exists=False, rejected_reason="", importers=())
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        specs = _parse_specs(data)
    except (OSError, json.JSONDecodeError, ValueError, ExternalSttError) as e:
        return RegistryStatus(config_path=cfg, source=src, exists=True, rejected_reason=str(e), importers=())
    return RegistryStatus(config_path=cfg, source=src, exists=True, rejected_reason="", importers=specs)


def _run_importer(spec: ImporterSpec, path: Path) -> ExternalDocument | None:
    _validate_command(spec.command)
    argv = [spec.command] + [
        arg.replace("{file}", str(path.resolve())).replace("{name}", path.name)
        for arg in spec.args
    ]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=spec.timeout_seconds,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ExternalSttError(f"외부 STT 파서 '{spec.id}' 실행 실패: {e}") from e
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()[-200:]
        raise ExternalSttError(f"외부 STT 파서 '{spec.id}' 종료 코드 {proc.returncode}: {err}")
    out = proc.stdout.decode("utf-8", "replace").strip()
    if not out:
        return None
    try:
        payload = json.loads(out)
    except json.JSONDecodeError as e:
        raise ExternalSttError(f"외부 STT 파서 '{spec.id}'가 유효한 JSON을 출력하지 않았습니다: {e}") from e
    return parse_importer_json(payload)


def read_external_text(path: Path) -> ExternalDocument | None:
    """`prepend` 커스텀 어댑터 → 내장 중립 파서 → `append` 커스텀 어댑터 순으로 해석한다."""
    status = inspect_registry()
    ext = path.suffix.lower()
    matching = [s for s in status.importers if ext in s.extensions]

    for spec in (s for s in matching if s.priority == "prepend"):
        try:
            doc = _run_importer(spec, path)
        except ExternalSttError:
            continue
        if doc is not None:
            return doc

    try:
        text = read_text(path)
    except (OSError, UnicodeDecodeError):
        text = None
    if text is not None:
        if doc := DefaultTextImporter().parse(text, path.name):
            return doc

    for spec in (s for s in matching if s.priority == "append"):
        try:
            doc = _run_importer(spec, path)
        except ExternalSttError:
            continue
        if doc is not None:
            return doc

    return None
