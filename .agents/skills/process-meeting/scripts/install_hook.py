"""프로젝트의 `.agents/hooks.json`에 이 스킬의 세션 시작 훅을 적는다. 폴더를 옮기면 다시 돌린다.

다른 훅 항목과 전역 설정은 건드리지 않는다.
"""
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from meeting_notes.paths import ROOT  # noqa: E402

NAME = "meeting-notes-session-start"


def main() -> None:
    path = ROOT / ".agents" / "hooks.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    script = (Path(__file__).resolve().parent / "session_start.py").as_posix()
    data[NAME] = {"enabled": True, "SessionStart": [
        {"type": "command", "command": f'python -X utf8 "{script}"', "timeout": 60}]}
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"적음: {path}")


if __name__ == "__main__":
    sys.exit(main())
