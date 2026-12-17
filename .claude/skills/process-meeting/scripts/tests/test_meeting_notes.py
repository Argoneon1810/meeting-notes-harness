"""임시 폴더에서 돈다. 음성 시험은 ffmpeg가 있을 때만 한다.

    python -B -X utf8 -m unittest discover -s <스킬>/scripts/tests
"""
import atexit
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
if not os.environ.get("MEETING_NOTES_ROOT"):
    _WORK = Path(tempfile.mkdtemp(prefix="meeting-notes-"))
    os.environ["MEETING_NOTES_ROOT"] = str(_WORK)
    atexit.register(shutil.rmtree, _WORK, True)
WORK = Path(os.environ["MEETING_NOTES_ROOT"])
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))

import meeting  # noqa: E402
from meeting_notes import (check, external_stt, files, frontmatter, knowledge, ledger, loudness, media,  # noqa: E402
                           pairing, prep_record, scan, silence, soundcraft, store, transcript, types)
from commands import listen  # noqa: E402
from meeting_notes.vad import contract, webrtc  # noqa: E402
from meeting_notes.vad import find as vad_find  # noqa: E402

WHY = ("--why", "까닭", "--evidence", "[00:00]")

EXTERNAL_TXT = ("\ufeff가람 00:00\r\n안녕하세요. 10:30 배포 얘기부터요\r\n\r\n나래 00:07\r\n네 배포 합시다\r\n\r\n"
                "가람 1:00\r\n끝\r\n\r\n나래 1:05\r\n감사합니다\r\n")
MEMO_MD = ("---\nkind: reference\norigin: external\ntitle: Team_202601021530\ndate: 2026-01-02\n---\n"
           "외부 요약 참고\n주요 주제\n\n- 배포\n")


def run(*args: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = meeting.main(list(args))
    return code, out.getvalue()


def snapshot() -> dict:
    return {p.relative_to(WORK).as_posix(): p.read_bytes() for p in WORK.rglob("*") if p.is_file()}


class Base(unittest.TestCase):
    def setUp(self):
        for p in WORK.iterdir():
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        (WORK / "inbox").mkdir()
        (WORK / "series").mkdir()

    def put(self, name: str, data: str) -> Path:
        p = WORK / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode("utf-8"))
        return p

    def external_meeting(self) -> Path:
        self.put("inbox/Team_202601021530.txt", EXTERNAL_TXT)
        self.put("inbox/Team_202601021530 메모.md", MEMO_MD)
        scan.run()
        code, out = run("file", "--md", "inbox/Team_202601021530.md", "--md", "inbox/Team_202601021530 메모.md",
                        "--series", "team", "--name", "first", "--date", "2026-01-02")
        self.assertEqual(code, 0, out)
        return WORK / "series/team/meetings/2026-01-02-first"


class Frontmatter(Base):
    def test_inserts_only_when_missing_and_keeps_body_bytes(self):
        for body in ("본문\n", "본문\r\n둘째\r\n", "# 제목\n\n---\n가로줄\n", "끝 줄바꿈 없음", ""):
            p = self.put("inbox/a.md", body)
            self.assertTrue(frontmatter.insert(p, {"title": "a"}))
            self.assertEqual(frontmatter.split(p.read_bytes())[2], body.encode("utf-8"))
            once = p.read_bytes()
            self.assertFalse(frontmatter.insert(p, {"title": "b"}))
            self.assertEqual(p.read_bytes(), once)

    def test_bom_is_not_left_in_the_middle(self):
        p = self.put("inbox/a.md", "\ufeff본문\n")
        frontmatter.insert(p, {})
        self.assertTrue(p.read_bytes().startswith(b"---"))
        self.assertNotIn(b"\xef\xbb\xbf", p.read_bytes())

    def test_foreign_frontmatter_is_left_alone(self):
        text = "---\ntags:\n  - 회의\nauthor: 나\n---\n본문\n"
        p = self.put("inbox/a.md", text)
        scan.run()
        self.assertEqual(p.read_bytes().decode("utf-8"), text)

    def test_broken_frontmatter_is_reported_and_untouched(self):
        p = self.put("inbox/a.md", "---\n제목: 닫는 줄이 없음\n본문\n")
        before = p.read_bytes()
        self.assertTrue(any("깨져" in e for e in scan.run()))
        self.assertEqual(p.read_bytes(), before)

    def test_update_changes_only_named_keys(self):
        p = self.put("inbox/a.md", "---\nstatus: old\nmine: 그대로\n---\n본문\r\n")
        frontmatter.update(p, {"status": "done", "topics": ['따옴표 " 있음', "b,c"]})
        self.assertEqual(frontmatter.read(p)["mine"], "그대로")
        self.assertEqual(frontmatter.read(p)["topics"], ['따옴표 " 있음', "b,c"])
        self.assertTrue(p.read_bytes().endswith("---\n본문\r\n".encode("utf-8")))


class Scan(Base):
    def test_txt_becomes_md_and_second_run_changes_nothing(self):
        txt = self.put("inbox/Team_202601021530.txt", EXTERNAL_TXT)
        self.put("inbox/메모장.txt", "그냥 글\n둘째\n셋째\n넷째\n")
        self.put("inbox/손으로 쓴 것.md", "# 회의\n내용\n")
        original = txt.read_bytes()
        first = scan.run()
        after = snapshot()
        second = scan.run()
        self.assertEqual(snapshot(), after)
        self.assertEqual(txt.read_bytes(), original)
        self.assertTrue(any("바꿈" in e for e in first))
        self.assertFalse(any("바꿈" in e or "머리를 넣음" in e for e in second))
        self.assertTrue(any("메모장" in e and "형식을 모릅니다" in e for e in first))
        self.assertFalse((WORK / "inbox/메모장.md").exists())
        head = frontmatter.read(WORK / "inbox/Team_202601021530.md")
        self.assertEqual((head["origin"], head["kind"], head["date"], head["duration"]),
                         ("external", "transcript", "2026-01-02", "01:05"))

    def test_existing_md_is_not_overwritten(self):
        self.put("inbox/Team_202601021530.txt", EXTERNAL_TXT)
        md = self.put("inbox/Team_202601021530.md", "내가 쓴 글\n")
        scan.run()
        self.assertTrue(md.read_bytes().decode("utf-8").endswith("내가 쓴 글\n"))

    def test_already_filed_source_is_not_converted_again(self):
        self.external_meeting()
        self.put("inbox/다시 받은 것.txt", EXTERNAL_TXT)
        self.assertTrue(any("중복" in e for e in scan.run()))
        self.assertFalse((WORK / "inbox/다시 받은 것.md").exists())

    def test_hook_prints_json_even_when_input_is_odd(self):
        self.put("inbox/Team_202601021530.txt", EXTERNAL_TXT)
        for stdin in (b"", b"{}", b"not json \xff"):
            p = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / "session_start.py")],
                               input=stdin, capture_output=True, env=os.environ | {"MEETING_NOTES_ROOT": str(WORK)})
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("injectSteps", json.loads(p.stdout.decode("utf-8")))


class HandWritten(Base):
    def test_unknown_kind_or_origin_is_asked_and_nothing_is_made(self):
        self.put("inbox/손글.md", "[00:00] 가람: 안녕\n")
        scan.run()
        base = ("file", "--md", "inbox/손글.md", "--series", "team", "--name", "hand", "--date", "2026-01-02")
        self.assertEqual(run(*base)[0], 2)
        self.assertEqual(run(*base, "--kind", "transcript")[0], 2)
        self.assertFalse((WORK / "series/team").exists())
        self.assertEqual(run(*base, "--kind", "transcript", "--origin", "external")[0], 0)
        self.assertEqual(store.load(WORK / "series/team/meetings/2026-01-02-hand")["status"], "needs-speakers")


class ExternalText(Base):
    def test_turns_survive_colons_and_hours(self):
        doc = external_stt.DefaultTextImporter().parse(
            EXTERNAL_TXT.replace("1:05\r\n감사합니다", "1:00:51\r\n감사합니다"), "Team_202601021530.txt"
        )
        self.assertEqual([t.seconds for t in doc.turns], [0, 7, 60, 3651])
        self.assertEqual(doc.turns[0].text, "안녕하세요. 10:30 배포 얘기부터요")
        again, bad = transcript.parse(transcript.render(doc.turns))
        self.assertEqual((again, bad), (doc.turns, []))


