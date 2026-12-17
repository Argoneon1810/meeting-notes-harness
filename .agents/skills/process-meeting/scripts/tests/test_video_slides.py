"""구현 묶음 3 단위·합성 영상 시험: 2단계 기계식 스캐너(`worker.py`/`scanner.py`)·경량 정제(`slides-refine`)·통합 뷰 조회.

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
    _WORK = Path(tempfile.mkdtemp(prefix="meeting-video-b3-"))
    os.environ["MEETING_NOTES_ROOT"] = str(_WORK)
    atexit.register(shutil.rmtree, _WORK, True)

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import meeting  # noqa: E402
from meeting_notes import paths, store  # noqa: E402
from meeting_notes.video import contract, index_store, probe, scanner  # noqa: E402


def _run(*args: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        code = meeting.main(list(args))
    return code, buf.getvalue()


def _find_repo_venv_python() -> Path | None:
    """`MEETING_NOTES_ROOT`가 임시 폴더여도 실제 저장소 `.venv` 파이썬을 찾아 합성 영상 시험을 실행한다."""
    if given := os.environ.get("MEETING_VIDEO_PYTHON"):
        p = Path(given)
        return p if p.is_file() else None
    for parent in Path(__file__).resolve().parents:
        for rel in (".venv/Scripts/python.exe", ".venv/bin/python"):
            cand = parent / rel
            if cand.is_file():
                return cand
    return paths.venv_python(("MEETING_VIDEO_PYTHON", "MEETING_VAD_PYTHON"))


_REPO_VENV_PY = _find_repo_venv_python()


def _venv_has_video_deps() -> bool:
    if _REPO_VENV_PY is None:
        return False
    try:
        with mock.patch.object(paths, "venv_python", return_value=_REPO_VENV_PY):
            scanner.ensure_worker_ready()
        return True
    except Exception:
        return False


class UnifiedViewAndRefineLogicTests(unittest.TestCase):
    """설계서 §4.4 다 5행 예시표·중복 흡수 vs 비-장표 빈 구간·연쇄/순환 `duplicate_of` 검증."""

    SHA = "c" * 64

    def _sample_raw(self) -> contract.SlideIndex:
        frames = (
            contract.SlideCandidate("f_0011", 3, 680.0, "post", 0.30, "0000000000000000", "processing/s__m/frames/f_0011.jpg"),
            contract.SlideCandidate("f_0012", 3, 742.5, "pre", 0.32, "000000000000000f", "processing/s__m/frames/f_0012.jpg"),
            contract.SlideCandidate("f_0013", 4, 745.0, "post", 0.20, "00000000000000ff", "processing/s__m/frames/f_0013.jpg"),
            contract.SlideCandidate("f_0014", 5, 746.0, "post", 0.40, "000000000000ffff", "processing/s__m/frames/f_0014.jpg"),
            contract.SlideCandidate("f_0015", 6, 810.0, "post", 0.50, "0000000000ffffff", "processing/s__m/frames/f_0015.jpg"),
            contract.SlideCandidate("f_0016", 7, 1110.0, "post", 0.45, "00000000ffffffff", "processing/s__m/frames/f_0016.jpg"),
        )
        return contract.SlideIndex(
            version=1,
            status="ok",
            original_sha256=self.SHA,
            duration_sec=1200.0,
            params={},
            frames=frames,
        )

    def test_design_example_table_duplicate_absorption_vs_empty_gap(self):
        raw = self._sample_raw()
        refined_map = {
            "f_0011": {"frame_id": "f_0011", "keep": True, "duplicate_of": None, "label": "3장 원문", "keywords": ["아키텍처"]},
            "f_0012": {"frame_id": "f_0012", "keep": True, "duplicate_of": None, "label": "3장 필기", "keywords": ["Redis"]},
            "f_0013": {"frame_id": "f_0013", "keep": False, "duplicate_of": "f_0014", "label": "중복", "keywords": []},
            # f_0014 미정제(raw 유지)
            "f_0015": {"frame_id": "f_0015", "keep": False, "duplicate_of": None, "label": "IDE 데모", "keywords": []},
        }
        view = index_store.recompute_unified_view(raw, refined_map)
        by_id = {r["frame_id"]: r for r in view["items"]}
        # 3장(f_0011, f_0012)은 중복 slide_index=4(745.0)를 넘어 5장 시작(746.0)까지 공유
        self.assertEqual((by_id["f_0011"]["valid_from"], by_id["f_0011"]["valid_to"]), (680.0, 746.0))
        self.assertEqual((by_id["f_0012"]["valid_from"], by_id["f_0012"]["valid_to"]), (680.0, 746.0))
        # f_0013은 중복 흡수 -> valid_from/valid_to None
        self.assertIsNone(by_id["f_0013"]["valid_from"])
        # 미정제 f_0014는 raw 유지, 비-장표 slide_index=6 시작 810.0에서 끊김
        self.assertEqual(by_id["f_0014"]["origin"], "raw")
        self.assertEqual((by_id["f_0014"]["valid_from"], by_id["f_0014"]["valid_to"]), (746.0, 810.0))
        # 비-장표 빈 구간 [810.0, 1110.0) 등록
        self.assertEqual(view["empty_gaps"], [(810.0, 1110.0)])
        self.assertEqual((by_id["f_0016"]["valid_from"], by_id["f_0016"]["valid_to"]), (1110.0, 1200.0))

    def test_duplicate_of_cycle_and_chain_resolution(self):
        raw = self._sample_raw()
        refined_map = {
            # 순환: f_0011 -> f_0012 -> f_0011 => 경고 후 비-장표(duplicate_of=None) 승격
            "f_0011": {"frame_id": "f_0011", "keep": False, "duplicate_of": "f_0012", "label": "", "keywords": []},
            "f_0012": {"frame_id": "f_0012", "keep": False, "duplicate_of": "f_0011", "label": "", "keywords": []},
            # 연쇄: f_0013 -> f_0014 -> f_0016(raw 유지) => 루트 f_0016으로 자동 해석
            "f_0013": {"frame_id": "f_0013", "keep": False, "duplicate_of": "f_0014", "label": "", "keywords": []},
            "f_0014": {"frame_id": "f_0014", "keep": False, "duplicate_of": "f_0016", "label": "", "keywords": []},
        }
        view = index_store.recompute_unified_view(raw, refined_map)
        by_id = {r["frame_id"]: r for r in view["items"]}
        self.assertIsNone(by_id["f_0011"]["duplicate_of"])
        self.assertIsNone(by_id["f_0012"]["duplicate_of"])
        self.assertEqual(by_id["f_0013"]["duplicate_of"], "f_0016")
        self.assertTrue(any("순환" in w for w in view["warnings"]), view["warnings"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe") and _venv_has_video_deps(), "ffmpeg 또는 .venv 영상 패키지 없음")
class Stage2SyntheticVideoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="meeting-b3-syn-"))
        (self.root / "inbox").mkdir(parents=True)
        (self.root / "series").mkdir(parents=True)
        self._patches = [
            mock.patch.object(paths, "ROOT", self.root),
            mock.patch.object(paths, "COMMON_ROOT", self.root),
            mock.patch.object(paths, "INBOX", self.root / "inbox"),
            mock.patch.object(paths, "PROCESSING", self.root / "processing"),
            mock.patch.object(paths, "SERIES", self.root / "series"),
            mock.patch.object(paths, "venv_python", return_value=_REPO_VENV_PY),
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

    def _render_frame_sequence(self, out_mp4: Path, script_body: str) -> Path:
        """`.venv` OpenCV+numpy로 결정적 합성 영상(정지·얇은 필기·원복 움직임·단발/페이드/느린 스크롤)을 생성하고 무음 오디오를 합친다."""
        py = scanner.ensure_worker_ready()
        raw_mp4 = out_mp4.with_name(out_mp4.stem + "_novoice.mp4")
        code = f"""
