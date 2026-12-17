"""1단계 오프셋 LUT 도메인·`soundcraft.py` 실측 클립·`probe.py`·`prep.py` 단위 시험.

실행: `python -B -X utf8 -m unittest discover -s .agents/skills/process-meeting/scripts/tests`
"""
from __future__ import annotations

import atexit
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
    _WORK = Path(tempfile.mkdtemp(prefix="meeting-video-lut1-"))
    os.environ["MEETING_NOTES_ROOT"] = str(_WORK)
    atexit.register(shutil.rmtree, _WORK, True)
SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import meeting  # noqa: E402
from meeting_notes import loudness, paths, prep_record, silence, soundcraft  # noqa: E402
from meeting_notes.vad import contract as vad_contract  # noqa: E402
from meeting_notes.vad import find as vad_find  # noqa: E402
from meeting_notes.video import contract, lut1, probe  # noqa: E402

# 실제 soundcraft-cli 0.21.0 --inspect --compact 출력 샘플(12초 48kHz, 4구간 절단)
SOUNDCRAFT_0210_SAMPLE = {
    "sample_rate": 48000,
    "tracks": [
        {
            "kind": "audio",
            "clips": [
                {"start": 72000, "end": 156000, "length": 84000, "offset": 72000, "muted": False},
                {"start": 156000, "end": 284400, "length": 128400, "offset": 246000, "muted": False},
                {"start": 284400, "end": 369216, "length": 84816, "offset": 447984, "muted": False},
                {"start": 999999, "end": 1000500, "length": 501, "offset": 999999, "muted": True},
            ],
        }
    ],
}
SAMPLE_CUTS = [(0.0, 1.5), (3.25, 5.125), (7.8, 9.333), (11.1, 12.0)]