class OnePath(Base):
    """출처가 달라도 같은 명령, 같은 단계, 같은 문서를 거친다."""

    def agent_meeting(self) -> Path:
        folder = store.create("team", "second", "2026-01-09", "둘째", "agent", "01:05")
        head = frontmatter.render(store.fields(folder, "transcript"))
        (folder / "transcript.md").write_bytes(
            (head + "\n[00:00] 화자1: 배포 얘기\n[00:07] 화자2: 네 배포 합시다\n[01:00] 화자1: 끝\n").encode("utf-8"))
        code, out = run("received", folder.name)
        self.assertEqual(code, 0, out)
        return folder

    def finish(self, folder: Path, mapping: list[str]) -> dict:
        name = folder.name
        self.assertEqual(store.load(folder)["status"], "needs-speakers")
        self.assertEqual(run("speakers", name, "--map", mapping[0])[0], 2)          # 일부만 답하면 거절
        self.assertEqual(run("status", name, "--set", "done", "--user-reviewed")[0], 1)
        code, out = run("speakers", name, *[x for m in mapping for x in ("--map", m)])
        self.assertEqual(code, 0, out)
        code, out = run("topics", name, "--terms", "배포,없는말")
        self.assertIn("글에 없어 버림: 없는말", out)
        for kind, body in {
            "minutes": "## 주요 토픽\n`배포`\n\n## 주요 주제\n- 배포 [00:00]\n\n## 결정된 것\n- 배포 [00:07]\n\n## 다음 할 일\n- 없음\n",
            "timeline": "### [00:00~01:05] 배포\n- 배포 [00:00]\n",
            "review": "## 확인이 필요한 곳\n> [01:00] 가람: 끝\n",
        }.items():
            head = run("template", name, kind)[1]
            (folder / store.DOCUMENTS[kind]).write_bytes((head + "\n" + body).encode("utf-8"))
        code, out = run("check", name)
        self.assertEqual(code, 0, out)
        self.assertEqual(run("status", name, "--set", "ready")[0], 0)
        self.assertEqual(run("status", name, "--set", "done")[0], 2)                # 사용자의 검토 없이는 끝나지 않음
        self.assertEqual(run("status", name, "--set", "done", "--user-reviewed")[0], 0)
        self.assertEqual(run("check", name)[0], 0)
        return store.load(folder)

    def test_both_origins_end_the_same_way(self):
        a = self.finish(self.external_meeting(), ["가람=가람", "나래=나래"])
        b = self.finish(self.agent_meeting(), ["화자1=가람", "화자2=나래"])
        self.assertEqual((a["origin"], b["origin"]), ("external", "agent"))
        for key in ("status", "series"):
            self.assertEqual(a[key], b[key])
        self.assertEqual({p.name for p in (WORK / "series/team/meetings/2026-01-02-first").glob("*.md")}
                         - {"reference.md"},
                         {p.name for p in (WORK / "series/team/meetings/2026-01-09-second").glob("*.md")})
        people = {p["name"]: p["meetings"] for p in knowledge.load("team", "people")}
        self.assertEqual(people["가람"], ["2026-01-02-first", "2026-01-09-second"])

    def test_unknown_and_system_speakers_do_not_become_people(self):
        folder = self.agent_meeting()
        self.assertEqual(run("speakers", folder.name, "--map", "화자1=@system", "--map", "화자2=?")[0], 0)
        self.assertEqual(knowledge.load("team", "people"), [])
        self.assertFalse(frontmatter.read(folder / "transcript.md")["speakers_confirmed"])

    def test_check_catches_made_up_quote_stamp_and_chip(self):
        folder = self.external_meeting()
        run("speakers", folder.name, "--map", "가람=가람", "--map", "나래=나래")
        head = run("template", folder.name, "review")[1]
        (folder / "review.md").write_bytes(
            (head + "\n## 확인이 필요한 곳\n> [00:07] 나래: 지어낸 말\n- [00:33]\n").encode("utf-8"))
        errors = "\n".join(check.run(folder)[0])
        self.assertIn("인용이 글과 다릅니다", errors)
        self.assertIn("[00:33]은 글에 없습니다", errors)

    def test_minutes_without_frontmatter_fails_check(self):
        folder = self.external_meeting()
        (folder / "minutes.md").write_bytes("## 주요 토픽\n".encode("utf-8"))
        self.assertIn("minutes.md의 머리가 없습니다", check.run(folder)[0])

    def test_received_does_not_replace_a_done_transcript(self):
        folder = self.agent_meeting()
        before = (folder / "transcript.md").read_bytes()
        self.assertEqual(run("received", folder.name)[0], 2)
        self.assertEqual((folder / "transcript.md").read_bytes(), before)


class TwoSeries(Base):
    """주제(시리즈)가 여럿이어도 같은 이름의 회의를 가릴 수 있다."""

    def setUp(self):
        super().setUp()
        for series in ("team", "school"):
            store.create(series, "first", "2026-01-02", "첫째", "agent", "01:05")

    def test_same_name_is_told_apart_by_the_series(self):
        for series in ("team", "school"):
            code, out = run("status", f"{series}/2026-01-02-first")
            self.assertEqual(code, 0, out)
            self.assertEqual(store.find(f"{series}/2026-01-02-first").parents[1].name, series)

    def test_bare_name_stops_and_shows_the_candidates(self):
        before = snapshot()
        code, out = run("status", "2026-01-02-first")
        self.assertEqual(code, 1, out)
        self.assertIn("team/2026-01-02-first", out)
        self.assertIn("school/2026-01-02-first", out)
        self.assertEqual(snapshot(), before)

    def test_bare_name_still_works_when_there_is_only_one(self):
        store.create("team", "second", "2026-01-09", "둘째", "agent", "01:05")
        self.assertEqual(run("status", "2026-01-09-second")[0], 0)
        self.assertIn("없는 회의", run("status", "team/2026-01-10-third")[1])
        self.assertIn("없는 회의", run("status", "../team/2026-01-09-second")[1])

    def test_notices_say_which_series(self):
        m = store.load(store.find("school/2026-01-02-first"))
        self.put("inbox/a.txt", EXTERNAL_TXT)
        m["sources"] = [{"name": "a.txt", "sha256": files.sha256(WORK / "inbox/a.txt")}]
        store.save(store.find("school/2026-01-02-first"), m)
        self.assertIn("school/2026-01-02-first", "\n".join(scan.run()))


class Move(Base):
    """회의를 다른 시리즈로 옮기거나 이름을 바꾼다. 머리와 meeting.json은 스크립트가 맞춘다."""

    def confirmed(self) -> Path:
        folder = self.external_meeting()
        self.assertEqual(run("speakers", folder.name, "--map", "가람=가람", "--map", "나래=@system")[0], 0)
        return folder

    def test_moving_to_another_series_fixes_the_head_and_adds_the_people(self):
        self.confirmed()
        code, out = run("move", "team/2026-01-02-first", "--series", "school")
        self.assertEqual(code, 0, out)
        folder = WORK / "series/school/meetings/2026-01-02-first"
        self.assertFalse((WORK / "series/team/meetings/2026-01-02-first").exists())
        self.assertEqual(store.load(folder)["series"], "school")
        self.assertEqual(frontmatter.read(folder / "transcript.md")["series"], "school")
        self.assertEqual([p["name"] for p in knowledge.load("school", "people")], ["가람"])   # 안내 음성은 사람이 아님
        self.assertEqual([p["name"] for p in knowledge.load("team", "people")], ["가람"])     # 옛 시리즈는 그대로
        self.assertEqual({frontmatter.read(p)["series"] for p in folder.glob("*.md")}, {"school"})

    def test_renaming_keeps_the_date_and_fixes_what_the_knowledge_points_to(self):
        self.confirmed()
        code, out = run("move", "team/2026-01-02-first", "--series", "team", "--name", "kickoff")
        self.assertEqual(code, 0, out)
        folder = WORK / "series/team/meetings/2026-01-02-kickoff"
        self.assertEqual(store.load(folder)["id"], "2026-01-02-kickoff")
        self.assertEqual(frontmatter.read(folder / "reference.md")["id"], "2026-01-02-kickoff")
        self.assertEqual(knowledge.load("team", "people")[0]["meetings"], ["2026-01-02-kickoff"])

    def test_an_occupied_place_or_the_same_place_stops_without_change(self):
        self.external_meeting()
        store.create("school", "first", "2026-01-02", "첫째", "agent", "01:05")
        before = snapshot()
        self.assertEqual(run("move", "team/2026-01-02-first", "--series", "school")[0], 1)
        self.assertEqual(run("move", "team/2026-01-02-first", "--series", "team")[0], 1)
        self.assertEqual(run("move", "team/2026-01-02-first", "--series", "team", "--name", "Bad Name")[0], 1)
        self.assertEqual(snapshot(), before)


