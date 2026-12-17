"""마크다운 머리(프론트매터)를 읽고, 없을 때만 넣고, 정한 칸만 고친다. 본문은 바이트까지 그대로 둔다."""
from __future__ import annotations

import re
from pathlib import Path

from meeting_notes.files import write_bytes

BOM = b"\xef\xbb\xbf"
KEYS = ["id", "series", "kind", "origin", "title", "date", "duration",
        "speakers_confirmed", "status", "topics", "source_hash"]
KEY_LINE = re.compile(r"^([A-Za-z_][\w-]*):(?:\s(.*))?$")


def split(data: bytes) -> tuple[str, list[str], bytes]:
    """('missing' | 'ok' | 'broken', 머리의 줄, 본문)."""
    raw = data[len(BOM):] if data.startswith(BOM) else data
    lines = raw.split(b"\n")
    if not lines or lines[0].rstrip() != b"---":
        return "missing", [], raw
    for i in range(1, len(lines)):
        if lines[i].rstrip() == b"---":
            try:
                head = [l.rstrip(b"\r").decode("utf-8") for l in lines[1:i]]
            except UnicodeDecodeError:
                return "broken", [], raw
            body = b"\n".join(lines[i + 1:])
            ok = any(KEY_LINE.match(l) for l in head) and all(
                not l.strip() or l.lstrip().startswith("#") or l.startswith((" ", "\t", "-")) or KEY_LINE.match(l)
                for l in head)
            return ("ok" if ok else "broken"), head, body
    return "broken", [], raw


def state(path: Path) -> str:
    return split(path.read_bytes())[0]


def _plain(value: str):
    v = value.strip()
    if v.startswith("[") and v.endswith("]"):
        return [_plain(x) for x in re.findall(r'"(?:[^"\\]|\\.)*"|[^,\s][^,]*', v[1:-1])]
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return {"true": True, "false": False}.get(v, v)


def read(path: Path) -> dict:
    status, head, _ = split(path.read_bytes())
    if status != "ok":
        return {}
    return {m[1]: _plain(m[2] or "") for l in head if (m := KEY_LINE.match(l))}


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dump(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_quote(str(v)) for v in value) + "]"
    return _quote(str(value)) if str(value) else '""'


def render(fields: dict) -> str:
    keys = KEYS + [k for k in fields if k not in KEYS]
    default = {"topics": [], "speakers_confirmed": False}
    return "---\n" + "".join(f"{k}: {_dump(fields.get(k, default.get(k, '')))}\n" for k in keys) + "---\n"


def insert(path: Path, fields: dict) -> bool:
    """머리가 없을 때만 넣는다. 넣었으면 True."""
    data = path.read_bytes()
    status, _, body = split(data)
    if status != "missing":
        return False
    head = render(fields)
    if b"\r\n" in body:
        head = head.replace("\n", "\r\n")
    new = head.encode("utf-8") + body
    if split(new)[2] != body:
        raise RuntimeError(f"본문이 바뀔 수 있어 쓰지 않았습니다: {path}")
    write_bytes(path, new)
    return True


def update(path: Path, changes: dict) -> None:
    """정한 칸만 고친다. 모르는 칸과 본문은 그대로 둔다."""
    data = path.read_bytes()
    status, head, body = split(data)
    if status != "ok":
        raise ValueError(f"머리가 {status}이라 고치지 않았습니다: {path}")
    out, left = [], dict(changes)
    for line in head:
        m = KEY_LINE.match(line)
        out.append(f"{m[1]}: {_dump(left.pop(m[1]))}" if m and m[1] in left else line)
    out += [f"{k}: {_dump(v)}" for k, v in left.items()]
    crlf = data.split(b"\n", 1)[0].endswith(b"\r")
    text = "\n".join(["---", *out, "---"]) + "\n"
    write_bytes(path, (text.replace("\n", "\r\n") if crlf else text).encode("utf-8") + body)


def replace_body(path: Path, text: str) -> None:
    """머리는 그대로 두고 본문을 바꾼다."""
    data = path.read_bytes()
    status, _, body = split(data)
    if status != "ok":
        raise ValueError(f"머리가 {status}이라 고치지 않았습니다: {path}")
    write_bytes(path, data[:len(data) - len(body)] + text.encode("utf-8"))


def body_text(path: Path) -> str:
    return split(path.read_bytes())[2].decode("utf-8").replace("\r\n", "\n")