class Lut1PureDomainTests(unittest.TestCase):
    SHA = "a" * 64

    def test_build_from_soundcraft_0210_sample_and_leading_silence_d0143(self):
        clips = [
            soundcraft.RawClip(c["start"], c["end"], c["length"], c["offset"])
            for c in SOUNDCRAFT_0210_SAMPLE["tracks"][0]["clips"]
            if not c["muted"]
        ]
        cid = prep_record.cuts_id(SAMPLE_CUTS)
        lut = lut1.build_from_clips(
            clips,
            sample_rate=48000,
            first_start=72000,
            original_sha256=self.SHA,
            cuts_id=cid,
            cuts=SAMPLE_CUTS,
        )
        self.assertEqual(len(lut.segments), 3)
        self.assertEqual(lut.segments[0].kept_start, 0.0)
        self.assertEqual(lut.segments[0].kept_end, 1.75)
        self.assertEqual(lut.segments[0].orig_start, 1.5)
        self.assertEqual(lut.segments[0].shift, 1.5)
        self.assertEqual(lut.segments[1].kept_start, 1.75)
        self.assertEqual(lut.segments[1].kept_end, 4.425)
        self.assertEqual(lut.segments[1].orig_start, 5.125)
        self.assertEqual(lut.segments[1].shift, 3.375)

        # 맨 앞 무음 절단(D0143 회귀): 전처리 00:00 → 원본 1.500초
        r0 = lut1.to_original(lut, "00:00")
        self.assertTrue(r0.is_integer_stamp)
        self.assertAlmostEqual(r0.orig_sec, 1.5, places=3)

        # 두 번째 세그먼트 중간 지점
        r1 = lut1.to_original(lut, "00:02.500")
        self.assertFalse(r1.is_integer_stamp)
        self.assertAlmostEqual(r1.orig_sec, 5.875, places=3)

        # 세 번째 세그먼트 + 직렬화 왕복
        reloaded = lut1.OffsetLut.from_dict(lut.to_dict())
        r2 = lut1.to_original(reloaded, "00:05")
        self.assertAlmostEqual(r2.orig_sec, 9.333 + (5.0 - 4.425), places=3)

    def test_five_plus_cuts_bisect_and_part_start_and_av_offset(self):
        rate = 1000
        # 6개 절단 구간 → 6개 생존 클립
        cuts = [(0.0, 2.0), (5.0, 8.0), (12.0, 15.0), (20.0, 25.0), (30.0, 34.0), (40.0, 42.0)]
        raw_orig = [(2.0, 5.0), (8.0, 12.0), (15.0, 20.0), (25.0, 30.0), (34.0, 40.0), (42.0, 50.0)]
        clips = []
        cursor = 2000  # first_start = 2.0s
        for oa, ob in raw_orig:
            length = round((ob - oa) * rate)
            clips.append(soundcraft.RawClip(cursor, cursor + length, length, round(oa * rate)))
            cursor += length
        lut = lut1.build_from_clips(
            clips,
            sample_rate=rate,
            first_start=2000,
            original_sha256=self.SHA,
            cuts_id=prep_record.cuts_id(cuts),
            cuts=cuts,
            av_offset_sec=0.25,
            video_pts_offset_sec=-0.1,
        )
        self.assertEqual(len(lut.segments), 6)
        self.assertAlmostEqual(lut.total_kept_duration, 31.0, places=3)
        # 조각 시작(part_start=10.0) + 로컬 00:05.500 = 전처리 15.5s → 4번째 세그먼트 [12, 17) (shift=+13.0) + av 0.25
        res = lut1.to_original(lut, "00:05.500", part_start=10.0)
        self.assertAlmostEqual(res.kept_sec, 15.5, places=3)
        self.assertAlmostEqual(res.orig_sec, 28.75, places=3)
        self.assertEqual(lut.video_pts_offset_sec, -0.1)

    def test_identity_lut_and_margin_clamp_and_out_of_range(self):
        lut = lut1.build_identity(
            120.0,
            original_sha256=self.SHA,
            av_offset_sec=-0.2,
            video_pts_offset_sec=0.05,
        )
        self.assertEqual(lut.cuts_id, "identity")
        # 0초 하한 클램프 (0.0 + (-0.2) -> 0.0)
        self.assertEqual(lut1.to_original(lut, "00:00").orig_sec, 0.0)
        # 끝 시각 margin_sec(1.0초) 이내 클램프
        clamped = lut1.to_original(lut, "02:00.800")
        self.assertTrue(clamped.clamped)
        self.assertAlmostEqual(clamped.kept_sec, 120.0, places=3)
        # margin 초과 시 실패
        with self.assertRaises(ValueError):
            lut1.to_original(lut, "02:02.000")
        with self.assertRaises(ValueError):
            lut1.to_original(lut, -1.0)

    def test_parse_timestamp_formats(self):
        self.assertEqual(lut1.parse_timestamp("12:34"), (754.0, True))
        self.assertEqual(lut1.parse_timestamp("01:12:34"), (4354.0, True))
        self.assertEqual(lut1.parse_timestamp("754"), (754.0, True))
        self.assertEqual(lut1.parse_timestamp("12:34.500"), (754.5, False))
        self.assertEqual(lut1.parse_timestamp("01:12:34.500"), (4354.5, False))
        self.assertEqual(lut1.parse_timestamp("754.0"), (754.0, False))
        self.assertEqual(lut1.parse_timestamp("181:23"), (181 * 60 + 23.0, True))
        for bad in ("", "-5", "12:65", "01:60:00", "abc"):
            with self.assertRaises(ValueError, msg=bad):
                lut1.parse_timestamp(bad)

    def test_integrity_and_validation_errors(self):
        lut = lut1.build_identity(10.0, original_sha256=self.SHA)
        lut1.verify_integrity(lut, expected_sha256=self.SHA, expected_cuts_id="identity")
        with self.assertRaises(ValueError):
            lut1.verify_integrity(lut, expected_sha256="b" * 64)
        with self.assertRaises(ValueError):
            lut1.verify_integrity(lut, expected_cuts_id="12345678")

        # 비연속 클립 거부
        non_contig = [
            soundcraft.RawClip(0, 1000, 1000, 0),
            soundcraft.RawClip(1500, 2500, 1000, 2000),
        ]
        with self.assertRaises(ValueError):
            lut1.build_from_clips(non_contig, 1000, 0, original_sha256=self.SHA, cuts_id="12345678")

        # plan.cuts 여집합 불일치 거부
        clips = [
            soundcraft.RawClip(0, 2000, 2000, 0),
            soundcraft.RawClip(2000, 4000, 2000, 5000),
        ]
        with self.assertRaises(ValueError):
            lut1.build_from_clips(
                clips, 1000, 0, original_sha256=self.SHA, cuts_id="12345678", cuts=[(1.0, 2.0)]
            )

        # unordered input은 자동 start 정렬 후 정상 생성
        reversed_clips = list(reversed(clips))
        ok = lut1.build_from_clips(
            reversed_clips, 1000, 0, original_sha256=self.SHA, cuts_id="12345678", cuts=[(2.0, 5.0)]
        )
        self.assertEqual(ok.segments[0].kept_start, 0.0)
        self.assertEqual(ok.segments[1].shift, 3.0)

    def test_prep_record_lut1_of_and_contract_validators(self):
        rec = {"runs": {"agent": {"lut1": {"version": 1}}}}
        self.assertEqual(prep_record.lut1_of(rec, "agent"), {"version": 1})
        self.assertIsNone(prep_record.lut1_of(rec, "external"))

        pr = contract.validate_probe_report(
            {
                "version": 1,
                "original_sha256": self.SHA,
                "decided_by": "auto-probe",
                "decided_at": "2026-12-16T10:00:00+09:00",
                "is_slides": True,
                "hint": "slides",
                "metrics": {"sample_count": 8, "static_ratio": 0.875, "edge_density": 0.064},
                "reason": "PPT 확인",
            }
        )
        self.assertTrue(pr.is_slides)
        with self.assertRaises(ValueError):
            contract.validate_refine_batch(
                [{"frame_id": "f_0001", "keep": False, "duplicate_of": "f_0001"}],
                {"f_0001"},
            )