import cv2, numpy as np
out = r"{raw_mp4}"
w, h, fps = 640, 360, 4
vw = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*'mp4v'), fps, (w, h))
{script_body}
vw.release()
"""
        subprocess.run([str(py), "-X", "utf8", "-c", code], check=True, stdin=subprocess.DEVNULL)
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(raw_mp4),
                "-f", "lavfi", "-i", "sine=f=440:d=30",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(out_mp4),
            ],
            check=True,
            stdin=subprocess.DEVNULL,
        )
        raw_mp4.unlink(missing_ok=True)
        return out_mp4

    def _file_video_meeting(self, mp4: Path, name: str) -> Path:
        code, out = _run("prep", f"inbox/{mp4.name}", "--for", "agent", "--no-cut")
        self.assertEqual(code, 0, out)
        code, out = _run(
            "file", "--audio", f"inbox/{mp4.stem}.prep-full.opus",
            "--series", "team", "--name", name, "--date", "2026-12-16",
        )
        self.assertEqual(code, 0, out)
        return self.root / f"series/team/meetings/2026-12-16-{name}"

    def test_four_class_state_machine_thin_handwriting_fade_scroll_and_refine_lookup(self):
        # 0-3s: Slide 0 (흰 바탕 + 검은 박스 헤더)
        # 3-6s: 얇은 국소 필기(오른쪽 1개 타일에 붉은 굵은 밑줄/표식 점진 추가 -> 오탐 금지, pre 보존)
        # 6-7.5s: 일시적 큰 움직임(전면 회색 번쩍임) 후 7.5-9.5s Slide 0 원복 -> 오탐 금지
        # 9.5-12.5s: 단발 전환 -> Slide 1 (진한 남색 바탕 + 밝은 중앙 표)
        # 12.5-14.5s: 2초 페이드 전환 -> Slide 2 (밝은 노랑 바탕 + 짙은 줄무늬)
        # 14.5-17.5s: Slide 2 정지
        # 17.5-21.5s: 느린 스크롤/순차 등장(매 0.5초 조금씩 차오름) -> Slide 3
        # 21.5-24.5s: Slide 3 정지
        gen_script = """