class RecordingTypes(Base):
    """녹음의 종류마다 정리 문서의 항목이 다르다. 나머지 절차는 같다."""

    def filed(self, *more: str) -> tuple[Path, str]:
        self.put("inbox/Team_202601021530.txt", EXTERNAL_TXT)
        scan.run()
        code, out = run("file", "--md", "inbox/Team_202601021530.md", "--series", "team", "--name", "first",
                        "--date", "2026-01-02", *more)
        self.assertEqual(code, 0, out)
        folder = WORK / "series/team/meetings/2026-01-02-first"
        run("speakers", folder.name, "--map", "가람=가람", "--map", "나래=나래")
        run("topics", folder.name, "--terms", "배포")
        return folder, out

    def minutes(self, folder: Path, titles: tuple) -> str:
        head = run("template", folder.name, "minutes")[1]
        body = "".join(f"## {t}\n" + ("`배포`\n" if t == "주요 토픽" else "- 배포 [00:07]\n") for t in titles)
        (folder / "minutes.md").write_bytes((head + "\n" + body).encode("utf-8"))
        return "\n".join(check.run(folder)[0])

    def test_each_type_is_checked_by_its_own_items(self):
        for name, recording in types.TYPES.items():
            with self.subTest(name):
                self.setUp()
                folder, out = self.filed("--type", name)
                self.assertIn(recording.label, out)
                self.assertIn(recording.template, out)
                self.assertEqual(self.minutes(folder, recording.required), "")
                for gone in recording.required:
                    left = tuple(t for t in recording.required if t != gone)
                    self.assertIn(f"'## {gone}'이 없습니다", self.minutes(folder, left))

    def test_every_type_has_a_template_with_its_items(self):
        for recording in types.TYPES.values():
            lines = (SCRIPTS.parent / "resources" / recording.template).read_text(encoding="utf-8").splitlines()
            for item in recording.required:
                self.assertIn(f"## {item}", lines)

    def test_the_type_is_written_for_those_who_read_only_the_document(self):
        folder, _ = self.filed("--type", "lecture")
        self.minutes(folder, types.TYPES["lecture"].required)
        self.assertEqual(frontmatter.read(folder / "minutes.md")["type"], "lecture")
        self.assertEqual(frontmatter.read(folder / "transcript.md")["type"], "lecture")

    def test_without_a_type_it_is_a_meeting_and_an_unknown_one_is_refused(self):
        folder, _ = self.filed()
        self.assertEqual(store.load(folder)["type"], "meeting")
        before = snapshot()
        self.assertRaises(ValueError, store.create, "team", "x", "2026-01-03", "x", "external", "01:05", "party")
        with self.assertRaises(SystemExit):
            run("file", "--md", "inbox/a.md", "--series", "team", "--name", "x", "--date", "2026-01-03",
                "--type", "party")
        self.assertEqual(snapshot(), before)

    def test_a_meeting_made_before_types_is_read_as_a_meeting_and_not_rewritten(self):
        folder, _ = self.filed()
        m = store.load(folder)
        del m["type"]
        store.save(folder, m)
        path = folder / "transcript.md"
        old = path.read_bytes().replace(b'type: "meeting"\n', b"")
        self.assertNotEqual(old, path.read_bytes())
        path.write_bytes(old)
        self.assertEqual(self.minutes(folder, types.TYPES["meeting"].required), "")
        before = snapshot()
        scan.run()
        self.assertEqual(run("sync", folder.name)[0], 0)
        self.assertEqual(snapshot(), before)


class Knowledge(Base):
    def test_only_approved_items_reach_the_brief(self):
        folder = self.external_meeting()
        self.put("inbox/p.json", json.dumps([{"term": "배포"}, {"term": "롤백"}], ensure_ascii=False))
        code, out = run("knowledge", "propose", "--series", "team", "--kind", "glossary",
                        "--meeting", folder.name, "--file", "inbox/p.json")
        self.assertEqual(code, 0, out)
        self.assertNotIn("배포", knowledge.brief("team"))
        ids = [c["id"] for c in knowledge.load("team", "candidates")]
        run("knowledge", "approve", "--series", "team", "--ids", ids[0], *WHY)
        run("knowledge", "reject", "--series", "team", "--ids", ids[1], *WHY)
        self.assertIn("배포", knowledge.brief("team"))
        self.assertNotIn("롤백", knowledge.brief("team"))
        self.assertEqual(knowledge.load("team", "glossary")[0]["origin"], "external")
        run("knowledge", "remove", "--series", "team", "--kind", "glossary", "--ids", ids[0], *WHY)
        self.assertNotIn("배포", knowledge.brief("team"))
        self.assertEqual(knowledge.load("other", "people"), [])

    def test_paths_outside_the_project_are_refused(self):
        with tempfile.TemporaryDirectory() as other:
            md = Path(other) / "x.md"
            md.write_bytes((frontmatter.render({"kind": "transcript", "origin": "external"}) + "[00:00] 가: 나\n").encode("utf-8"))
            before = md.read_bytes()
            code, out = run("file", "--md", str(md), "--series", "a", "--name", "b", "--date", "2026-01-02")
            self.assertEqual(code, 1)
            self.assertIn("프로젝트 밖", out)
            self.assertEqual(md.read_bytes(), before)
            self.assertFalse((WORK / "series/a").exists())


class PersonNotes(Base):
    def setUp(self):
        super().setUp()
        self.folder = self.external_meeting()
        run("speakers", self.folder.name, "--map", "가람=가람", "--map", "나래=나래")

    def propose(self, *rows: dict) -> tuple[int, str]:
        self.put("inbox/n.json", json.dumps(rows, ensure_ascii=False))
        return run("knowledge", "propose", "--series", "team", "--kind", "people",
                   "--meeting", self.folder.name, "--file", "inbox/n.json")

    def note(self, name: str = "가람", text: str = "말끝을 흐림", basis: str = "사용자의 말") -> dict:
        return {"name": name, "note": text, "basis": basis}

    def approve_all(self) -> list[str]:
        ids = [c["id"] for c in knowledge.load("team", "candidates")]
        code, out = run("knowledge", "approve", "--series", "team", "--ids", ",".join(ids), *WHY)
        self.assertEqual(code, 0, out)
        return ids

    def test_note_attaches_to_the_registered_person_without_a_second_row(self):
        self.assertEqual(self.propose(self.note())[0], 0)
        self.assertNotIn("말끝", knowledge.brief("team"))
        self.approve_all()
        people = knowledge.load("team", "people")
        self.assertEqual([p["name"] for p in people], ["가람", "나래"])
        self.assertEqual(people[0]["notes"][0]["basis"], "사용자의 말")
        self.assertEqual(people[0]["meetings"], [self.folder.name])

    def test_people_without_notes_are_shown_next_to_people_with_notes(self):
        self.propose(self.note())
        self.approve_all()
        brief = knowledge.brief("team")
        self.assertIn("가람: 말끝을 흐림 [사용자의 말]", brief)
        self.assertIn("나래: 메모 없음(말버릇이 없다는 뜻이 아님)", brief)
        self.assertIn("글을 고치는 근거가 아님", brief)

    def test_same_note_is_proposed_once_but_another_note_is_added(self):
        self.propose(self.note(), self.note())
        self.assertEqual(len(knowledge.load("team", "candidates")), 1)
        self.approve_all()
        self.propose(self.note(), self.note(text="예를 자주 듦", basis="글에서 셈"))
        self.assertEqual([c["row"]["note"] for c in knowledge.load("team", "candidates")], ["예를 자주 듦"])
        self.approve_all()
        self.assertEqual(len(knowledge.load("team", "people")[0]["notes"]), 2)

    def test_unregistered_name_and_missing_basis_are_refused_and_nothing_is_written(self):
        before = snapshot()
        for bad in (self.note(name="모르는 이"), self.note(basis="짐작"), {"name": "가람", "basis": "사용자의 말"}):
            code, out = self.propose(self.note(), bad)
            self.assertEqual(code, 1, out)
            (WORK / "inbox/n.json").unlink()
            self.assertEqual(snapshot(), before)

    def test_removing_a_note_keeps_the_person_and_the_other_notes(self):
        self.propose(self.note(), self.note(text="둘째"))
        ids = self.approve_all()
        gone = ("knowledge", "remove", "--series", "team", "--kind", "people", "--ids", ids[0], *WHY)
        code, out = run(*gone)
        self.assertEqual(code, 0, out)
        people = knowledge.load("team", "people")
        self.assertEqual([p["name"] for p in people], ["가람", "나래"])
        self.assertEqual([n["note"] for n in people[0]["notes"]], ["둘째"])
        self.assertEqual(run(*gone)[0], 1)

    def test_people_file_made_before_notes_is_still_read(self):
        self.assertTrue(all("notes" not in p for p in knowledge.load("team", "people")))
        self.assertNotIn("사람에 대한 메모", knowledge.brief("team"))
        self.assertIn("사람: 가람, 나래", knowledge.brief("team"))