class SoundcraftClipSpansTests(unittest.TestCase):
    def test_soundcraft_populates_clip_spans_when_offset_length_present(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)

            def fake_run(args: list[str], cwd: Path) -> str:
                if args[0] == "script" and "--inspect" in args:
                    return json.dumps(SOUNDCRAFT_0210_SAMPLE)
                if args[0] == "script":
                    return "file.import_audio:" + json.dumps({"imported": [{"track": 1, "frames": 12 * 48000}]})
                return "soundcraft-cli 0.21.0"

            with mock.patch.object(soundcraft, "_run", fake_run):
                done = soundcraft.cut(Path("in.mp4"), work, SAMPLE_CUTS)
            self.assertEqual(done.clips, 3)
            self.assertEqual(len(done.clip_spans), 3)
            self.assertEqual(done.sample_rate, 48000)
            self.assertEqual(done.first_start, 72000)
            self.assertEqual(done.clip_spans[1].offset, 246000)

    def test_soundcraft_returns_empty_clip_spans_when_offset_missing(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)

            def fake_run(args: list[str], cwd: Path) -> str:
                if args[0] == "script" and "--inspect" in args:
                    return json.dumps(
                        {
                            "sample_rate": 1000,
                            "tracks": [{"kind": "audio", "clips": [{"start": 0, "end": 50000}]}],
                        }
                    )
                if args[0] == "script":
                    return "file.import_audio:" + json.dumps({"imported": [{"track": 1, "frames": 60000}]})
                return "soundcraft-cli test"

            with mock.patch.object(soundcraft, "_run", fake_run):
                done = soundcraft.cut(Path("in.wav"), work, [(50.0, 60.0)])
            self.assertEqual(done.clips, 1)
            self.assertEqual(done.clip_spans, ())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg가 없음")
