"""범용 외부 STT 어댑터 계약·내장 파서·레지스트리 보안 경계 시험."""
from __future__ import annotations

import atexit
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent
if not os.environ.get("MEETING_NOTES_ROOT"):
    _WORK = Path(tempfile.mkdtemp(prefix="ext-stt-test-"))
    os.environ["MEETING_NOTES_ROOT"] = str(_WORK)
    atexit.register(shutil.rmtree, _WORK, True)

sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))

import meeting  # noqa: E402
from meeting_notes import external_stt, paths  # noqa: E402


def _run(*args: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        code = meeting.main(list(args))
    return code, buf.getvalue()


class ExternalSttTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ext-stt-case-"))
        (self.root / "inbox").mkdir()
        (self.root / "series").mkdir()
        self.ext_dir = Path(tempfile.mkdtemp(prefix="ext-stt-cfg-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.ext_dir, ignore_errors=True)
        self._old_root = paths.ROOT
        self._old_env = os.environ.get(external_stt.ENV_CONFIG)
        paths.ROOT = self.root
        paths.INBOX = self.root / "inbox"
        paths.SERIES = self.root / "series"
        external_stt.registry.ROOT = self.root

    def tearDown(self):
        paths.ROOT = self._old_root
        paths.INBOX = self._old_root / "inbox"
        paths.SERIES = self._old_root / "series"
        external_stt.registry.ROOT = self._old_root
        if self._old_env is None:
            os.environ.pop(external_stt.ENV_CONFIG, None)
        else:
            os.environ[external_stt.ENV_CONFIG] = self._old_env

    def test_default_parser_handles_bracket_and_block_and_rejects_plain_prose(self):
        parser = external_stt.DefaultTextImporter()
        bracket = "[00:00] 김철수: 안녕하세요\n[01:02:05] 이영희: 마무리합니다\n"
        doc = parser.parse(bracket, "weekly_2026-12-18.txt")
        self.assertIsNotNone(doc)
        self.assertEqual(doc.kind, "transcript")
        self.assertEqual(doc.date, "2026-12-18")
        self.assertEqual(doc.duration, 3725)
        self.assertEqual([t.speaker for t in doc.turns], ["김철수", "이영희"])

        block = "화자1 00:00\n첫 줄\n둘째 줄\n\n화자2 01:10\n답변\n"
        doc2 = parser.parse(block, "note_202612181000.txt")
        self.assertIsNotNone(doc2)
        self.assertEqual(doc2.date, "2026-12-18")
        self.assertEqual(doc2.turns[0].text, "첫 줄 둘째 줄")

        self.assertIsNone(parser.parse("그냥 일반 메모입니다.\n타임스탬프가 없습니다.\n", "plain.txt"))

    def test_custom_cli_importer_outside_repo_parses_custom_format(self):
        script = self.ext_dir / "custom_parser.py"
        script.write_text(
            "import json, sys\n"
            "text = open(sys.argv[1], encoding='utf-8').read()\n"
            "if not text.startswith('CUSTOM_FMT:'):\n"
            "    print('null')\n"
            "    sys.exit(0)\n"
            "print(json.dumps({\n"
            "    'kind': 'transcript', 'title': '커스텀회의', 'date': '2026-12-18',\n"
            "    'duration': 90, 'speakers': ['가람'],\n"
            "    'turns': [{'seconds': 0, 'speaker': '가람', 'text': '테스트 성공'}]\n"
            "}, ensure_ascii=False))\n",
            encoding="utf-8",
        )
        cfg = self.ext_dir / "importers.json"
        cfg.write_text(json.dumps({
            "version": 1,
            "importers": [{
                "id": "custom-stt",
                "command": sys.executable,
                "args": ["-X", "utf8", str(script), "{file}"],
                "extensions": [".txt"],
                "priority": "prepend",
                "timeout_seconds": 15,
            }],
        }, ensure_ascii=False), encoding="utf-8")
        os.environ[external_stt.ENV_CONFIG] = str(cfg)

        txt = self.root / "inbox" / "sample.txt"
        txt.write_text("CUSTOM_FMT: raw payload\n", encoding="utf-8")
        doc = external_stt.read_external_text(txt)
        self.assertIsNotNone(doc)
        self.assertEqual(doc.title, "커스텀회의")
        self.assertEqual(doc.turns[0].text, "테스트 성공")

        code, out = _run("importers")
        self.assertEqual(code, 0, out)
        self.assertIn("custom-stt", out)

    def test_config_inside_repo_is_rejected_and_bat_command_is_blocked(self):
        inside_cfg = self.root / "importers.json"
        inside_cfg.write_text('{"version": 1, "importers": []}', encoding="utf-8")
        os.environ[external_stt.ENV_CONFIG] = str(inside_cfg)
        st = external_stt.inspect_registry()
        self.assertTrue(st.rejected_reason)
        self.assertEqual(st.importers, ())
        code, out = _run("importers")
        self.assertEqual(code, 2, out)

        bat_cfg = self.ext_dir / "bat_importers.json"
        bat_cfg.write_text(json.dumps({
            "version": 1,
            "importers": [{
                "id": "bad-bat",
                "command": "evil.bat",
                "args": ["{file}"],
                "extensions": [".txt"],
            }],
        }), encoding="utf-8")
        os.environ[external_stt.ENV_CONFIG] = str(bat_cfg)
        st2 = external_stt.inspect_registry()
        self.assertIn("차단", st2.rejected_reason)


if __name__ == "__main__":
    unittest.main()
