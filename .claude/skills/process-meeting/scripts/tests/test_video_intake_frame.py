"""구현 묶음 2 단위·통합 시험: 경로 계층·외부 STT 승계·통일 미디어 생명주기·`M frame`·`M slides-probe`·`M media-purge`.

실행: `python -B -X utf8 -m unittest discover -s .agents/skills/process-meeting/scripts/tests`
"""
from __future__ import annotations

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

if not os.environ.get("MEETING_NOTES_ROOT"):
    _WORK = Path(tempfile.mkdtemp(prefix="meeting-video-b2-"))
    os.environ["MEETING_NOTES_ROOT"] = str(_WORK)
    atexit.register(shutil.rmtree, _WORK, True)

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import meeting  # noqa: E402
from meeting_notes import (  # noqa: E402
    frontmatter,
    media_lifecycle,
    pairing,
    paths,
    prep_record,
    scan,
    store,
)
from meeting_notes.video import lut1, probe  # noqa: E402


def _run(*args: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        code = meeting.main(list(args))
    return code, buf.getvalue()


class PathsAndProbeParsingTests(unittest.TestCase):
    def test_audio_suffixes_include_extra_video_formats(self):
        for ext in (".mp4", ".mkv", ".mov", ".webm", ".avi"):
            self.assertIn(ext, paths.AUDIO_SUFFIXES)

    def test_common_root_skips_git_when_env_set_and_resolves_worktree_otherwise(self):
        with mock.patch.dict(os.environ, {"MEETING_NOTES_ROOT": "/tmp/custom"}, clear=False):
            with mock.patch.object(paths.subprocess, "run") as mrun:
                self.assertEqual(paths._common_root(Path("/tmp/custom")), Path("/tmp/custom"))
                mrun.assert_not_called()

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "mainrepo"
            wt = repo / ".worktrees" / "wt1"
            (repo / ".git").mkdir(parents=True)
            wt.mkdir(parents=True)
            fake = subprocess.CompletedProcess(
                ["git"], 0, stdout=str(repo / ".git") + "\n", stderr=""
            )
            env_without = {k: v for k, v in os.environ.items() if k != "MEETING_NOTES_ROOT"}
            with mock.patch.dict(os.environ, env_without, clear=True), \
                    mock.patch.object(paths.subprocess, "run", return_value=fake) as mrun:
                got = paths._common_root(wt)
            self.assertEqual(got, repo.resolve())
            self.assertEqual(mrun.call_args.kwargs["cwd"], wt)

    def test_inside_and_relative_with_split_common_root(self):
        with tempfile.TemporaryDirectory() as td:
            common = Path(td) / "common"
            wt = common / ".worktrees" / "w1"
            (common / "inbox").mkdir(parents=True)
            (common / "processing").mkdir(parents=True)
            wt.mkdir(parents=True)
            with mock.patch.object(paths, "ROOT", wt), \
                    mock.patch.object(paths, "COMMON_ROOT", common), \
                    mock.patch.object(paths, "INBOX", common / "inbox"), \
                    mock.patch.object(paths, "PROCESSING", common / "processing"):
                p_in = paths.inside(Path("inbox/a.mp4"))
                p_pr = paths.inside(Path("processing/s__m/a.mp4"))
                self.assertEqual(p_in, (common / "inbox/a.mp4").resolve())
                self.assertEqual(p_pr, (common / "processing/s__m/a.mp4").resolve())
                self.assertEqual(paths.relative(p_in), "inbox/a.mp4")
                self.assertEqual(paths.relative(p_pr), "processing/s__m/a.mp4")
                with self.assertRaises(ValueError):
                    paths.inside(Path("../outside.txt"))

    def test_venv_python_invalid_env_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_py = root / ".venv" / "Scripts" / "python.exe"
            fake_py.parent.mkdir(parents=True)
            fake_py.write_text("stub", encoding="utf-8")
            with mock.patch.object(paths, "ROOT", root), \
                    mock.patch.object(paths, "COMMON_ROOT", root):
                with mock.patch.dict(os.environ, {"MEETING_VIDEO_PYTHON": str(root / "missing.exe")}, clear=False):
                    self.assertIsNone(paths.venv_python(("MEETING_VIDEO_PYTHON",)))
                clean_env = {
                    k: v for k, v in os.environ.items()
                    if k not in ("MEETING_VIDEO_PYTHON", "MEETING_VAD_PYTHON")
                }
                with mock.patch.dict(os.environ, clean_env, clear=True):
                    self.assertEqual(paths.venv_python(), fake_py)

    def test_probe_filter_parsers_and_hint_classifier(self):
        self.assertAlmostEqual(probe.parse_ssim_all("n:1 Y:0.99 U:1.0 V:1.0 All:0.9923 (21.1)"), 0.9923)
        self.assertAlmostEqual(probe.parse_yavg("lavfi.signalstats.YAVG=15.30\n"), 15.30)
        self.assertEqual(probe.classify_hint(0.8, 0.05), "slides")
        self.assertEqual(probe.classify_hint(0.2, 0.05), "non-slides")
        self.assertEqual(probe.classify_hint(0.5, 0.05), "borderline")
        self.assertEqual(probe.classify_hint(0.8, 0.01), "borderline")
        self.assertEqual(probe.classify_hint(None, None), "borderline")

    def test_measure_pair_ssim_normalizes_pts_for_seeked_streams(self):
        captured: list[list[str]] = []

        def fake_ff(args: list[str], *, want_stderr: bool = False, timeout: int = 180) -> str:
            captured.append(args)
            return "SSIM Y:0.95 U:0.99 V:0.99 All:0.965000 (14.5)\n"

        with mock.patch.object(probe, "_run_ffmpeg", side_effect=fake_ff):
            got = probe._measure_pair_ssim(Path("x.mp4"), 33.28, 34.28)
        self.assertAlmostEqual(got, 0.965)
        fc = captured[0][captured[0].index("-filter_complex") + 1]
        self.assertEqual(fc.count("setpts=PTS-STARTPTS"), 2)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg가 없음")
class Bundle2EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="meeting-b2-e2e-"))
        (self.root / "inbox").mkdir(parents=True)
        (self.root / "series").mkdir(parents=True)
        self._patches = [
            mock.patch.object(paths, "ROOT", self.root),
            mock.patch.object(paths, "COMMON_ROOT", self.root),
            mock.patch.object(paths, "INBOX", self.root / "inbox"),
            mock.patch.object(paths, "PROCESSING", self.root / "processing"),
            mock.patch.object(paths, "SERIES", self.root / "series"),
            mock.patch("commands.prep.INBOX", self.root / "inbox"),
            mock.patch("commands.intake.INBOX", self.root / "inbox"),
            mock.patch("meeting_notes.pairing.INBOX", self.root / "inbox"),
            mock.patch("meeting_notes.scan.INBOX", self.root / "inbox"),
            mock.patch("meeting_notes.store.SERIES", self.root / "series"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_video(self, rel: str, duration: float = 5.0, color: str = "blue", with_edges: bool = False) -> Path:
        dst = self.root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        vf = f"color=c={color}:s=320x180:d={duration}"
        if with_edges:
            # 고대비 격자 무늬로 Canny 에지 밀도 확보
            vf = f"testsrc2=s=320x180:d={duration}:r=2,tpad=stop_mode=clone:stop_duration=0"
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", vf,
                "-f", "lavfi", "-i", f"sine=f=440:d={duration}",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(dst),
            ],
            check=True,
            stdin=subprocess.DEVNULL,
        )
        return dst

    def _make_audio(self, rel: str, duration: float = 4.0) -> Path:
        dst = self.root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=f=440:d={duration}", str(dst)],
            check=True,
            stdin=subprocess.DEVNULL,
        )
        return dst

    def _write_external_md(self, name: str, source_name: str, duration: str = "00:05") -> Path:
        md = self.root / "inbox" / name
        head = frontmatter.render(
            {
                "kind": "transcript",
                "origin": "external",
                "title": "테스트",
                "date": "2026-12-16",
                "duration": duration,
                "source_name": source_name,
                "source_hash": "0" * 64,
                "status": "needs-speakers",
            }
        )
        md.write_text(head + "\n[00:01] 화자1: 안녕하세요\n", encoding="utf-8")
        return md

    def _write_complete_docs(self, folder: Path) -> None:
        m = store.load(folder)
        m["status"] = "needs-summary"
        m["speakers"] = [{"label": "화자1", "person": "철수", "confirmed": True}]
        store.save(folder, m)
        for kind, body in (
            ("transcript", "[00:01] 철수: 안녕하세요 테스트입니다\n"),
            ("timeline", "### [00:01~00:01] 시작\n- 안녕하세요 [00:01]\n"),
            ("minutes", "## 주요 토픽\n`테스트`\n\n## 다음 할 일\n- 없음\n\n## 결정된 것\n- 없음\n\n## 주요 주제\n- 테스트 [00:01]\n"),
            ("review", "## 확인이 필요한 곳\n- 없음\n"),
        ):
            p = folder / store.DOCUMENTS[kind]
            p.write_text(frontmatter.render(store.fields(folder, kind)) + "\n" + body, encoding="utf-8")

    def test_external_exact_stem_and_fuzzy_stem_key_and_ambiguous_reject(self):
        self._make_video("inbox/Lecture.mp4", 5.0)
        code, out = _run("prep", "inbox/Lecture.mp4", "--for", "external", "--no-cut")
        self.assertEqual(code, 0, out)
        # 1차: 정확 stem 일치(Lecture.prep-full.txt -> targets["external:full"] Lecture.prep-full.mp3)
        md = self._write_external_md("Lecture.prep-full.md", "Lecture.prep-full.txt", "00:05")
        matched = pairing.find_for_transcript(md)
        self.assertIsNotNone(matched)
        self.assertEqual(matched[0].name, "Lecture.mp4")
        self.assertEqual(matched[2], "external:full")

        # 2차: stem_key + TOLERANCE 매칭 (외부 도구가 날짜 꼬리를 붙인 경우)
        md2 = self._write_external_md("Lecture_20261216.md", "Lecture_20261216.txt", "00:05")
        matched2 = pairing.find_for_transcript(md2)
        self.assertIsNotNone(matched2)
        self.assertEqual(matched2[2], "external:full")

        # 복수 external 실행 겹침 시 거절
        rec_p = prep_record.path_for(self.root / "inbox/Lecture.mp4")
        rec = json.loads(rec_p.read_text(encoding="utf-8"))
        rec["runs"]["external"] = {**rec["runs"]["external:full"], "after_seconds": 5.0}
        rec["targets"]["external"] = ["Lecture.prep.mp3"]
        rec_p.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ValueError):
            pairing.find_for_transcript(md2)

        # --prep-run으로 모호성 해소하여 편입 성공
        code, out = _run(
            "file", "--md", "inbox/Lecture_20261216.md", "--prep-run", "external:full",
            "--series", "team", "--name", "lec", "--date", "2026-12-16",
        )
        self.assertEqual(code, 0, out)
        folder = self.root / "series/team/meetings/2026-12-16-lec"
        m = store.load(folder)
        self.assertEqual(m["video"]["prep_run"], "external:full")
        self.assertEqual(m["media"]["state"], "active")
        self.assertTrue((self.root / "processing/team__2026-12-16-lec/Lecture.mp4").is_file())
        self.assertFalse((self.root / "inbox/Lecture.mp4").exists())

    def test_direct_video_external_and_m_audio_video_identity_and_pure_audio(self):
        # 외부 STT 직접 업로드(--md --video)
        self._make_video("inbox/Direct.mp4", 4.0)
        self._write_external_md("Direct.md", "Direct.txt", "00:04")
        code, out = _run(
            "file", "--md", "inbox/Direct.md", "--video", "inbox/Direct.mp4",
            "--series", "team", "--name", "direct", "--date", "2026-12-16",
        )
        self.assertEqual(code, 0, out)
        m = store.load(self.root / "series/team/meetings/2026-12-16-direct")
        self.assertEqual(m["video"]["cuts_id"], "identity")
        self.assertIsNone(m["video"]["prep_run"])
        self.assertTrue(m["media"]["has_video"])

        # M audio 비전처리 영상 경로 (길이 차 > TOLERANCE 2초)
        self._make_video("inbox/NonPrep.mp4", 8.0)
        code, out = _run("audio", "inbox/NonPrep.mp4")
        self.assertEqual(code, 0, out)
        code, out = _run(
            "file", "--audio", "inbox/NonPrep.opus",
            "--series", "team", "--name", "nonprep", "--date", "2026-12-16",
        )
        self.assertEqual(code, 0, out)
        m2 = store.load(self.root / "series/team/meetings/2026-12-16-nonprep")
        self.assertEqual(m2["video"]["cuts_id"], "identity")
        self.assertIsNone(m2["video"]["prep_run"])
        self.assertTrue((self.root / "processing/team__2026-12-16-nonprep/NonPrep.mp4").is_file())

        # 순수 음성: processing/ 이동 적용, video 미생성, M frame 종료 코드 2
        self._make_audio("inbox/Pure.wav", 12.0)
        self.assertEqual(_run("audio", "inbox/Pure.wav")[0], 0)
        code, out = _run(
            "file", "--audio", "inbox/Pure.opus",
            "--series", "team", "--name", "pure", "--date", "2026-12-16",
        )
        self.assertEqual(code, 0, out)
        m3 = store.load(self.root / "series/team/meetings/2026-12-16-pure")
        self.assertFalse(m3["media"]["has_video"])
        self.assertNotIn("video", m3)
        code_f, out_f = _run("frame", "team/2026-12-16-pure", "--at", "00:01")
        self.assertEqual(code_f, 2, out_f)

    def test_duplicate_owner_and_multi_original_and_rollbacks(self):
        self._make_audio("inbox/A.wav", 3.0)
        self._make_audio("inbox/B.wav", 7.0)
        self.assertEqual(_run("audio", "inbox/A.wav")[0], 0)
        self.assertEqual(_run("audio", "inbox/B.wav")[0], 0)
        # 복수 서로 다른 원본 거절
        code, out = _run(
            "file", "--audio", "inbox/A.opus", "--audio", "inbox/B.opus",
            "--series", "team", "--name", "two", "--date", "2026-12-16",
        )
        self.assertEqual(code, 1, out)
        self.assertTrue((self.root / "inbox/A.wav").is_file())
        self.assertFalse((self.root / "series/team/meetings/2026-12-16-two").exists())

        # PermissionError 선행 이동 롤백(반쪽 회의 폴더 0)
        with mock.patch("meeting_notes.media_lifecycle.move_new", side_effect=PermissionError("locked")):
            code, out = _run(
                "file", "--audio", "inbox/A.opus",
                "--series", "team", "--name", "perm", "--date", "2026-12-16",
            )
        self.assertEqual(code, 1, out)
        self.assertTrue((self.root / "inbox/A.wav").is_file())
        self.assertFalse((self.root / "series/team/meetings/2026-12-16-perm").exists())
        self.assertFalse((self.root / "processing/team__2026-12-16-perm").exists())

        # 3단계 store.create 실패 시 2단계 이동 파일 INBOX 원복
        with mock.patch("meeting_notes.store.create", side_effect=OSError("disk full")):
            code, out = _run(
                "file", "--audio", "inbox/A.opus",
                "--series", "team", "--name", "fail3", "--date", "2026-12-16",
            )
        self.assertEqual(code, 1, out)
        self.assertTrue((self.root / "inbox/A.wav").is_file())
        self.assertFalse((self.root / "processing/team__2026-12-16-fail3").exists())

        # 3단계 원복 중 파일 잠금(OSError) 발생 시 회의 폴더를 rmtree로 영구 삭제하지 않고 보존
        orig_rename = Path.rename
        orig_save = store.save
        save_calls = [0]

        def fail_second_save(folder_p: Path, data: dict):
            save_calls[0] += 1
            if save_calls[0] == 2:
                raise OSError("save failed")
            return orig_save(folder_p, data)

        def fail_rollback_rename(self_p: Path, target_p: Path):
            if self_p.name == "A.opus" and target_p.parent.name == "inbox":
                raise OSError("locked during rollback")
            return orig_rename(self_p, target_p)

        with mock.patch("meeting_notes.store.save", side_effect=fail_second_save), \
                mock.patch.object(Path, "rename", fail_rollback_rename):
            code, out = _run(
                "file", "--audio", "inbox/A.opus",
                "--series", "team", "--name", "lockrb", "--date", "2026-12-16",
            )
        self.assertEqual(code, 1, out)
        preserved = self.root / "series/team/meetings/2026-12-16-lockrb/source/A.opus"
        self.assertTrue(preserved.is_file(), "원복 실패 시 파일이 영구 삭제되지 않고 보존되어야 함")
        self.assertIn("보존했습니다", out)
        shutil.move(str(preserved), str(self.root / "inbox/A.opus"))
        shutil.rmtree(self.root / "series/team/meetings/2026-12-16-lockrb", ignore_errors=True)

        # 정상 편입 후 동일 해시 원본 재편입 거절
        a_bytes = (self.root / "inbox/A.wav").read_bytes()
        self.assertEqual(
            _run("file", "--audio", "inbox/A.opus", "--series", "team", "--name", "ok1", "--date", "2026-12-16")[0],
            0,
        )
        (self.root / "inbox/A_dup.wav").write_bytes(a_bytes)
        self._write_external_md("A_dup.md", "A_dup.txt", "00:03")
        code, out = _run(
            "file", "--md", "inbox/A_dup.md", "--video", "inbox/A_dup.wav",
            "--series", "team", "--name", "dup", "--date", "2026-12-16",
        )
        self.assertEqual(code, 1, out)
        self.assertIn("보관 중", out)

    def test_move_rename_and_rollback_and_audit_in_processing(self):
        self._make_video("inbox/Mov.mp4", 4.0)
        self.assertEqual(_run("prep", "inbox/Mov.mp4", "--for", "agent", "--no-cut")[0], 0)
        self.assertEqual(
            _run(
                "file", "--audio", "inbox/Mov.prep-full.opus",
                "--series", "alpha", "--name", "first", "--date", "2026-12-16",
            )[0],
            0,
        )
        # M move 정상 동반 이름 변경
        code, out = _run("move", "alpha/2026-12-16-first", "--series", "beta", "--name", "second")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.root / "processing/beta__2026-12-16-second/Mov.mp4").is_file())
        self.assertFalse((self.root / "processing/alpha__2026-12-16-first").exists())
        m = store.load(self.root / "series/beta/meetings/2026-12-16-second")
        self.assertEqual(m["media"]["processing_dir"], "processing/beta__2026-12-16-second")
        self.assertEqual(m["video"]["media_path"], "processing/beta__2026-12-16-second/Mov.mp4")

        # M move 중 rename_processing_dir 내부 store.save 실패 시 processing/ 이름과 회의 폴더 모두 원복
        orig_save = store.save
        calls = [0]

        def fail_on_lifecycle_save(folder_p: Path, data: dict):
            calls[0] += 1
            if calls[0] == 2:
                raise OSError("save fail after processing rename")
            return orig_save(folder_p, data)

        with mock.patch("meeting_notes.store.save", side_effect=fail_on_lifecycle_save):
            code, out = _run("move", "beta/2026-12-16-second", "--series", "gamma", "--name", "third")
        self.assertEqual(code, 1, out)
        self.assertTrue((self.root / "series/beta/meetings/2026-12-16-second").is_dir())
        self.assertTrue((self.root / "processing/beta__2026-12-16-second/Mov.mp4").is_file())
        self.assertFalse((self.root / "processing/gamma__2026-12-16-third").exists())

        # processing/ 안의 원본에 대한 audit 호출 허용(잘린 조각이 없으므로 종료 0)
        code, out = _run("audit", "processing/beta__2026-12-16-second/Mov.mp4", "--clean")
        self.assertEqual(code, 0, out)

    def test_frame_probe_done_scan_purge_and_restore_lifecycle(self):
        self._make_video("inbox/Clip.mp4", 5.0, with_edges=True)
        self.assertEqual(_run("prep", "inbox/Clip.mp4", "--for", "agent", "--no-cut")[0], 0)
        self.assertEqual(
            _run(
                "file", "--audio", "inbox/Clip.prep-full.opus",
                "--series", "team", "--name", "clip", "--date", "2026-12-16",
            )[0],
            0,
        )
        folder = self.root / "series/team/meetings/2026-12-16-clip"

        # 1) M frame 단건 폴백 + 캐시 재사용 + frame-lookups.jsonl
        code, out = _run("frame", "team/2026-12-16-clip", "--at", "00:02")
        self.assertEqual(code, 0, out)
        hit = json.loads(out)
        self.assertEqual(hit["source"], "ffmpeg-fallback")
        self.assertTrue(hit["is_integer_stamp"])
        self.assertEqual(hit["frames"][0]["original_sec"], 2.5)
        jpg = self.root / hit["frames"][0]["file"]
        self.assertTrue(jpg.is_file())
        mtime1 = jpg.stat().st_mtime_ns
        code2, _ = _run("frame", "team/2026-12-16-clip", "--at", "00:02")
        self.assertEqual(code2, 0)
        self.assertEqual(jpg.stat().st_mtime_ns, mtime1)
        log_lines = (folder / "video/frame-lookups.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log_lines), 2)

        # 2) M slides-probe 샘플링 및 --record
        code, out = _run("slides-probe", "team/2026-12-16-clip")
        self.assertEqual(code, 0, out)
        pr = json.loads(out)
        self.assertIn(pr["hint"], ("slides", "non-slides", "borderline"))
        self.assertGreaterEqual(len(pr["samples"]), 1)
        code, out = _run(
            "slides-probe", "team/2026-12-16-clip", "--record",
            "--decided-by", "auto-probe", "--is-slides", "true", "--hint", pr["hint"], "--reason", "테스트",
        )
        self.assertEqual(code, 0, out)
        self.assertTrue((folder / "video/probe-decision.json").is_file())

        # 3) M status --set done -> purge_pending (자동 삭제 금지) + 기처리 회의(media 없음) 하위 호환
        self._write_complete_docs(folder)
        code, out = _run("status", "team/2026-12-16-clip", "--set", "done", "--user-reviewed")
        self.assertEqual(code, 0, out)
        self.assertIn("정리 허락 대기", out)
        self.assertEqual(store.load(folder)["media"]["state"], "purge_pending")
        self.assertTrue((self.root / "processing/team__2026-12-16-clip/Clip.mp4").is_file())

        legacy = store.create("team", "legacy", "2026-12-15", "옛회의", "external", "00:05")
        self._write_complete_docs(legacy)
        code_l, out_l = _run("status", "team/2026-12-15-legacy", "--set", "done", "--user-reviewed")
        self.assertEqual(code_l, 0, out_l)
        self.assertNotIn("정리 허락 대기", out_l)
        self.assertNotIn("media", store.load(legacy))

        # 4) M scan report_processing 멱등성 & main(not meeting_dirs()) 오탐 방지
        ev1 = scan.run()
        ev2 = scan.run()
        self.assertEqual(ev1, ev2)
        self.assertTrue(any("정리 허락 대기" in e for e in ev1), ev1)
        with mock.patch("meeting_notes.scan.meeting_dirs", return_value=[]):
            ev_main = scan.run()
        self.assertTrue(any("meetings 브랜치에서 확인" in e for e in ev_main), ev_main)
        self.assertFalse(any(e.startswith("고아 처리 폴더:") for e in ev_main), ev_main)

        # 5) M media-purge 실패 경로(비-0 종료·폴더 잔존·send2trash 미설치) -> 영구 삭제 금지 & 종료 코드 2
        fake_py = self.root / "fake_py.exe"
        fake_py.write_text("stub", encoding="utf-8")
        with mock.patch.object(paths, "venv_python", return_value=fake_py):
            # 비-0 종료 (Windows FOFX_RECYCLEONDELETE 용량 초과 시뮬레이션)
            fail_proc = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"COM error HRESULT")
            with mock.patch.object(media_lifecycle, "_run_trash_subprocess", return_value=fail_proc):
                c_err, o_err = _run("media-purge", "--done")
            self.assertEqual(c_err, 2, o_err)
            self.assertTrue((self.root / "processing/team__2026-12-16-clip/Clip.mp4").is_file())

            # 종료 코드 0이나 폴더 잔존 시 영구 삭제 금지 + 종료 코드 2
            noop_proc = subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")
            with mock.patch.object(media_lifecycle, "_run_trash_subprocess", return_value=noop_proc):
                c_left, o_left = _run("media-purge", "team/2026-12-16-clip")
            self.assertEqual(c_left, 2, o_left)
            self.assertTrue((self.root / "processing/team__2026-12-16-clip/Clip.mp4").is_file())

            # 성공 시(모의 휴지통 폴더로 이동)
            trash_bin = self.root / "_mock_recycle"
            def fake_trash(py: Path, target_dir: Path):
                trash_bin.mkdir(exist_ok=True)
                shutil.move(str(target_dir), str(trash_bin / target_dir.name))
                return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

            with mock.patch.object(media_lifecycle, "_run_trash_subprocess", side_effect=fake_trash):
                c_ok, o_ok = _run("media-purge", "--done")
            self.assertEqual(c_ok, 0, o_ok)
            self.assertEqual(store.load(folder)["media"]["state"], "trashed")

        # 6) trashed 상태에서 M frame -> 종료 코드 2 안내
        c_tr, o_tr = _run("frame", "team/2026-12-16-clip", "--at", "00:02")
        self.assertEqual(c_tr, 2, o_tr)
        self.assertIn("OS 휴지통", o_tr)

        # 7) 휴지통에서 원래 경로로 복원 -> scan은 읽기 전용(state 여전히 trashed), M frame이 active 재동기화
        shutil.move(str(trash_bin / "team__2026-12-16-clip"), str(self.root / "processing/team__2026-12-16-clip"))
        ev_rest = scan.run()
        self.assertTrue(any("복원 감지" in e for e in ev_rest), ev_rest)
        self.assertEqual(store.load(folder)["media"]["state"], "trashed")  # scan은 절대 수정 안 함
        c_re, o_re = _run("frame", "team/2026-12-16-clip", "--at", "00:02")
        self.assertEqual(c_re, 0, o_re)
        self.assertEqual(store.load(folder)["media"]["state"], "active")


if __name__ == "__main__":
    unittest.main()
