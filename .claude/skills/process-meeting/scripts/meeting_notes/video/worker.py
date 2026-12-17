"""`.venv` 격리 실행 2단계 영상 스캔·다운스케일 워커.

의존성: `opencv-python-headless`, `numpy`, `Pillow`, `imagehash` (프로젝트 `.venv` 전용).
호출 형식:
- `worker.py check`
- `worker.py scan <video_path> <work_frames_dir> <params_json>`
- `worker.py downscale <pairs_json> <max_side>`
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PARAMS = {
    "fps": 2,
    "width": 320,
    "height": 180,
    "tau_low": 0.015,
    "tau_high": 0.08,
    "tau_accum": 0.16,
    "t_stable": 1.0,
    "dhash_max": 2,
    "max_tile_diff_dup": 0.04,
    "max_frames_per_hour": 600,
}

ROLE_PRIORITY = {"first": 0, "post": 0, "last": 1, "pre": 2}


def _import_deps():
    missing = []
    mods = {}
    for mod_name, pkg_name in (
        ("cv2", "opencv-python-headless"),
        ("numpy", "numpy"),
        ("PIL", "Pillow"),
        ("imagehash", "imagehash"),
    ):
        try:
            mods[mod_name] = __import__(mod_name)
        except Exception:
            missing.append(pkg_name)
    if missing:
        return None, missing
    from PIL import Image  # noqa: WPS433

    mods["Image"] = Image
    return mods, []


def _ffprobe_timestamps(video_path: Path) -> list[float]:
    """VFR/B-frame 폴백: 비디오 스트림 패킷 PTS를 정렬·0초 정규화한다(없으면 best_effort_timestamp_time)."""
    for entries, key_group, field in (
        ("packet=pts_time", "packets", "pts_time"),
        ("frame=best_effort_timestamp_time", "frames", "best_effort_timestamp_time"),
    ):
        p = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", entries,
                "-of", "json",
                str(video_path),
            ],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=180,
        )
        if p.returncode != 0:
            continue
        try:
            data = json.loads(p.stdout.decode("utf-8", "replace"))
        except ValueError:
            continue
        vals: list[float] = []
        for row in data.get(key_group, []):
            raw = row.get(field)
            if raw is None or str(raw).upper() == "N/A":
                continue
            try:
                vals.append(float(raw))
            except (TypeError, ValueError):
                continue
        if vals:
            if key_group == "packets":
                vals.sort()
            t0 = vals[0]
            return [max(0.0, v - t0) for v in vals]
    return []


def _tile_diffs(np, g1, g2):
    """`8x6` 타일 격자(48개 타일, 각 30x40)의 `0.5*MAD + 0.5*(1 - SSIM)` 배열 shape `(6, 8)`."""
    h, w = g1.shape
    th, tw = h // 6, w // 8
    a = g1[: th * 6, : tw * 8].reshape(6, th, 8, tw).transpose(0, 2, 1, 3)
    b = g2[: th * 6, : tw * 8].reshape(6, th, 8, tw).transpose(0, 2, 1, 3)
    mad = np.mean(np.abs(a - b), axis=(2, 3))
    mu1 = np.mean(a, axis=(2, 3))
    mu2 = np.mean(b, axis=(2, 3))
    da = a - mu1[:, :, None, None]
    db = b - mu2[:, :, None, None]
    var1 = np.mean(da * da, axis=(2, 3))
    var2 = np.mean(db * db, axis=(2, 3))
    cov = np.mean(da * db, axis=(2, 3))
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    num = (2.0 * mu1 * mu2 + c1) * (2.0 * cov + c2)
    den = (mu1 * mu1 + mu2 * mu2 + c1) * (var1 + var2 + c2)
    ssim = np.clip(num / np.maximum(den, 1e-12), -1.0, 1.0)
    return 0.5 * mad + 0.5 * np.clip(1.0 - ssim, 0.0, 1.0)


def _tile_weights(np, ema):
    weights = np.ones((6, 8), dtype=np.float32)
    center_med = float(np.median(ema[1:5, 2:6]))
    thresh = max(0.04, 3.0 * center_med)
    border = np.zeros((6, 8), dtype=bool)
    border[0, :] = True
    border[5, :] = True
    border[:, 0] = True
    border[:, 7] = True
    weights[border & (ema > thresh)] = 0.1
    return weights


def _compare_pair(np, g1, g2, weights) -> tuple[float, float]:
    td = _tile_diffs(np, g1, g2)
    weighted = float(np.sum(td * weights) / np.sum(weights))
    unatt = td[weights >= 0.99]
    max_tile = float(np.max(unatt)) if unatt.size else float(np.max(td))
    return weighted, max_tile


@dataclass
class _Sample:
    t: float
    gray: object          # float32 (180, 320) in [0, 1]
    gray_u8: object       # uint8 (180, 320)
    bgr: object | None    # 원본 해상도 BGR 프레임(링버퍼 참조 해제 시 None)


@dataclass
class _Candidate:
    temp_file: Path
    slide_index: int
    original_sec: float
    role: str
    change_score: float
    dhash_obj: object
    dhash_hex: str
    gray: object


def _iter_video_samples(cv2, np, video_path: Path, dt: float, width: int, height: int):
    """VFR-safe 2fps 샘플 제너레이터: `CAP_PROP_POS_MSEC` 우선, 비단조 시 1회 재시작 후 ffprobe PTS 폴백."""
    def _decode(pts_override: list[float] | None):
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise RuntimeError(f"영상을 열지 못했습니다: {video_path}")
        try:
            idx = 0
            t0: float | None = None
            prev_raw_t = -1.0
            last_sample_t: float | None = None
            last_t = 0.0
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                if pts_override is not None:
                    if idx < len(pts_override):
                        t = pts_override[idx]
                    else:
                        t = last_t + (dt / 10.0)
                else:
                    pos_ms = float(cap.get(cv2.CAP_PROP_POS_MSEC))
                    if idx == 0:
                        t0 = max(0.0, pos_ms / 1000.0)
                        t = 0.0
                    else:
                        if pos_ms <= 0.0:
                            return False, last_t
                        t = (pos_ms / 1000.0) - (t0 or 0.0)
                        if t <= prev_raw_t:
                            return False, last_t
                prev_raw_t = t
                last_t = t
                if last_sample_t is None or (t - last_sample_t) >= dt - 1e-6:
                    small = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
                    gray_u8 = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                    gray_f = gray_u8.astype(np.float32) / 255.0
                    yield _Sample(t=round(t, 3), gray=gray_f, gray_u8=gray_u8, bgr=frame)
                    last_sample_t = t
                idx += 1
            return True, last_t
        finally:
            cap.release()

    # 1차: CAP_PROP_POS_MSEC 직접 시도
    gen = _decode(None)
    fallback_needed = False
    last_t = 0.0
    try:
        while True:
            sample = next(gen)
            last_t = sample.t
            yield ("sample", sample)
    except StopIteration as stop:
        ok, last_t = stop.value
        if not ok:
            fallback_needed = True

    if fallback_needed:
        pts = _ffprobe_timestamps(video_path)
        if not pts:
            raise RuntimeError("VFR 타임스탬프(CAP_PROP_POS_MSEC 및 ffprobe PTS)를 읽지 못했습니다.")
        yield ("restart", None)
        gen2 = _decode(pts)
        try:
            while True:
                sample = next(gen2)
                last_t = sample.t
                yield ("sample", sample)
        except StopIteration as stop:
            _, last_t = stop.value

    yield ("eof", last_t)


def _trim_ring_buffer(keep_samples: list[_Sample | None], all_seen: list[_Sample]) -> None:
    """상태 머신이 현재 참조 중인 최대 5장 이내 샘플만 원본 해상도 BGR을 유지한다."""
    keep_ids = {id(s) for s in keep_samples if s is not None}
    for s in all_seen:
        if id(s) not in keep_ids:
            s.bgr = None
    all_seen[:] = [s for s in all_seen if id(s) in keep_ids]


def _scan(video_path: Path, work_dir: Path, raw_params: dict) -> dict:
    mods, missing = _import_deps()
    if missing:
        return {"error": f"필수 패키지 누락: {', '.join(missing)}", "missing": missing}
    cv2, np, Image, imagehash = mods["cv2"], mods["numpy"], mods["Image"], mods["imagehash"]

    params = {**DEFAULT_PARAMS, **(raw_params or {})}
    fps = float(params["fps"])
    dt = 1.0 / fps
    width, height = int(params["width"]), int(params["height"])
    tau_low = float(params["tau_low"])
    tau_high = float(params["tau_high"])
    tau_accum = float(params["tau_accum"])
    t_stable = float(params["t_stable"])
    k_steps = max(1, int(math.ceil(t_stable / dt)))
    dhash_max = int(params["dhash_max"])
    max_tile_dup = float(params["max_tile_diff_dup"])
    max_per_hour = float(params["max_frames_per_hour"])
    explicit_limit = params.get("max_frames")

    work_dir.mkdir(parents=True, exist_ok=True)
    # 전체 길이는 ffprobe로 선조회해 서킷 브레이커 상한 계산
    dur_probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(video_path)],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=30,
    )
    est_dur = 0.0
    if dur_probe.returncode == 0:
        try:
            est_dur = float(dur_probe.stdout.decode("utf-8", "replace").strip())
        except ValueError:
            est_dur = 0.0
    frame_limit = int(explicit_limit) if explicit_limit is not None else max(20, math.ceil((max(est_dur, 1.0) / 3600.0) * max_per_hour))

    def _reset_state():
        return {
            "ema": np.zeros((6, 8), dtype=np.float32),
            "candidates": [],
            "seq": 0,
            "mode": "INIT",
            "slide_index": 0,
            "first_sample": None,
            "prev_sample": None,
            "init_buf": [],
            "first_A": None,
            "last_A": None,
            "last_static": None,
            "static_run": 0,
            "prev_A_last": None,
            "prev_first_A": None,
            "prev_last_static": None,
            "stable_buf": [],
            "ring": [],
        }

    st = _reset_state()

    def _emit(role: str, slide_index: int, sample: _Sample, score: float) -> bool:
        st["seq"] += 1
        if len(st["candidates"]) + 1 > frame_limit:
            return False
        tmp = work_dir / f"raw_{st['seq']:06d}.jpg"
        if sample.bgr is not None:
            cv2.imwrite(str(tmp), sample.bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        else:
            cv2.imwrite(str(tmp), sample.gray_u8, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        dh = imagehash.dhash(Image.fromarray(sample.gray_u8))
        st["candidates"].append(
            _Candidate(
                temp_file=tmp,
                slide_index=slide_index,
                original_sec=round(sample.t, 3),
                role=role,
                change_score=round(float(score), 4),
                dhash_obj=dh,
                dhash_hex=str(dh),
                gray=sample.gray,
            )
        )
        return True

    def _active_refs() -> list[_Sample | None]:
        return [
            st["first_sample"] if st["mode"] == "INIT" else None,
            st["prev_sample"],
            st["init_buf"][0] if st["init_buf"] else None,
            st["first_A"],
            st["last_A"],
            st["last_static"],
            st["prev_A_last"],
            st["prev_first_A"],
            st["prev_last_static"],
            st["stable_buf"][0] if st["stable_buf"] else None,
        ]

    aborted = False
    duration_sec = est_dur
    for kind, payload in _iter_video_samples(cv2, np, video_path, dt, width, height):
        if kind == "restart":
            for c in st["candidates"]:
                c.temp_file.unlink(missing_ok=True)
            st = _reset_state()
            continue
        if kind == "eof":
            duration_sec = max(est_dur, float(payload or 0.0))
            break

        cur: _Sample = payload
        st["ring"].append(cur)
        if st["first_sample"] is None:
            st["first_sample"] = cur
            st["prev_sample"] = cur
            st["init_buf"] = [cur]
            _trim_ring_buffer(_active_refs(), st["ring"])
            continue

        prev: _Sample = st["prev_sample"]
        td = _tile_diffs(np, prev.gray, cur.gray)
        st["ema"] = 0.9 * st["ema"] + 0.1 * td
        weights = _tile_weights(np, st["ema"])
        d = float(np.sum(td * weights) / np.sum(weights))

        if st["mode"] == "INIT":
            if d < tau_low:
                if not st["init_buf"]:
                    st["init_buf"] = [prev]
                st["init_buf"].append(cur)
                if len(st["init_buf"]) >= k_steps + 1:
                    f0 = st["init_buf"][0]
                    if not _emit("first", 0, f0, 0.0):
                        aborted = True
                        break
                    st["mode"] = "STABLE"
                    st["slide_index"] = 0
                    st["first_A"] = f0
                    st["last_A"] = cur
                    st["last_static"] = cur
                    st["static_run"] = 0
                    st["init_buf"] = []
            else:
                st["init_buf"] = []
        elif st["mode"] == "STABLE":
            if d >= tau_high:
                st["mode"] = "UNSTABLE"
                st["prev_A_last"] = st["last_A"]
                st["prev_first_A"] = st["first_A"]
                st["prev_last_static"] = st["last_static"]
                st["stable_buf"] = []
            else:
                st["last_A"] = cur
                if d < tau_low:
                    st["static_run"] += 1
                    accum, _ = _compare_pair(np, st["first_A"].gray, cur.gray, weights)
                    if accum >= tau_accum and st["static_run"] >= k_steps:
                        if not _emit("pre", st["slide_index"], st["last_static"], accum):
                            aborted = True
                            break
                        st["slide_index"] += 1
                        if not _emit("post", st["slide_index"], cur, accum):
                            aborted = True
                            break
                        st["first_A"] = cur
                        st["last_A"] = cur
                        st["last_static"] = cur
                        st["static_run"] = 0
                    elif accum < tau_accum:
                        st["last_static"] = cur
                else:
                    st["static_run"] = 0
        else:  # UNSTABLE
            if d < tau_low:
                if not st["stable_buf"]:
                    st["stable_buf"].append(prev)
                st["stable_buf"].append(cur)
                if len(st["stable_buf"]) >= k_steps + 1:
                    first_b = st["stable_buf"][0]
                    score, _ = _compare_pair(np, st["prev_A_last"].gray, first_b.gray, weights)
                    if score >= tau_high:
                        if not _emit("pre", st["slide_index"], st["prev_A_last"], score):
                            aborted = True
                            break
                        st["slide_index"] += 1
                        if not _emit("post", st["slide_index"], first_b, score):
                            aborted = True
                            break
                        st["mode"] = "STABLE"
                        st["first_A"] = first_b
                        st["last_A"] = cur
                        st["last_static"] = cur
                        st["static_run"] = 0
                    else:
                        st["mode"] = "STABLE"
                        st["first_A"] = st["prev_first_A"]
                        st["last_A"] = cur
                        st["last_static"] = st["prev_last_static"]
                        st["static_run"] = 0
                    st["stable_buf"] = []
            else:
                st["stable_buf"] = []

        st["prev_sample"] = cur
        _trim_ring_buffer(_active_refs(), st["ring"])

    # 종료 시 처리
    if not aborted:
        if st["mode"] == "INIT":
            if st["first_sample"] is not None and not _emit("first", 0, st["first_sample"], 0.0):
                aborted = True
        elif st["mode"] == "STABLE" and st["last_A"] is not None:
            if not _emit("last", st["slide_index"], st["last_A"], 0.0):
                aborted = True
        elif st["mode"] == "UNSTABLE" and st["prev_A_last"] is not None:
            if not _emit("last", st["slide_index"], st["prev_A_last"], 0.0):
                aborted = True

    if aborted:
        for c in st["candidates"]:
            c.temp_file.unlink(missing_ok=True)
        return {
            "status": "aborted_too_many_frames",
            "duration_sec": round(duration_sec, 3),
            "params": {k: params[k] for k in DEFAULT_PARAMS if k != "max_frames_per_hour"},
            "frames": [],
        }

    # 보수적 기계 중복 제거: dhash <= dhash_max AND diff < tau_low AND max_tile_diff < max_tile_dup
    final_weights = _tile_weights(np, st["ema"])
    kept: list[_Candidate] = []
    for cand in st["candidates"]:
        if not kept:
            kept.append(cand)
            continue
        prev_c = kept[-1]
        ham = int(prev_c.dhash_obj - cand.dhash_obj)
        if ham <= dhash_max:
            pair_diff, max_td = _compare_pair(np, prev_c.gray, cand.gray, final_weights)
            if pair_diff < tau_low and max_td < max_tile_dup:
                if ROLE_PRIORITY[cand.role] < ROLE_PRIORITY[prev_c.role]:
                    prev_c.temp_file.unlink(missing_ok=True)
                    kept[-1] = cand
                else:
                    cand.temp_file.unlink(missing_ok=True)
                continue
        kept.append(cand)

    out_frames: list[dict] = []
    for i, c in enumerate(kept, start=1):
        fid = f"f_{i:04d}"
        final_jpg = work_dir / f"{fid}.jpg"
        os.replace(c.temp_file, final_jpg)
        out_frames.append(
            {
                "frame_id": fid,
                "slide_index": c.slide_index,
                "original_sec": c.original_sec,
                "role": c.role,
                "change_score": c.change_score,
                "dhash": c.dhash_hex,
                "file": str(final_jpg),
            }
        )

    return {
        "status": "ok",
        "duration_sec": round(duration_sec, 3),
        "params": {k: params[k] for k in DEFAULT_PARAMS if k != "max_frames_per_hour"},
        "frames": out_frames,
    }


def _downscale(pairs_json: Path, max_side: int) -> dict:
    mods, missing = _import_deps()
    if missing:
        return {"error": f"필수 패키지 누락: {', '.join(missing)}", "missing": missing}
    Image = mods["Image"]
    pairs = json.loads(pairs_json.read_text(encoding="utf-8"))
    results: dict[str, str] = {}
    for item in pairs:
        fid = str(item["frame_id"])
        src = Path(item["src"])
        dst = Path(item["dst"])
        with Image.open(src) as im:
            w, h = im.size
            if max(w, h) <= max_side:
                results[fid] = str(src)
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.is_file() and dst.stat().st_size > 0:
                results[fid] = str(dst)
                continue
            scale = max_side / float(max(w, h))
            nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
            resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
            part = dst.with_name(dst.stem + ".part.jpg")
            resized.save(part, format="JPEG", quality=88)
            os.replace(part, dst)
            results[fid] = str(dst)
    return {"ok": True, "paths": results}


def main(argv: list[str]) -> int:
    if not argv:
        print(json.dumps({"error": "명령이 없습니다(check|scan|downscale)"}))
        return 1
    cmd = argv[0]
    if cmd == "check":
        mods, missing = _import_deps()
        if missing:
            print(json.dumps({"ok": False, "missing": missing}))
            return 2
        print(json.dumps({"ok": True, "versions": {
            "cv2": mods["cv2"].__version__,
            "PIL": mods["PIL"].__version__,
            "numpy": mods["numpy"].__version__,
        }}))
        return 0
    if cmd == "scan" and len(argv) >= 4:
        res = _scan(Path(argv[1]), Path(argv[2]), json.loads(argv[3]))
        print(json.dumps(res, ensure_ascii=False))
        return 0 if "error" not in res else 1
    if cmd == "downscale" and len(argv) >= 3:
        res = _downscale(Path(argv[1]), int(argv[2]))
        print(json.dumps(res, ensure_ascii=False))
        return 0 if "error" not in res else 1
    print(json.dumps({"error": f"잘못된 인자입니다: {argv}"}))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
