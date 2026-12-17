"""회의 하나의 상태(meeting.json). 단계와 출처의 기준은 이 파일이고, 마크다운의 머리는 여기서 맞춘다."""
from __future__ import annotations

import re
from pathlib import Path

from meeting_notes import frontmatter, types
from meeting_notes.files import load_json, save_json
from meeting_notes.paths import SERIES, meeting_dirs

STATUSES = ["needs-transcript", "needs-speakers", "needs-summary", "ready", "done"]
RENAMED = {"needs-review": "ready"}             # 옛 이름. 문서만 읽는 쪽이 쓰지 말라는 뜻으로 읽어 바꿈
_READ = "이 폴더의 주인과, 주인이 시킨 에이전트는 읽고 참고해도 됨"
_DOUBT = "받아쓴 글을 확신할 수 없는 곳은 같은 폴더의 review.md에 있음"
USE = {"ready": f"{_READ}. 주인이 모두 대조한 것은 아님. {_DOUBT}",
       "done": f"{_READ}. 주인이 확인함. {_DOUBT}"}
NOT_YET = "아직 만드는 중"
ORIGINS = ["external", "agent"]
DOCUMENTS = {"transcript": "transcript.md", "minutes": "minutes.md", "timeline": "timeline.md",
             "review": "review.md", "reference": "reference.md"}
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def meeting_dir(series: str, meeting_id: str) -> Path:
    return SERIES / series / "meetings" / meeting_id


def load(folder: Path) -> dict:
    data = load_json(folder / "meeting.json", {})
    if data.get("status") in RENAMED:
        data["status"] = RENAMED[data["status"]]
    return data


def save(folder: Path, data: dict) -> None:
    save_json(folder / "meeting.json", data)


def series_names() -> list[str]:
    return sorted(p.name for p in SERIES.iterdir() if p.is_dir()) if SERIES.exists() else []


def full_name(folder: Path) -> str:
    """`시리즈/회의`. 시리즈가 다르면 회의 이름이 같을 수 있어, 사람에게 보일 때 이것을 쓴다."""
    return f"{folder.parents[1].name}/{folder.name}"


def find(meeting: str) -> Path:
    """`회의` 또는 `시리즈/회의`. 이름만으로 하나가 되지 않으면 후보를 보이고 멈춘다."""
    series, _, name = meeting.replace("\\", "/").rpartition("/")
    found = [d for d in meeting_dirs() if d.name == name and (d / "meeting.json").exists()
             and (not series or d.parents[1].name == series)]
    if not found:
        raise ValueError(f"없는 회의입니다: {meeting}")
    if len(found) > 1:
        raise ValueError("같은 이름의 회의가 여럿입니다. 시리즈를 붙입니다: " + ", ".join(map(full_name, found)))
    return found[0]


def create(series: str, name: str, date: str, title: str, origin: str, duration: str,
           recording: str = types.DEFAULT) -> Path:
    types.of({"type": recording})
    for label, value in (("시리즈", series), ("이름", name)):
        if not SLUG.match(value):
            raise ValueError(f"{label}은 영문 소문자·숫자·하이픈으로 씁니다: {value}")
    if not DATE.match(date):
        raise ValueError(f"날짜는 YYYY-MM-DD로 씁니다: {date}")
    if origin not in ORIGINS:
        raise ValueError(f"출처는 {ORIGINS} 가운데 하나입니다: {origin}")
    folder = meeting_dir(series, f"{date}-{name}")
    if folder.exists():
        raise FileExistsError(f"이미 있는 회의입니다: {folder.name}")
    folder.mkdir(parents=True)
    save(folder, {"id": folder.name, "series": series, "type": recording, "title": title, "date": date,
                  "duration": duration, "origin": origin, "status": "needs-transcript", "speakers": [], "topics": [],
                  "sources": [], "audio": []})
    return folder


def move(folder: Path, series: str, name: str | None = None) -> Path:
    """회의 폴더를 다른 시리즈나 다른 이름으로 옮기고 meeting.json과 문서의 머리를 맞춘다.
    `name`은 날짜를 뺀 이름이다(`create`와 같다). 옮길 자리에 무엇이 있으면 멈춘다."""
    m = load(folder)
    if not SLUG.match(series):
        raise ValueError(f"시리즈는 영문 소문자·숫자·하이픈으로 씁니다: {series}")
    if name is not None and not SLUG.match(name):
        raise ValueError(f"이름은 영문 소문자·숫자·하이픈으로 씁니다: {name}")
    new_id = f"{m['date']}-{name}" if name else folder.name
    target = meeting_dir(series, new_id)
    if target.resolve() == folder.resolve():
        raise ValueError(f"옮길 곳이 지금 자리와 같습니다: {full_name(folder)}")
    if target.exists():
        raise FileExistsError(f"옮길 자리에 이미 있습니다: {series}/{new_id}")
    target.parent.mkdir(parents=True, exist_ok=True)
    folder.rename(target)
    m["id"], m["series"] = new_id, series
    save(target, m)
    sync(target)
    return target


def fields(folder: Path, kind: str) -> dict:
    """그 회의의 문서 하나에 들어갈 머리. 종류 칸이 생기기 전의 회의에는 그 칸을 넣지 않는다."""
    m = load(folder)
    recording = {"type": m["type"]} if m.get("type") else {}
    first = (m.get("sources") or m.get("audio") or [{}])[0]
    people = m.get("speakers") or []
    return {"id": m.get("id", folder.name), "series": m.get("series", folder.parents[1].name), "kind": kind,
            "origin": m.get("origin", ""), "title": m.get("title", ""), "date": m.get("date", ""),
            "duration": m.get("duration", ""),
            "speakers_confirmed": bool(people) and all(p.get("confirmed") for p in people),
            "status": m.get("status", ""), "use": USE.get(m.get("status", ""), NOT_YET),
            "topics": [t["term"] for t in m.get("topics", [])],
            "source_hash": first.get("sha256", ""), **recording}


def sync(folder: Path) -> None:
    """있는 문서들의 머리를 meeting.json에 맞춘다."""
    for kind, name in DOCUMENTS.items():
        path = folder / name
        if path.exists() and frontmatter.state(path) == "ok":
            now, want = frontmatter.read(path), fields(folder, kind)
            changed = {k: v for k, v in want.items() if now.get(k) != v}
            if changed:
                frontmatter.update(path, changed)


def set_status(folder: Path, status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"모르는 단계입니다: {status}")
    m = load(folder)
    m["status"] = status
    save(folder, m)
    sync(folder)


def known_hashes() -> dict[str, str]:
    """이미 회의로 들어온 원본의 지문 → 회의 이름."""
    out = {}
    for d in meeting_dirs():
        m = load(d)
        for s in m.get("sources", []) + m.get("audio", []):
            for key in ("sha256", "original_sha256"):
                if s.get(key):
                    out[s[key]] = full_name(d)
    return out