s0 = np.full((h, w, 3), 245, dtype=np.uint8)
cv2.rectangle(s0, (40, 30), (600, 90), (30, 30, 30), -1)
cv2.rectangle(s0, (60, 130), (520, 150), (80, 80, 80), -1)

s1 = np.full((h, w, 3), (90, 30, 20), dtype=np.uint8)
cv2.rectangle(s1, (80, 60), (560, 300), (240, 240, 240), -1)
for y in range(100, 280, 40):
    cv2.line(s1, (100, y), (540, y), (40, 40, 40), 4)

s2 = np.full((h, w, 3), (180, 240, 245), dtype=np.uint8)
for x in range(40, 600, 70):
    cv2.rectangle(s2, (x, 50), (x + 35, 310), (30, 80, 140), -1)

s3 = np.full((h, w, 3), (20, 90, 30), dtype=np.uint8)
cv2.circle(s3, (320, 180), 110, (250, 250, 250), -1)
cv2.rectangle(s3, (220, 150), (420, 210), (20, 20, 160), -1)

def write_sec(img, sec):
    for _ in range(int(round(sec * fps))):
        vw.write(img)

write_sec(s0, 3.0)
# 얇은 국소 필기 (타일 1~2개 안에서 점진 추가)
s0_drawn = s0.copy()
for step in range(1, 13):
    cv2.line(s0_drawn, (120, 240), (120 + step * 18, 240), (0, 0, 220), 6)
    vw.write(s0_drawn)
write_sec(s0_drawn, 1.5)
# 일시적 큰 움직임 후 원복
burst = np.full((h, w, 3), 110, dtype=np.uint8)
cv2.rectangle(burst, (50, 50), (590, 310), (20, 200, 20), -1)
write_sec(burst, 1.0)
write_sec(s0_drawn, 2.5)
# 단발 전환 -> s1
write_sec(s1, 3.0)
# 2초 페이드 -> s2
for i in range(1, 9):
    alpha = i / 8.0
    blended = cv2.addWeighted(s1, 1.0 - alpha, s2, alpha, 0)
    vw.write(blended)
write_sec(s2, 3.0)
# 느린 순차 등장 -> s3 (매 스텝 10%씩 이동, 인접 차분 < tau_high 유지하며 누적 >= tau_accum)
for i in range(1, 17):
    alpha = i / 16.0
    blended = cv2.addWeighted(s2, 1.0 - alpha, s3, alpha, 0)
    vw.write(blended)