class Ready(Base):
    def finished(self, status: str) -> Path:
        folder = self.external_meeting()
        m = store.load(folder)
        m["status"] = status
        store.save(folder, m)
        store.sync(folder)
        return folder

    def test_a_reader_of_the_document_alone_knows_whether_it_may_be_used(self):
        folder = self.finished("needs-speakers")
        self.assertEqual(frontmatter.read(folder / "transcript.md")["use"], store.NOT_YET)
        for status in ("ready", "done"):
            store.set_status(folder, status)
            head = frontmatter.read(folder / "transcript.md")
            self.assertEqual(head["status"], status)
            self.assertIn("이 폴더의 주인과, 주인이 시킨 에이전트는 읽고 참고해도 됨", head["use"])
            self.assertNotIn("사용자", head["use"])          # 다른 프로젝트에서 읽으면 누구인지 모른다
        self.assertNotIn("주인이 확인함", store.USE["ready"])
        self.assertIn("주인이 확인함", store.USE["done"])

    def test_the_old_name_is_read_as_the_new_one(self):
        folder = self.finished("needs-review")
        self.assertEqual(store.load(folder)["status"], "ready")
        self.assertEqual(frontmatter.read(folder / "transcript.md")["status"], "ready")

    def test_a_ready_meeting_is_not_reported_as_unfinished(self):
        folder = self.finished("ready")
        self.assertFalse([e for e in scan.run() if folder.name in e and "진행 중" in e])
        store.set_status(folder, "needs-summary")
        self.assertTrue([e for e in scan.run() if folder.name in e and "진행 중" in e])


class Ledger(Base):
    def decide(self, *more: str, about: str = "이름", where: tuple = ("--whole",)) -> tuple[int, str]:
        return run("decide", *where, "--about", about, "--decision", "그대로 둠", *WHY, *more)

    def test_a_decision_needs_its_series_and_shows_up_only_there(self):
        for series in ("team", "school"):
            store.create(series, "first", "2026-01-02", "첫째", "agent", "01:05")
        self.put("decisions.md", "# 결정 대장\n\n## D0001 · 2026-01-01 00:00 · 사용자\n\n- 무엇에 대해: 옛것\n- 결정: 둠\n")
        old = ledger.PATH.read_bytes()
        with self.assertRaises(SystemExit):
            self.decide(where=())
        for bad in ("tema", "../team", ""):
            self.assertEqual(self.decide(where=("--series", bad))[0], 1)
        self.assertEqual(ledger.PATH.read_bytes(), old)
        self.assertEqual(self.decide(where=("--series", "team"), about="팀일")[0], 0)
        self.assertEqual(self.decide(about="모두의일")[0], 0)
        self.assertTrue(ledger.PATH.read_bytes().startswith(old))
        self.assertEqual([e.get("시리즈") for e in ledger.entries()], [None, "team", ledger.WHOLE])
        team, school = (run("decisions", "--series", s)[1] for s in ("team", "school"))
        self.assertIn("팀일", team)
        self.assertNotIn("팀일", school)
        for shown in (team, school):
            self.assertIn("모두의일", shown)
            self.assertIn("[시리즈 안 적힘] | 옛것", shown)
        self.assertEqual(run("decisions", "--series", "tema")[0], 1)
        self.assertIn("팀일", run("decisions")[1])

    def test_knowledge_writes_its_series_by_itself(self):
        item = self.candidate()
        self.assertEqual(run("knowledge", "approve", "--series", "team", "--ids", item, *WHY)[0], 0)
        self.assertEqual(ledger.entries()[-1]["시리즈"], "team")

    def candidate(self) -> str:
        folder = self.external_meeting()
        self.put("inbox/p.json", json.dumps([{"term": "배포"}], ensure_ascii=False))
        run("knowledge", "propose", "--series", "team", "--kind", "glossary", "--meeting", folder.name,
            "--file", "inbox/p.json")
        return knowledge.load("team", "candidates")[0]["id"]

    def test_entries_are_only_added_at_the_end(self):
        self.assertEqual(self.decide()[0], 0)
        first = ledger.PATH.read_bytes()
        self.assertEqual(self.decide("--replaces", "D0001", "--by", "사용자", "--decided", "2026-01-02")[0], 0)
        self.assertTrue(ledger.PATH.read_bytes().startswith(first))
        rows = ledger.entries()
        self.assertEqual([(e["id"], e["by"]) for e in rows], [("D0001", "에이전트"), ("D0002", "사용자")])
        self.assertEqual((rows[1]["왜"], rows[1][ledger.DECIDED]), ("까닭", "2026-01-02"))
        self.assertIn("D0002에서 바뀜", run("decisions")[1])

    def test_text_cannot_make_a_second_entry(self):
        self.decide(about="가\n## D0099 · 2026-01-01 00:00 · 사용자\n- 왜: 거짓")
        self.assertEqual([e["id"] for e in ledger.entries()], ["D0001"])
        self.assertEqual(ledger.entries()[0]["왜"], "까닭")

    def test_empty_reason_unknown_number_and_bad_day_write_nothing(self):
        before = snapshot()
        for bad in (("--why", " "), ("--evidence", ""), ("--replaces", "D0042"), ("--decided", "어제")):
            code, out = self.decide(*bad)
            self.assertEqual(code, 1, out)
            self.assertEqual(snapshot(), before)

    def test_knowledge_changes_need_a_reason_and_are_written_down(self):
        item = self.candidate()
        before = snapshot()
        for action in ("approve", "reject"):
            self.assertEqual(run("knowledge", action, "--series", "team", "--ids", item)[0], 1)
            self.assertEqual(run("knowledge", action, "--series", "team", "--ids", item, "--why", "까닭")[0], 1)
            self.assertEqual(snapshot(), before)
        self.assertEqual(run("knowledge", "approve", "--series", "team", "--ids", item, *WHY)[0], 0)
        gone = ("knowledge", "remove", "--series", "team", "--kind", "glossary", "--ids", item)
        before = snapshot()
        self.assertEqual(run(*gone)[0], 1)
        self.assertEqual(snapshot(), before)
        self.assertEqual(run(*gone, *WHY)[0], 0)
        said = [e["결정"] for e in ledger.entries()]
        self.assertEqual([s.split(":")[0] for s in said], ["쌓음", "뺌"])
        self.assertTrue(all("배포" in s for s in said))

    def test_a_run_after_a_crash_does_not_add_twice(self):
        item = self.candidate()
        rows = knowledge.load("team", "candidates")
        self.assertEqual(run("knowledge", "approve", "--series", "team", "--ids", item, *WHY)[0], 0)
        self.put("series/team/knowledge/candidates.json", json.dumps(rows, ensure_ascii=False))
        self.assertEqual(run("knowledge", "approve", "--series", "team", "--ids", item, *WHY)[0], 0)
        self.assertEqual(len(knowledge.load("team", "glossary")), 1)

    def test_a_short_refusal_is_tried_again_and_a_long_one_is_raised(self):
        real, left = files.os.replace, [2]

        def refuse(src, dst):
            left[0] -= 1
            if left[0] >= 0:
                raise PermissionError("열려 있음")
            real(src, dst)
        path = WORK / "a.txt"
        with mock.patch.object(files.os, "replace", refuse), mock.patch.object(files.time, "sleep"):
            files.write_text(path, "가")
            self.assertEqual(path.read_text(encoding="utf-8"), "가")
            left[0] = 100
            self.assertRaises(PermissionError, files.write_text, path, "나")
        self.assertEqual(path.read_text(encoding="utf-8"), "가")

    def test_a_failed_change_is_not_written_down(self):
        self.candidate()
        before = snapshot()
        self.assertEqual(run("knowledge", "approve", "--series", "team", "--ids", "k9999", *WHY)[0], 1)
        self.assertEqual(snapshot(), before)


