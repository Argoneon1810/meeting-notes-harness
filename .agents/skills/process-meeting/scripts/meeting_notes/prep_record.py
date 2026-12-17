"""전처리 기록: 원본 녹음 옆의 `<원본 이름>.prep.json`.

전처리본은 원본보다 짧아 이름과 길이로는 짝을 찾을 수 없다. 이 기록이 "이 원본은 이미 전처리했고,
그 결과는 이것들이다"를 말해 준다. 짝 찾기(`pairing`), 회의로 넣기(`intake`), 훑기(`scan`), 검사(`listen`)가 읽는다.

한 원본에 용도마다(`external`, `agent`, 자르지 않은 것은 `external:full`처럼) 한 번씩 돌 수 있고,
돌 때마다 `runs[용도]`에 판정·잘린 조각·조각 표·검사 결과가 남는다.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from meeting_notes.files import load_json, save_json

SUFFIX = ".prep.json"
TAG = ".prep"                  # 전처리본의 이름 꼬리: `<원본>.prep.mp3`, `<원본>.prep.cNN.opus`, `<원본>.prep-full.mp3`
FULL = "full"                  # 자르지 않고 다시 만든 것의 용도 꼬리
REMOVED = ".removed"           # 잘린 조각 모음: `<원본>.prep.removed-<구간 지문>.opus`
TARGETS = {"external": ".mp3", "agent": ".opus"}


def path_for(original: Path) -> Path:
    return original.with_name(original.stem + SUFFIX)


def cuts_id(cuts: list[tuple[float, float]]) -> str:
    """자른 구간의 지문(8자). 잘린 조각 모음의 이름에 넣어, 구간이 다르면 앞의 모음과 검사 결과를 물려받지 않게 한다."""
    text = ";".join(f"{a:.3f}-{b:.3f}" for a, b in cuts)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:8]


def is_removed_mix(path: Path) -> bool:
    """`<원본>.prep.removed-<지문>.opus`(잘린 조각 모음)인가."""
    return TAG in path.stem and (f"{REMOVED}-" in path.stem or path.stem.endswith(REMOVED))


def key(target: str, full: bool) -> str:
    return f"{target}:{FULL}" if full else target


def write(original: Path, record: dict, previous: dict | None) -> Path:
    """새로 쓰거나, 같은 원본의 기록(`previous`)에 다른 용도의 결과를 더한다."""
    path = path_for(original)
    if path.exists() and previous is None:
        raise FileExistsError(f"이미 있어 덮지 않았습니다: {path}")
    if previous:
        record = {**previous, **record, "outputs": previous["outputs"] + record["outputs"],
                  "targets": {**previous.get("targets", {}), **record["targets"]},
                  "runs": {**previous.get("runs", {}), **record.get("runs", {})}}
    save_json(path, record)
    return path


def set_audit(original: Path, audit: dict) -> list[str]:
    """잘린 조각이 있는 모든 용도에 검사 결과를 적는다. 적은 용도들을 돌려준다."""
    record = of_original(original)
    if record is None:
        raise ValueError(f"이 원본의 전처리 기록이 없습니다: {original.name}")
    done = []
    for name, run in record.get("runs", {}).items():
        if run.get("removed"):
            run["audit"] = audit
            done.append(name)
    save_json(path_for(original), record)
    return done


def of_original(original: Path) -> dict | None:
    """이 원본을 전처리한 기록. 이름과 크기가 같아야 한다(큰 녹음의 지문을 훑기마다 재지 않으려고)."""
    record = load_json(path_for(original), None)
    if record and record.get("original") == original.name and record.get("original_size") == original.stat().st_size:
        return record
    return None


def of_output(output: Path) -> dict | None:
    """이 파일이 전처리본이면 그 기록. 같은 폴더의 기록에서 찾는다."""
    for path in output.parent.glob(f"*{SUFFIX}"):
        record = load_json(path, None)
        if record and output.name in record.get("outputs", []):
            return record
    return None


def run_of(record: dict, output_name: str) -> dict:
    """그 전처리본을 만든 한 번의 기록. 옛 기록(용도별 기록이 없던 때)은 기록 전체를 돌려준다."""
    for name, files in record.get("targets", {}).items():
        if output_name in files and name in record.get("runs", {}):
            return record["runs"][name]
    return record


def pending_audits(record: dict) -> list[str]:
    """잘린 조각이 있는데 아직 듣는 모델이 검사하지 않은 용도들."""
    return [k for k, r in record.get("runs", {}).items() if r.get("removed") and not r.get("audit")]


def lut1_of(record: dict, run_key: str) -> dict | None:
    """전처리 기록의 `runs[run_key]["lut1"]` 1단계 오프셋 LUT 딕셔너리."""
    run = record.get("runs", {}).get(run_key)
    if isinstance(run, dict) and isinstance(run.get("lut1"), dict):
        return run["lut1"]
    return None