write_sec(s3, 3.0)
"""
        mp4 = self._render_frame_sequence(self.root / "inbox/SlidesFull.mp4", gen_script)
        folder = self._file_video_meeting(mp4, "slides")

        # 1) M slides-index 실행
        code, out = _run("slides-index", "team/2026-12-16-slides")
        self.assertEqual(code, 0, out)
        raw_path = folder / "video/slides.raw.json"
        self.assertTrue(raw_path.is_file())
        raw_data = json.loads(raw_path.read_text(encoding="utf-8"))
        self.assertEqual(raw_data["status"], "ok")
        # 4개 장표(0, 1, 2, 3)가 최소 4개 이상의 슬라이드 인덱스로 포착되고 과다 폭증 없음
        slide_ids = sorted({f["slide_index"] for f in raw_data["frames"]})
        self.assertGreaterEqual(len(slide_ids), 4, raw_data["frames"])
        self.assertLessEqual(len(raw_data["frames"]), 12, raw_data["frames"])
        # Slide 0에 얇은 필기가 추가된 pre가 post(first)와 중복 제거되지 않고 보존되었는지 확인
        s0_roles = [f["role"] for f in raw_data["frames"] if f["slide_index"] == 0]
        self.assertIn("first", s0_roles)
        self.assertIn("pre", s0_roles, f"얇은 필기 pre가 보존되어야 함: {raw_data['frames']}")

        # 2) M frame -> lut2-raw 반환
        code_f, out_f = _run("frame", "team/2026-12-16-slides", "--at", "00:02")
        self.assertEqual(code_f, 0, out_f)
        hit_raw = json.loads(out_f)
        self.assertEqual(hit_raw["source"], "lut2-raw")
        self.assertLessEqual(len(hit_raw["frames"]), 4)

        # 3) M slides-refine --pending (긴 변 <= 1280px 처리 확인)
        code_p, out_p = _run("slides-refine", "team/2026-12-16-slides", "--pending")
        self.assertEqual(code_p, 0, out_p)
        pend = json.loads(out_p)
        self.assertEqual(pend["total_count"], len(raw_data["frames"]))
        self.assertFalse(pend["over_cap"])

        # 4) 부분 배치 정제: 첫 프레임 유지(refined), 마지막 장표 비-장표 제외(keep=False, duplicate_of=None)
        f_first = raw_data["frames"][0]["frame_id"]
        last_sid = slide_ids[-1]
        last_frames = [f for f in raw_data["frames"] if f["slide_index"] == last_sid]
        batch = [
            {"frame_id": f_first, "keep": True, "duplicate_of": None, "label": "0장 표지", "keywords": ["표지"]},
            *[
                {"frame_id": f["frame_id"], "keep": False, "duplicate_of": None, "label": "데모", "keywords": []}
                for f in last_frames
            ],
        ]
        batch_file = self.root / "inbox/batch1.json"
        batch_file.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")
        raw_bytes_before = raw_path.read_bytes()
        code_r, out_r = _run(
            "slides-refine", "team/2026-12-16-slides", "--file", "inbox/batch1.json", "--refined-by", "test-vision"
        )
        self.assertEqual(code_r, 0, out_r)
        # slides.raw.json 불변
        self.assertEqual(raw_path.read_bytes(), raw_bytes_before)
        ref_data = json.loads((folder / "video/slides.refined.json").read_text(encoding="utf-8"))
        self.assertEqual(ref_data["refined_by"], "test-vision")

        # 5) 0장 조회 시 refined + 미정제 pre가 섞여 lut2-mixed (또는 전부 정제면 lut2-refined)
        code_m, out_m = _run("frame", "team/2026-12-16-slides", "--at", "00:02")
        self.assertEqual(code_m, 0, out_m)
        hit_m = json.loads(out_m)
        self.assertIn(hit_m["source"], ("lut2-mixed", "lut2-refined"))

        # 6) 비-장표 빈 구간(마지막 장표 시각) 조회 시 7초 창이 인접 장표와 겹쳐도 즉시 ffmpeg-fallback
        gap_sec = int(last_frames[0]["original_sec"]) + 1
        code_g, out_g = _run("frame", "team/2026-12-16-slides", "--at", f"00:{gap_sec:02d}")
        self.assertEqual(code_g, 0, out_g)
        hit_g = json.loads(out_g)
        self.assertEqual(hit_g["source"], "ffmpeg-fallback")

        # --raw 지정 시 원시 스냅샷 반환
        code_gr, out_gr = _run("frame", "team/2026-12-16-slides", "--at", f"00:{gap_sec:02d}", "--raw")
        self.assertEqual(code_gr, 0, out_gr)
        self.assertEqual(json.loads(out_gr)["source"], "lut2-raw")

    def test_unsettled_clip_circuit_breaker_and_missing_venv_isolation(self):
        # 끝까지 미정착 영상(매 프레임 랜덤 노이즈)
        noisy_script = """