class Speech(Base):
    FILLER = "가나다라마바사아자차"

    def meeting(self, day: int, lines: list[tuple[str, str]]) -> None:
        folder = store.create("team", f"m{day}", f"2026-01-{day:02d}", "t", "external", "59:00")
        m = store.load(folder)
        m["speakers"] = [{"label": n, "person": n, "confirmed": True} for n in dict.fromkeys(n for n, _ in lines)]
        m["status"] = "needs-summary"
        store.save(folder, m)
        for n in dict.fromkeys(n for n, _ in lines):
            knowledge.remember_person("team", n, folder.name, "사람")
        turns = [transcript.Turn(i, n, t) for i, (n, t) in enumerate(lines)]
        (folder / "transcript.md").write_bytes(
            (frontmatter.render(store.fields(folder, "transcript")) + "\n" + transcript.render(turns)).encode("utf-8"))

    def talk(self, name: str, extra: str = "", times: int = 0) -> list[tuple[str, str]]:
        return [(name, f"{self.FILLER * 5} {extra if i < times else ''}".strip()) for i in range(60)]

    def report(self) -> str:
        code, out = run("speech", "--series", "team")
        self.assertEqual(code, 0, out)
        return out

    def test_a_difference_in_only_one_meeting_is_not_a_habit(self):
        self.meeting(1, self.talk("가람", "그거", 30) + self.talk("나래"))
        self.assertNotIn("] 그거", self.report())
        self.meeting(2, self.talk("가람") + self.talk("나래"))
        self.assertNotIn("] 그거", self.report())

    def test_a_repeated_difference_is_found_for_either_speaker(self):
        for day in (1, 2):
            self.meeting(day, self.talk("가람", "그거", 30) + self.talk("나래", "사실", 30))
        out = self.report()
        first, second = out.split("나래: ")
        self.assertIn("[뚜렷] 그거", first)
        self.assertIn("[뚜렷] 사실", second)

    def test_a_difference_smaller_than_the_ratio_is_not_found(self):
        for day in (1, 2):
            self.meeting(day, self.talk("가람", "그거", 30) + self.talk("나래", "그거", 20))   # 1.5배
        self.assertNotIn("] 그거", self.report())

    def test_rare_word_against_little_text_is_weak(self):
        for day in (1, 2):
            self.meeting(day, self.talk("가람", "예를 들", 3) * 1 + self.talk("가람") * 4 + self.talk("나래"))
        self.assertIn("[약함] 예를 들", self.report())

    def test_a_speaker_with_little_text_is_listed_and_not_judged(self):
        for day in (1, 2):
            self.meeting(day, self.talk("가람", "그거", 30) + self.talk("나래") + [("다솜", "그거 그거 그거")])
        out = self.report().split("다솜: ")[1]
        self.assertIn("잴 글이 적음", out)
        self.assertNotIn("] 그거", out)

    def test_speech_writes_nothing(self):
        for day in (1, 2):
            self.meeting(day, self.talk("가람", "그거", 30) + self.talk("나래"))
        before = snapshot()
        self.report()
        self.assertEqual(snapshot(), before)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg가 없음")
class Audio(Base):
    def tone(self, name: str, seconds: float = 65.0) -> Path:
        p = WORK / name
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}",
                        "-ar", "16000", "-ac", "1", str(p)], check=True, stdin=subprocess.DEVNULL)
        return p

    def test_lonely_audio_is_compressed_once_and_original_stays(self):
        src = self.tone("inbox/Solo.wav")
        before = src.read_bytes()
        self.assertTrue(any("짝이 없습니다" in e for e in scan.run()))
        self.assertFalse((WORK / "inbox/Solo.opus").exists())                       # 훅은 줄이지 않는다
        self.assertEqual(run("audio", "inbox/Solo.wav")[0], 0)
        self.assertEqual(src.read_bytes(), before)
        opus = (WORK / "inbox/Solo.opus").read_bytes()
        code, out = run("audio", "inbox/Solo.wav")
        self.assertIn("짝이 있습니다", out)
        self.assertEqual((WORK / "inbox/Solo.opus").read_bytes(), opus)

    def test_audio_with_transcript_is_not_compressed(self):
        self.put("inbox/Team_202601021530.txt", EXTERNAL_TXT)
        self.tone("inbox/Team.wav")
        self.assertIn("짝이 있습니다", run("audio", "inbox/Team.wav")[1])
        scan.run()
        self.assertIn("짝이 있습니다", run("audio", "inbox/Team.wav")[1])
        self.assertFalse((WORK / "inbox/Team.opus").exists())

    def test_audio_of_a_filed_meeting_is_paired(self):
        self.external_meeting()
        self.tone("inbox/Team.wav")
        self.assertEqual(pairing.find(WORK / "inbox/Team.wav").verdict, "paired")

    def test_summary_alone_is_not_a_pair(self):
        self.put("inbox/Team_202601021530 메모.md", MEMO_MD)
        self.tone("inbox/Team.wav")
        self.assertEqual(pairing.find(WORK / "inbox/Team.wav").verdict, "none")

    def test_half_match_asks_instead_of_compressing(self):
        self.put("inbox/Team_202601021530.txt", EXTERNAL_TXT)
        for name, sec in (("inbox/Team.wav", 30), ("inbox/Other.wav", 65)):
            self.tone(name, sec)
            code, out = run("audio", name)
            self.assertEqual(code, 3, out)
            self.assertFalse((WORK / name).with_suffix(".opus").exists())
        self.assertEqual(run("audio", "inbox/Other.wav", "--user-says-new")[0], 0)

    def test_filed_audio_is_recognised_by_fingerprint_after_rename(self):
        self.tone("inbox/Solo.wav")
        run("audio", "inbox/Solo.wav")
        code, out = run("file", "--audio", "inbox/Solo.opus", "--series", "team", "--name", "solo", "--date", "2026-01-02")
        self.assertEqual(code, 0, out)
        moved = WORK / "processing/team__2026-01-02-solo/Solo.wav"
        self.assertTrue(moved.is_file())
        self.assertFalse((WORK / "inbox/Solo.wav").exists())
        shutil.copy2(moved, WORK / "inbox/renamed.wav")
        self.assertEqual(pairing.find(WORK / "inbox/renamed.wav").verdict, "paired")
        self.assertEqual(store.load(WORK / "series/team/meetings/2026-01-02-solo")["status"], "needs-transcript")

    def test_mono_outputs_of_a_loud_stereo_recording_stay_under_0_db(self):
        src = WORK / "inbox/Loud.wav"                    # 좌우가 같은 화면 녹화처럼, 최고점 -0.9 dB
        wave = r"0.9*sin(2*PI*300*t)*(0.2+0.8*gte(mod(t\,2)\,1))"   # 작은 소리와 큰 소리가 번갈아(정규화가 일함)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"aevalsrc={wave}|{wave}:c=stereo:s=48000:d=8", str(src)], check=True, stdin=subprocess.DEVNULL)

        def peak(p: Path) -> float:
            out = media.run_ffmpeg(["-i", str(p), "-af", "aformat=sample_fmts=flt,astats=measure_perchannel=none",
                                    "-f", "null", "-"], want_stderr=True)
            return float(out.split("Peak level dB:")[1].split()[0])

        for af in (None, loudness.NORMALIZE, loudness.RELISTEN):
            outs = [WORK / "inbox/Loud.mp3", WORK / "inbox/Loud.opus", WORK / "inbox/Loud.clip.mp3"]
            media.to_mp3(src, outs[0], af)
            media.to_opus(src, outs[1], af=af)
            media.clip(src, outs[2], 0.0, 8.0, af)
            for p in outs:
                self.assertLess(peak(p), 0.0, f"{p.name}, 필터 {af}")      # 정수로 잘려 붙은 0 dB도 잡는다
                p.unlink()


