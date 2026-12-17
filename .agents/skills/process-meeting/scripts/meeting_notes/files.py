"""파일을 안전하게 쓰고 지문을 낸다."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path


TRIES = 6                                      # 다른 프로그램이 잠깐 열고 있으면 윈도우가 바꿔치기를 거절한다


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def write_bytes(path: Path, data: bytes) -> None:
    """다 쓴 다음에만 바꿔치기해, 도중에 죽어도 원래 파일이 남게 한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    for attempt in range(TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == TRIES - 1:
                raise
            time.sleep(0.05 * 2 ** attempt)


def write_text(path: Path, text: str) -> None:
    write_bytes(path, text.encode("utf-8"))


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path: Path, data) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def move_new(src: Path, dst: Path) -> None:
    """이미 있는 파일 위로는 옮기지 않는다."""
    if dst.exists():
        raise FileExistsError(f"이미 있어 옮기지 않았습니다: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.rename(src, dst)