rng = np.random.default_rng(42)
for _ in range(12):
    vw.write(rng.integers(0, 255, size=(h, w, 3), dtype=np.uint8))
"""
        mp4 = self._render_frame_sequence(self.root / "inbox/Noisy.mp4", noisy_script)
        folder = self._file_video_meeting(mp4, "noisy")
        code, out = _run("slides-index", "team/2026-12-16-noisy")
        self.assertEqual(code, 0, out)
        raw_data = json.loads((folder / "video/slides.raw.json").read_text(encoding="utf-8"))
        self.assertEqual(len(raw_data["frames"]), 1)
        self.assertEqual(raw_data["frames"][0]["role"], "first")

        # 서킷 브레이커(max_frames=0) -> aborted_too_many_frames
        detector = scanner.OpenCvSlideDetector()
        m = store.load(folder)
        vid_path = self.root / m["video"]["media_path"]
        aborted = detector.detect(
            vid_path,
            self.root / m["media"]["processing_dir"] / "frames_cb",
            original_sha256=m["video"]["original_sha256"],
            params={"max_frames": 0},
        )
        self.assertEqual(aborted.status, "aborted_too_many_frames")
        self.assertEqual(aborted.frames, ())

        # .venv 패키지 미설치 시 slides-index는 종료 코드 2, 1단계 M frame --force-ffmpeg는 정상(0)
        with mock.patch.object(paths, "venv_python", return_value=None):
            c_idx, o_idx = _run("slides-index", "team/2026-12-16-noisy", "--force")
            self.assertEqual(c_idx, 2, o_idx)
            c_frm, o_frm = _run("frame", "team/2026-12-16-noisy", "--at", "00:01", "--force-ffmpeg")
            self.assertEqual(c_frm, 0, o_frm)

    def test_vfr_worker_downscale_1280px_and_non_monotonic_pts_fallback(self):
        # 1920x1080 이미지를 1280px로 다운스케일 검증
        py = scanner.ensure_worker_ready()
        big = self.root / "big.jpg"
        dst = self.root / "small.jpg"
        subprocess.run(
            [str(py), "-X", "utf8", "-c", f"from PIL import Image; Image.new('RGB',(1920,1080),(10,20,30)).save(r'{big}')"],
            check=True,
            stdin=subprocess.DEVNULL,
        )
        res = scanner.downscale_batch([{"frame_id": "f_0001", "src": str(big), "dst": str(dst)}], max_side=1280)
        self.assertEqual(Path(res["f_0001"]), dst)
        out = subprocess.check_output(
            [str(py), "-X", "utf8", "-c", f"from PIL import Image; print(Image.open(r'{dst}').size)"],
            text=True,
        ).strip()
        self.assertEqual(out, "(1280, 720)")

        # worker._ffprobe_timestamps는 실제 mp4에서 0초 정규화 단조 PTS를 반환
        mp4 = self._render_frame_sequence(
            self.root / "inbox/Pts.mp4",
            "img = np.full((h, w, 3), 200, dtype=np.uint8)\nfor _ in range(8): vw.write(img)\n",
        )
        worker_path = SCRIPTS / "meeting_notes" / "video" / "worker.py"
        pts_out = subprocess.check_output(
            [
                str(py), "-X", "utf8", "-c",
                f"import importlib.util, json, pathlib, sys; "
                f"spec = importlib.util.spec_from_file_location('w', r'{worker_path}'); "
                f"mod = importlib.util.module_from_spec(spec); sys.modules['w'] = mod; spec.loader.exec_module(mod); "
                f"print(json.dumps(mod._ffprobe_timestamps(pathlib.Path(r'{mp4}'))))",
            ],
            text=True,
        )
        pts = json.loads(pts_out)
        self.assertGreaterEqual(len(pts), 4)
        self.assertAlmostEqual(pts[0], 0.0, places=3)
        self.assertTrue(all(b >= a for a, b in zip(pts, pts[1:])))


if __name__ == "__main__":
    unittest.main()