def fake_levels(n: int = 2166) -> list[float]:
    """65초(창 2166개): 처음 10초는 조용한 방(-60 dB), 그 뒤는 큰 소리(-20 dB)."""
    return [-60.0] * 333 + [-20.0] * (n - 333)


def fake_scores(n: int = 2166, quiet_speech: bool = True) -> list[float]:
    """큰 소리(10초부터)는 말. 3.0~3.3초에는 방 소음만큼 작은 목소리가 있다(quiet_speech일 때 VAD가 잡음)."""
    s = [0.0] * 333 + [1.0] * (n - 333)
    if quiet_speech:
        s[100:110] = [1.0] * 10
    return s


def speech_where_loud(levels: list[float]) -> list[float]:
    return [1.0 if lv > -40 else 0.0 for lv in levels]


class Judging(unittest.TestCase):
    """무음 판정은 순수 함수라 음성 없이 시험한다."""

    def test_quiet_speech_is_kept_by_vad_with_a_margin(self):
        plan = silence.decide(fake_levels(), [fake_scores()])
        self.assertEqual(round(plan.floor_db), -60)
        (a1, b1), (a2, b2) = plan.cuts
        self.assertAlmostEqual(a1, 0.0)
        self.assertAlmostEqual(b1, 2.49, delta=0.05)       # 3.0초 - 마진 0.5초
        self.assertAlmostEqual(a2, 3.81, delta=0.05)       # 3.3초 + 마진 0.5초
        self.assertAlmostEqual(b2, 9.79, delta=0.05)       # 10초 - 앞뒤 0.2초
        self.assertEqual(len(plan.maybe_speech), 1)

    def test_quiet_speech_the_vad_missed_is_cut(self):
        plan = silence.decide(fake_levels(), [fake_scores(quiet_speech=False)])
        self.assertEqual(len(plan.cuts), 1)
        self.assertAlmostEqual(plan.cuts[0][1], 9.79, delta=0.05)

    def test_any_engine_saying_speech_keeps_it(self):
        missed = fake_scores(quiet_speech=False)
        self.assertEqual(silence.decide(fake_levels(), [missed, fake_scores()]).cuts,
                         silence.decide(fake_levels(), [fake_scores()]).cuts)

    def test_digital_silence_does_not_set_the_floor(self):
        levels = [-120.0] * 1000 + [-70.0] * 100 + [-30.0] * 1066    # 온라인 회의: 말이 없으면 0
        plan = silence.decide(levels, [speech_where_loud(levels)])
        self.assertEqual(round(plan.floor_db), -70)

    def test_short_gaps_lose_only_their_middle(self):
        levels = [-20.0] * 100 + [-60.0] * 40 + [-20.0] * 100 + [-60.0] * 40   # 1.2초 쉼: 앞뒤 0.2초는 살림
        plan = silence.decide(levels, [speech_where_loud(levels)])
        self.assertAlmostEqual(plan.cuts[0][1] - plan.cuts[0][0], 1.2 - 2 * 0.21, delta=0.04)

    def test_digital_silence_between_words_shrinks_to_the_digital_gap(self):
        levels = [-20.0] * 100 + [-120.0] * 10 + [-20.0] * 100      # 0.3초 쉼: 앞뒤 여백 0.2초에 덮여 있었음
        [(a, b)] = silence.decide(levels, [speech_where_loud(levels)]).cuts
        self.assertAlmostEqual(b - a, 0.3 - silence.DIGITAL_GAP, delta=0.04)
        self.assertGreater(a, 100 * contract.SECONDS)                # 쉼의 양 끝은 남긴다
        self.assertLess(b, 110 * contract.SECONDS)

    def test_a_quiet_pause_that_is_not_digital_silence_stays_whole(self):
        levels = [-20.0] * 100 + [-60.0] * 10 + [-20.0] * 100       # 방 소음이 있는 쉼: 작은 소리가 있을 수 있음
        self.assertEqual(silence.decide(levels, [speech_where_loud(levels)]).cuts, [])

    def test_without_digital_silence_the_judgement_is_unchanged(self):
        now = silence.decide(fake_levels(), [fake_scores()])
        with mock.patch.object(silence, "DIGITAL_GAP", 1e9):
            self.assertEqual(silence.decide(fake_levels(), [fake_scores()]), now)

    def test_kept_time_maps_across_cuts(self):
        cuts = [(0.0, 2.0), (5.0, 6.0)]
        self.assertEqual(silence.to_kept_time(3.0, cuts), 1.0)
        self.assertEqual(silence.to_kept_time(7.0, cuts), 4.0)
        self.assertEqual(silence.to_kept_time(5.5, cuts), 3.0)

    def test_webrtc_modes_map_to_the_contract(self):
        self.assertGreaterEqual(webrtc.score_of({3}), contract.SPEECH)
        self.assertLess(webrtc.score_of({0}), contract.SPEECH)
        self.assertGreaterEqual(webrtc.score_of({0}), contract.SURE_SILENT)
        self.assertLess(webrtc.score_of(set()), contract.SURE_SILENT)

    def test_overlapping_parts_are_joined_at_the_boundary(self):
        T = transcript.Turn
        first = [T(0, "화자1", "가"), T(595, "화자1", "경계 앞"), T(605, "화자2", "겹친 말")]
        second = [T(5, "화자1", "경계 앞"), T(15, "화자1", "겹친 말"), T(30, "화자1", "뒤")]
        rows = [{"start": 0, "keep_from": 0.0, "keep_to": 600.0}, {"start": 590, "keep_from": 600.0, "keep_to": 900.0}]
        turns, edges = transcript.join([(first, rows[0]), (second, rows[1])])
        self.assertEqual([(t.seconds, t.speaker, t.text) for t in turns],
                         [(0, "화자1#1", "가"), (595, "화자1#1", "경계 앞"), (605, "화자1#2", "겹친 말"),
                          (620, "화자1#2", "뒤")])
        self.assertIn("--- 경계 10:00 (조각 1 → 2)", edges)

    def test_part_files_are_in_number_order(self):
        folder = WORK / "parts"
        folder.mkdir(exist_ok=True)
        for n in (1, 2, 10):
            (folder / f"transcript.part{n}.md").write_text("", encoding="utf-8")
        self.assertEqual([p.name for p in transcript.part_files(folder)],
                         ["transcript.part1.md", "transcript.part2.md", "transcript.part10.md"])


class SoundCraftCut(unittest.TestCase):
    """soundcraft-cli의 답을 가짜로 두고, 남은 길이를 재고 내보내는 구간을 본다."""
    RATE = 1000

    def fake_run(self, clips: list[tuple[float, float]], calls: list[list[str]]):
        def run(args: list[str], cwd: Path) -> str:
            calls.append(args)
            if args[0] == "script" and "--inspect" in args:
                state = {"sample_rate": self.RATE, "tracks": [{"kind": "audio", "clips": [
                    {"start": round(a * self.RATE), "end": round(b * self.RATE),
                     "length": round((b - a) * self.RATE), "offset": round(a * self.RATE)}
                    for a, b in clips]}]}
                return json.dumps(state)
            if args[0] == "script":
                return "file.import_audio:" + json.dumps({"imported": [{"track": 1, "frames": 60 * self.RATE}]})
            return "soundcraft-cli test"
        return run

    def cut(self, cuts, clips):
        calls: list[list[str]] = []
        with mock.patch.object(soundcraft, "_run", self.fake_run(clips, calls)):
            done = soundcraft.cut(Path("src.wav"), WORK / "sc", cuts)
        bounce = next(c for c in calls if c[0] == "run")
        return done, bounce[bounce.index("--start") + 1:bounce.index("--start") + 4:2]

    def test_cut_at_the_very_start_bounces_from_the_first_clip(self):
        # Space Clips는 첫 조각을 제자리에 둔다: 맨 앞 2.61초를 지우면 남은 것이 2.61초에서 시작한다
        done, (start, end) = self.cut([(0.0, 2.61), (10.0, 20.0)], [(2.61, 10.0), (10.0, 50.0)])
        self.assertAlmostEqual(done.after, 47.39)
        self.assertEqual((float(start), float(end)), (2.61, 50.0))

    def test_cut_in_the_middle_bounces_from_zero(self):
        done, (start, end) = self.cut([(10.0, 20.0)], [(0.0, 10.0), (10.0, 50.0)])
        self.assertAlmostEqual(done.after, 50.0)
        self.assertEqual((float(start), float(end)), (0.0, 50.0))

    def test_a_length_that_does_not_add_up_stops(self):
        with self.assertRaises(soundcraft.SoundCraftError):
            self.cut([(10.0, 20.0)], [(0.0, 10.0), (10.0, 45.0)])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg가 없음")