class VideoPrepLut1IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="meeting-lut1-int-"))
        (self.root / "inbox").mkdir(parents=True)
        (self.root / "series").mkdir(parents=True)
        self._patches = [
            mock.patch.object(paths, "ROOT", self.root),
            mock.patch.object(paths, "COMMON_ROOT", self.root),
            mock.patch.object(paths, "INBOX", self.root / "inbox"),
            mock.patch.object(paths, "PROCESSING", self.root / "processing"),
            mock.patch.object(paths, "SERIES", self.root / "series"),
            mock.patch("commands.prep.INBOX", self.root / "inbox"),
            mock.patch("meeting_notes.pairing.INBOX", self.root / "inbox"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_video(self, name: str, duration: int = 5) -> Path:
        dst = self.root / "inbox" / name
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"color=c=blue:s=160x90:d={duration}",
                "-f", "lavfi", "-i", f"sine=f=440:d={duration}",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(dst),
            ],
            check=True,
            stdin=subprocess.DEVNULL,
        )
        return dst

    def _make_audio(self, name: str, duration: int = 5) -> Path:
        dst = self.root / "inbox" / name
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"sine=f=440:d={duration}",
                str(dst),
            ],
            check=True,
            stdin=subprocess.DEVNULL,
        )
        return dst

    def test_probe_has_video_and_stream_offsets(self):
        vid = self._make_video("clip.mp4", 3)
        aud = self._make_audio("voice.wav", 3)
        self.assertTrue(probe.has_video(vid))
        self.assertFalse(probe.has_video(aud))
        offs = probe.stream_offsets(vid)
        self.assertIsInstance(offs, probe.StreamOffsets)
        self.assertAlmostEqual(offs.av_offset_sec, offs.audio_start_time - offs.video_start_time, places=5)

    def test_prep_video_no_cut_and_plan_cuts_empty_writes_identity_lut1(self):
        vid = self._make_video("nocut.mp4", 4)
        code = meeting.main(["prep", "inbox/nocut.mp4", "--for", "agent", "--no-cut"])
        self.assertEqual(code, 0)
        rec = prep_record.of_original(vid)
        lut_dict = prep_record.lut1_of(rec, "agent:full")
        self.assertIsNotNone(lut_dict)
        self.assertEqual(lut_dict["cuts_id"], "identity")
        self.assertIn("av_offset_sec", lut_dict)
        self.assertIn("video_pts_offset_sec", lut_dict)

        # VAD 실행 후 plan.cuts == [] 경로도 항등 LUT 기록
        vid2 = self._make_video("emptycuts.mp4", 7)
        fake_plan = silence.Plan(cuts=[], maybe_speech=[], floor_db=-40.0, total=7.0)
        with mock.patch.object(vad_find, "judge", lambda pcm: [vad_contract.Verdict("fake", "1", [1.0] * 100)]), \
                mock.patch.object(loudness, "frame_levels", lambda pcm: [-20.0] * 100), \
                mock.patch.object(silence, "decide", lambda levels, scores: fake_plan):
            code2 = meeting.main(["prep", "inbox/emptycuts.mp4", "--for", "agent"])
        self.assertEqual(code2, 0)
        rec2 = prep_record.of_original(vid2)
        self.assertEqual(prep_record.lut1_of(rec2, "agent")["cuts_id"], "identity")

    def test_prep_video_cut_missing_clip_spans_fails_loud(self):
        vid = self._make_video("missing_spans.mp4", 5)
        fake_plan = silence.Plan(cuts=[(0.0, 1.0)], maybe_speech=[], floor_db=-40.0, total=5.0)

        def fake_cut_no_spans(src: Path, work: Path, cuts):
            work.mkdir(parents=True, exist_ok=True)
            wav = self._make_audio("tmp_missing.wav", 4)
            target = work / "prep.wav"
            shutil.move(str(wav), str(target))
            return soundcraft.Compacted(target, 5.0, 4.0, 1, "soundcraft-cli test")

        with mock.patch.object(vad_find, "judge", lambda pcm: [vad_contract.Verdict("fake", "1", [1.0] * 100)]), \
                mock.patch.object(loudness, "frame_levels", lambda pcm: [-20.0] * 100), \
                mock.patch.object(silence, "decide", lambda levels, scores: fake_plan), \
                mock.patch.object(soundcraft, "cut", fake_cut_no_spans):
            code = meeting.main(["prep", "inbox/missing_spans.mp4", "--for", "agent"])
        self.assertEqual(code, 1)
        self.assertIsNone(prep_record.of_original(vid))

    def test_prep_video_cut_writes_measured_lut1(self):
        vid = self._make_video("cut_ok.mp4", 6)
        cuts = [(0.0, 1.0), (3.0, 4.0)]
        fake_plan = silence.Plan(cuts=cuts, maybe_speech=[], floor_db=-40.0, total=6.0)

        def fake_cut_with_spans(src: Path, work: Path, req_cuts):
            work.mkdir(parents=True, exist_ok=True)
            wav = self._make_audio("tmp_cut_ok.wav", 4)
            target = work / "prep.wav"
            shutil.move(str(wav), str(target))
            spans = (
                soundcraft.RawClip(1000, 3000, 2000, 1000),
                soundcraft.RawClip(3000, 5000, 2000, 4000),
            )
            return soundcraft.Compacted(
                target, 6.0, 4.0, 2, "soundcraft-cli 0.21.0",
                clip_spans=spans, sample_rate=1000, first_start=1000,
            )

        with mock.patch.object(vad_find, "judge", lambda pcm: [vad_contract.Verdict("fake", "1", [1.0] * 100)]), \
                mock.patch.object(loudness, "frame_levels", lambda pcm: [-20.0] * 100), \
                mock.patch.object(silence, "decide", lambda levels, scores: fake_plan), \
                mock.patch.object(soundcraft, "cut", fake_cut_with_spans):
            code = meeting.main(["prep", "inbox/cut_ok.mp4", "--for", "agent"])
        self.assertEqual(code, 0)
        rec = prep_record.of_original(vid)
        lut_dict = prep_record.lut1_of(rec, "agent")
        self.assertIsNotNone(lut_dict)
        self.assertEqual(lut_dict["cuts_id"], prep_record.cuts_id(cuts))
        self.assertEqual(len(lut_dict["segments"]), 2)
        self.assertEqual(lut_dict["segments"][0]["shift"], 1.0)
        self.assertEqual(lut_dict["segments"][1]["shift"], 2.0)

    def test_prep_pure_audio_omits_lut1(self):
        aud = self._make_audio("pure.wav", 3)
        code = meeting.main(["prep", "inbox/pure.wav", "--for", "agent", "--no-cut"])
        self.assertEqual(code, 0)
        rec = prep_record.of_original(aud)
        self.assertIsNone(prep_record.lut1_of(rec, "agent:full"))


if __name__ == "__main__":
    unittest.main()
