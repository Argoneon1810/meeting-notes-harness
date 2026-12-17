"""회의록 명령. `python -X utf8 scripts/meeting.py <명령> --help`"""
import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8")

from commands import decide, intake, learn, listen, move, prep, process, speech, video  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="meeting.py", description="회의록 처리")
    sub = parser.add_subparsers(dest="command", required=True)
    for module in (intake, prep, listen, process, move, learn, speech, decide, video):
        module.register(sub)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, OSError, RuntimeError) as e:
        print(f"멈춤: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