class Prep(Base):
    """VAD와 SoundCraft 자리에 가짜를 둔다(판정은 Judging이 본다). 실제 SoundCraft·VAD는 손으로 시험한다."""
    tone = Audio.tone

    def fake_cut(self, src: Path, work: Path, cuts):
        work.mkdir(parents=True, exist_ok=True)
        (work / "Audio Files").mkdir()
        (work / "Audio Files/copy.wav").write_bytes(b"x")                 # SoundCraft가 남기는 원본 사본
        left = 65.0 - sum(b - a for a, b in cuts)
        wav = self.tone(str((work / "prep.wav").relative_to(WORK)), left)
        return soundcraft.Compacted(wav, 65.0, left, len(cuts) + 1, "soundcraft-cli test")

    def prep(self, *args: str, engines: bool = True, cut=None) -> tuple[int, str]:
        verdicts = [contract.Verdict("fake", "1", fake_scores())] if engines else []
        with mock.patch.object(soundcraft, "cut", cut or self.fake_cut), \
                mock.patch.object(vad_find, "judge", lambda pcm: verdicts), \
                mock.patch.object(loudness, "frame_levels", lambda pcm: fake_levels()):
            return run("prep", "inbox/Raw.mkv", *args)

    def leftovers(self) -> list[str]:
        return [p.name for p in (WORK / "inbox").iterdir() if p.name.startswith(".prep-work") or ".part." in p.name]

    def mixes(self) -> list[Path]:
        return sorted((WORK / "inbox").glob("Raw.prep.removed-*.opus"))

    def test_external_mp3_is_cut_and_the_removed_sound_waits_for_a_listener(self):
        src = self.tone("inbox/Raw.mkv")
        before = src.read_bytes()
        code, out = self.prep("--for", "external")
        self.assertEqual(code, 0, out)
        self.assertEqual(src.read_bytes(), before)
        self.assertEqual(self.leftovers(), [])
        record = prep_record.of_original(src)
        self.assertEqual(record["outputs"], ["Raw.prep.mp3"])
        run_ = record["runs"]["external"]
        self.assertEqual(len(run_["removed"]["pieces"]), 2)
        self.assertAlmostEqual(run_["after_seconds"], 65 - 8.5, delta=0.6)
        self.assertEqual(len(self.mixes()), 1)
        events = scan.run()
        self.assertTrue(any("외부 STT에 올릴 전처리본" in e for e in events), events)
        self.assertTrue(any(e.startswith("검사 필요") for e in events), events)
        self.assertFalse(any("새 음성" in e or "removed" in e and e.startswith("대기") for e in events), events)
        self.assertIn("짝이 있습니다", run("audio", "inbox/Raw.mkv")[1])
        self.assertEqual(run("audit", "inbox/Raw.mkv", "--clean", "--by", "시험")[0], 0)
        self.assertFalse(any(e.startswith("검사 필요") for e in scan.run()))

    def test_normalizing_is_decided_on_the_original_not_on_what_is_left_after_cutting(self):
        src = WORK / "inbox/Raw.mkv"                          # 65초 대부분이 아주 작고 1초만 큼: 최대-평균 약 21 dB
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                        r"aevalsrc=0.9*sin(2*PI*300*t)*between(t\,10\,11):s=16000:d=65", "-c:a", "pcm_s16le", str(src)],
                       check=True, stdin=subprocess.DEVNULL)
        original = loudness.measure(src)
        self.assertTrue(original.normalize)
        code, out = self.prep("--for", "external")            # 가짜 자르기가 남기는 것은 고른 사인파(차이 3 dB)
        self.assertEqual(code, 0, out)
        level = prep_record.of_original(src)["runs"]["external"]["level"]
        self.assertTrue(level["normalized"])
        self.assertEqual((level["mean_db"], level["max_db"]), (original.mean_db, original.max_db))

    def test_without_a_vad_engine_nothing_is_cut(self):
        self.tone("inbox/Raw.mkv")

        def never(*a):
            raise AssertionError("VAD가 없는데 SoundCraft를 불렀다")
        code, out = self.prep("--for", "external", engines=False, cut=never)
        self.assertEqual(code, 0, out)
        run_ = prep_record.of_original(WORK / "inbox/Raw.mkv")["runs"]["external"]
        self.assertIn("VAD 엔진이 없음", run_["cut"])
        self.assertNotIn("removed", run_)
        self.assertEqual(self.mixes(), [])

    def test_speech_found_in_the_removed_sound_leads_to_an_uncut_copy(self):
        self.tone("inbox/Raw.mkv")
        self.assertEqual(self.prep("--for", "external")[0], 0)
        code, out = run("audit", "inbox/Raw.mkv", "--speech", "00:01")
        self.assertEqual(code, 0, out)
        self.assertIn("--no-cut", out)
        self.assertIn("원본 00:01", out)
        code, out = self.prep("--for", "external", "--no-cut")
        self.assertEqual(code, 0, out)
        record = prep_record.of_original(WORK / "inbox/Raw.mkv")
        self.assertEqual(record["outputs"], ["Raw.prep.mp3", "Raw.prep-full.mp3"])
        self.assertEqual(record["runs"]["external"]["audit"]["result"], "speech")

    def test_a_cut_file_with_speech_in_the_removed_sound_is_never_filed(self):
        self.tone("inbox/Raw.mkv")
        self.assertEqual(self.prep("--for", "agent")[0], 0)
        run("audit", "inbox/Raw.mkv", "--speech", "00:01")
        for extra in ((), ("--unaudited",)):
            code, out = run("file", "--audio", "inbox/Raw.prep.opus", "--series", "team", "--name", "raw",
                            "--date", "2026-01-02", *extra)
            self.assertEqual(code, 2, out)
            self.assertIn("--no-cut", out)

    def test_a_different_cut_does_not_inherit_the_earlier_audit(self):
        self.tone("inbox/Raw.mkv")
        self.assertEqual(self.prep("--for", "external")[0], 0)
        self.assertEqual(run("audit", "inbox/Raw.mkv", "--clean")[0], 0)
        other = fake_scores(quiet_speech=False)                      # 엔진이 바뀌어 판정이 달라짐
        with mock.patch.object(soundcraft, "cut", self.fake_cut), \
                mock.patch.object(vad_find, "judge", lambda pcm: [contract.Verdict("other", "2", other)]), \
                mock.patch.object(loudness, "frame_levels", lambda pcm: fake_levels()):
            self.assertEqual(run("prep", "inbox/Raw.mkv", "--for", "agent")[0], 0)
        record = prep_record.of_original(WORK / "inbox/Raw.mkv")
        self.assertEqual(len(self.mixes()), 2)
        self.assertNotIn("audit", record["runs"]["agent"])
        self.assertEqual(run("file", "--audio", "inbox/Raw.prep.opus", "--series", "team", "--name", "raw",
                             "--date", "2026-01-02")[0], 2)

    def test_a_failed_conversion_leaves_no_part_file(self):
        src = self.tone("inbox/Raw.wav", 5)
        real = media.duration
        with mock.patch.object(media, "duration", lambda p: real(p) if p == src else 1.0):   # 길이가 어긋난 결과
            with self.assertRaises(media.MediaError):
                media.to_mp3(src, WORK / "inbox/Raw.out.mp3")
            with self.assertRaises(media.MediaError):
                media.to_opus(src, WORK / "inbox/Raw.out.opus")
        self.assertEqual(sorted(p.name for p in (WORK / "inbox").iterdir()), ["Raw.wav"])

    def test_a_second_target_is_added_and_the_same_one_is_not_made_twice(self):
        self.tone("inbox/Raw.mkv")
        self.assertEqual(self.prep("--for", "external")[0], 0)
        mp3 = (WORK / "inbox/Raw.prep.mp3").read_bytes()
        [mix] = self.mixes()
        removed = mix.read_bytes()
        self.assertEqual(self.prep("--for", "agent")[0], 0)
        record = prep_record.of_original(WORK / "inbox/Raw.mkv")
        self.assertEqual(sorted(record["targets"]), ["agent", "external"])
        self.assertEqual(record["outputs"], ["Raw.prep.mp3", "Raw.prep.opus"])
        self.assertEqual(self.mixes(), [mix])
        self.assertEqual(mix.read_bytes(), removed)                     # 같은 구간이면 모음을 다시 만들지 않는다
        code, out = self.prep("--for", "external")
        self.assertIn("이미 external용", out)
        self.assertEqual((WORK / "inbox/Raw.prep.mp3").read_bytes(), mp3)

    def test_a_failure_leaves_no_output_no_record_and_no_copy(self):
        self.tone("inbox/Raw.mkv")

        def broken(src, work, cuts):
            self.fake_cut(src, work, cuts)
            raise soundcraft.SoundCraftError("멈춤")
        code, out = self.prep("--for", "external", cut=broken)
        self.assertEqual(code, 1, out)
        self.assertEqual(sorted(p.name for p in (WORK / "inbox").iterdir()), ["Raw.mkv"])

    def test_unheard_removed_sound_blocks_filing_until_audited(self):
        self.tone("inbox/Raw.mkv")
        self.assertEqual(self.prep("--for", "agent")[0], 0)
        args = ("file", "--audio", "inbox/Raw.prep.opus", "--series", "team", "--name", "raw", "--date", "2026-01-02")
        code, out = run(*args)
        self.assertEqual(code, 2, out)
        self.assertIn("audit inbox/Raw.mkv", out)
        self.assertFalse((WORK / "series/team").exists())
        self.assertEqual(run("audit", "inbox/Raw.mkv", "--clean")[0], 0)
        code, out = run(*args)
        self.assertEqual(code, 0, out)
        self.assertTrue((WORK / "processing/team__2026-01-02-raw/Raw.mkv").is_file())
        self.assertFalse((WORK / "inbox/Raw.mkv").exists())
        row = store.load(WORK / "series/team/meetings/2026-01-02-raw")["audio"][0]
        self.assertEqual(row["original_name"], "Raw.mkv")
        self.assertIn("살림", row["prep"])
        self.assertEqual(row["audit"], "clean")

    def test_a_harness_that_cannot_listen_can_file_it_marked_unaudited(self):
        self.tone("inbox/Raw.mkv")
        self.assertEqual(self.prep("--for", "agent")[0], 0)
        code, out = run("file", "--audio", "inbox/Raw.prep.opus", "--series", "team", "--name", "raw",
                        "--date", "2026-01-02", "--unaudited")
        self.assertEqual(code, 0, out)
        self.assertTrue((WORK / "processing/team__2026-01-02-raw/Raw.mkv").is_file())
        self.assertEqual(store.load(WORK / "series/team/meetings/2026-01-02-raw")["audio"][0]["audit"], "미검사")

    def test_a_prepared_file_is_not_prepared_again(self):
        self.tone("inbox/Raw.prep.mp3")
        code, out = run("prep", "inbox/Raw.prep.mp3", "--for", "external")
        self.assertEqual(code, 2, out)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg가 없음")
class Chunks(Base):
    """10분이 넘는 음성: 겹치는 조각 → 회의로 넣기 → 조각 글 잇기 → 불명 모으기 → 다시 듣기 → 화자 묶기."""
    tone = Audio.tone

    def part(self, folder: Path, n: int, lines: str) -> None:
        (folder / f"transcript.part{n}.md").write_text(frontmatter.render({"kind": "transcript"}) + "\n" + lines,
                                                      encoding="utf-8")

    def test_a_long_recording_goes_through_chunks(self):
        self.tone("inbox/Long.wav", 700)
        code, out = run("audio", "inbox/Long.wav")
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(p.name for p in (WORK / "inbox").glob("*.opus")), ["Long.c01.opus", "Long.c02.opus"])
        self.assertIn("짝이 있습니다", run("audio", "inbox/Long.wav")[1])
        self.assertTrue(any("조각 1개(모두 함께)" in e for e in scan.run()))
        code, out = run("file", "--audio", "inbox/Long.c02.opus", "--series", "team", "--name", "long",
                        "--date", "2026-01-02")
        self.assertEqual(code, 2, out)                                   # c01이 빠지면 시각이 어긋난다
        self.assertIn("빠짐없이", out)
        code, out = run("file", "--audio", "inbox/Long.c02.opus", "--audio", "inbox/Long.c01.opus",
                        "--series", "team", "--name", "long", "--date", "2026-01-02")
        self.assertEqual(code, 0, out)
        folder = WORK / "series/team/meetings/2026-01-02-long"
        m = store.load(folder)
        self.assertEqual(m["duration"], "11:40")
        self.assertEqual([(r["name"], r["start"], r["keep_from"], round(r["keep_to"])) for r in m["audio"]],
                         [("Long.c01.opus", 0.0, 0.0, 600), ("Long.c02.opus", 590.0, 600.0, 700)])
        self.part(folder, 1, "[00:01] 화자1: 시작\n[09:58] 화자1: 경계 [불명]\n[10:08] 화자2: 겹침\n")
        self.part(folder, 2, "[00:08] 화자1: 경계\n[00:18] 화자2: 겹침\n[01:30] 화자1: [작은 소리: 네]\n")
        self.assertIn("알아듣지 못한 곳 2줄", run("unclear", "team/2026-01-02-long")[1])
        code, out = run("clip", "team/2026-01-02-long", "--part", "2", "--at", "01:30-01:33")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(list((folder / "relisten").glob("*.mp3"))), 1)
        run("clip", "team/2026-01-02-long", "--clean")
        self.assertFalse((folder / "relisten").exists())
        code, out = run("received", "team/2026-01-02-long")
        self.assertEqual(code, 0, out)
        self.assertIn("경계 10:00", out)
        turns, _ = transcript.parse(frontmatter.body_text(folder / "transcript.md"))
        self.assertEqual([(t.seconds, t.speaker) for t in turns],
                         [(1, "화자1#1"), (598, "화자1#1"), (608, "화자2#2"), (680, "화자1#2")])
        code, out = run("unify", "team/2026-01-02-long", "--same", "화자1#2=화자1#1", "--same", "화자1#1=화자2#2")
        self.assertEqual(code, 2, out)                                   # 사슬은 거절
        text = (folder / "transcript.md").read_text(encoding="utf-8")
        (folder / "transcript.md").write_text(text + "고친 사람이 남긴 형식 밖의 줄\n", encoding="utf-8")
        code, out = run("unify", "team/2026-01-02-long", "--same", "화자1#2=화자1#1")
        self.assertEqual(code, 1, out)                                   # 형식 밖의 줄이 사라지지 않게 멈춘다
        self.assertIn("형식 밖의 줄", (folder / "transcript.md").read_text(encoding="utf-8"))
        (folder / "transcript.md").write_text(text, encoding="utf-8")
        code, out = run("unify", "team/2026-01-02-long", "--same", "화자1#2=화자1#1")
        self.assertEqual(code, 0, out)
        self.assertEqual([s["label"] for s in store.load(folder)["speakers"]], ["화자1#1", "화자2#2"])

    def test_clip_finds_the_right_old_style_part(self):
        rows = [{"start": 0, "name": "a"}, {"start": 600, "name": "b"}]
        self.assertEqual(listen._row_at(rows, 650)["name"], "b")
        self.assertEqual(listen._row_at(rows, 10)["name"], "a")


@unittest.skipUnless(os.environ.get("MEETING_VAD_PYTHON"), "MEETING_VAD_PYTHON이 없음(실제 VAD 엔진 시험)")
@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg가 없음")
class RealVad(Base):
    def test_engines_answer_in_the_contract_shape(self):
        found = vad_find.engines()
        self.assertTrue(found, "MEETING_VAD_PYTHON에 엔진이 하나도 없음")
        src = Audio.tone(self, "tone.wav", 3)
        pcm = WORK / "tone.pcm"
        samples = loudness.decode_pcm(src, pcm)
        for v in vad_find.judge(pcm):
            self.assertEqual(len(v.scores), contract.frames(samples), v.engine)
            self.assertTrue(all(0.0 <= s <= 1.0 for s in v.scores), v.engine)


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
