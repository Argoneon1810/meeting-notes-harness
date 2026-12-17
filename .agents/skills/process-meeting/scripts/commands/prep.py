"""전처리: 원본 녹음에서 말이 아닌 곳을 걷어 내고(판정은 `silence`, 편집은 SoundCraft),
음압 차이가 크면 정규화해서 외부 STT용 mp3나 에이전트 받아쓰기용 Opus(10분 조각)를 만든다. 두 용도의 규칙은 같다.

원본은 건드리지 않는다. 결과는 원본 옆(`inbox/`)에, 잘라 낸 것을 이은 `<원본>.prep.removed-<구간 지문>.opus`와 함께 남고,
무엇을 했는지는 `<원본>.prep.json`에 남는다. 받아쓴 글의 시각은 전처리본의 시각이다.
VAD 엔진이 없으면 자르지 않는다(작은 목소리를 자르는 것보다 길이를 덜 줄이는 편이 낫다).
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from meeting_notes import loudness, media, pairing, prep_record, silence, soundcraft, transcript
from meeting_notes.files import sha256
from meeting_notes.paths import AUDIO_SUFFIXES, INBOX, inside, relative
from meeting_notes.vad import find as vad
from meeting_notes.video import lut1, probe

WORK_PREFIX = ".prep-work-"      # inbox 안의 임시 자리. SoundCraft가 원본 오디오의 사본을 두므로 끝나면 지운다


def _plan(pcm: Path, no_cut: bool) -> tuple[silence.Plan | None, dict]:
    if no_cut:
        return None, {"cut": "자르지 않음(--no-cut)"}
    verdicts = vad.judge(pcm)
    if not verdicts:
        return None, {"cut": "자르지 않음: VAD 엔진이 없음(.venv에 webrtcvad-wheels나 Silero를 갖추면 자름)"}
    plan = silence.decide(loudness.frame_levels(pcm), [v.scores for v in verdicts])
    return plan, {"cut": silence.SETTINGS, "engines": {v.engine: v.version for v in verdicts},
                  "floor_db": None if plan.floor_db is None else round(plan.floor_db, 1)}


def _check(src: Path, a) -> tuple[dict | None, int | None]:
    if src.suffix.lower() not in AUDIO_SUFFIXES or prep_record.TAG in src.stem:
        print(f"전처리할 원본 녹음이 아닙니다: {src.name}")
        return None, 2
    previous = prep_record.of_original(src)
    if previous is None and prep_record.path_for(src).exists():
        print(f"{relative(prep_record.path_for(src))}이 이 원본의 기록이 아닙니다(이름이나 크기가 다름). 덮지 않습니다.")
        return None, 2
    run_key = prep_record.key(a.target, a.no_cut)
    if previous and run_key in previous.get("targets", {}):
        print(f"이미 {run_key}용으로 전처리했습니다: {', '.join(previous['targets'][run_key])}")
        return None, 0
    pair = pairing.find(src) if previous is None else None
    if pair and pair.verdict == "paired":
        print(f"전처리하지 않음 — 짝이 있습니다. {pair.reason}")
        return None, 0
    if pair and pair.verdict == "ambiguous" and not a.user_says_new:
        print(f"전처리하지 않음 — 짝인지 애매합니다. {pair.reason}\n"
              "사용자에게 묻고, 새 녹음이라고 답하면 --user-says-new를 붙입니다.")
        return None, 3
    return previous or {}, None


def do_prep(a) -> int:
    src = inside(Path(a.file))
    previous, stop = _check(src, a)
    if stop is not None:
        return stop
    run_key = prep_record.key(a.target, a.no_cut)
    stem = src.stem + prep_record.TAG + (f"-{prep_record.FULL}" if a.no_cut else "")
    work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=INBOX))
    made: list[Path] = []
    try:
        pcm = work / "audio.pcm"
        loudness.decode_pcm(src, pcm)
        plan, judged = _plan(pcm, a.no_cut)
        run: dict = {**judged}
        body, before = src, media.duration(src)
        orig_sha = sha256(src)
        is_video = probe.has_video(src)
        offsets = probe.stream_offsets(src) if is_video else None
        if offsets is not None and abs(offsets.av_offset_sec) > lut1.AV_OFFSET_WARN_SEC:
            print(f"경고: 오디오·비디오 시작 시각 차이({offsets.av_offset_sec:+.3f}초)가 {lut1.AV_OFFSET_WARN_SEC}초를 넘습니다.")
        done: soundcraft.Compacted | None = None
        if plan and plan.cuts:
            done = soundcraft.cut(src, work / "soundcraft", plan.cuts)
            body = done.wav
            run["edit"] = f"{done.version}: {soundcraft.SETTINGS}"
            cid = prep_record.cuts_id(plan.cuts)
            removed = INBOX / f"{stem}{prep_record.REMOVED}-{cid}.opus"
            earlier = next((r for r in (previous or {}).get("runs", {}).values()
                            if r.get("removed", {}).get("file") == removed.name), None)
            if earlier and removed.exists():   # 다른 용도로 같은 구간을 잘라 만든 모음(이름에 구간의 지문이 있다)을 다시 쓴다
                run["removed"] = earlier["removed"]
                if earlier.get("audit"):
                    run["audit"] = earlier["audit"]
            else:
                run["removed"] = {"file": removed.name, "pieces": media.removed_mix(pcm, plan.cuts, removed)}
                made.append(removed)
            run["maybe_speech"] = [[round(silence.to_kept_time(x, plan.cuts), 2),
                                    round(silence.to_kept_time(y, plan.cuts), 2)] for x, y in plan.maybe_speech]
            if is_video and offsets is not None:
                if not done.clip_spans or done.sample_rate <= 0:
                    raise soundcraft.SoundCraftError(
                        "영상 전처리 결과에서 1단계 LUT 생성용 클립 좌표(offset/length)를 읽지 못했습니다."
                    )
                run["lut1"] = lut1.build_from_clips(
                    done.clip_spans,
                    done.sample_rate,
                    done.first_start,
                    original_sha256=orig_sha,
                    cuts_id=cid,
                    cuts=plan.cuts,
                    av_offset_sec=offsets.av_offset_sec,
                    video_pts_offset_sec=offsets.video_pts_offset_sec,
                ).to_dict()
        elif is_video and offsets is not None:
            run["lut1"] = lut1.build_identity(
                before,
                original_sha256=orig_sha,
                av_offset_sec=offsets.av_offset_sec,
                video_pts_offset_sec=offsets.video_pts_offset_sec,
            ).to_dict()
        level = loudness.measure(src)      # 자르기 전 원본으로 잰다. 자른 양에 따라 정규화가 켜지고 꺼지지 않게
        af = loudness.NORMALIZE if level.normalize else None
        run["level"] = {"measured_on": "원본(자르기 전)", "mean_db": level.mean_db, "max_db": level.max_db,
                        "normalized": level.normalize, "filter": af or ""}
        if a.target == "external":
            out = INBOX / f"{stem}.mp3"
            media.to_mp3(body, out, af)
            outputs = [out]
        else:
            chunks = media.to_opus_chunks(body, INBOX, stem, af)
            outputs = [c.path for c in chunks]
            run["chunks"] = [{"name": c.path.name, "start": c.start, "keep_from": c.keep_from, "keep_to": c.keep_to}
                             for c in chunks]
        made += outputs
        after = media.duration(outputs[0]) if a.target == "external" else chunks[-1].keep_to
        run.update(before_seconds=round(before, 3), after_seconds=round(after, 3))
        record = {"original": src.name, "original_size": src.stat().st_size, "original_sha256": orig_sha,
                  "targets": {run_key: [p.name for p in outputs]}, "outputs": [p.name for p in outputs],
                  "runs": {run_key: run},
                  "note": "받아쓴 글의 시각은 전처리본의 시각이다. 잘랐으면 원본의 시각과 맞지 않는다."}
        prep_record.write(src, record, previous or None)
    except BaseException:
        for p in made:
            p.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _report(src, a.target, run, made, before, after)
    return 0


def _report(src: Path, target: str, run: dict, made: list[Path], before: float, after: float) -> None:
    for p in made:
        print(f"만듦: {relative(p)} ({p.stat().st_size / 1e6:.1f}MB)")
    print(f"길이 {transcript.stamp(int(before))} → {transcript.stamp(int(after))}. {run['cut']}. "
          f"정규화 {'함' if run['level']['normalized'] else '안 함'}(평균 {run['level']['mean_db']} dB, "
          f"최대 {run['level']['max_db']} dB). 원본 {relative(src)}은 그대로 있습니다.")
    if run.get("removed"):
        print(f"잘린 조각 {len(run['removed']['pieces'])}개를 {run['removed']['file']}에 이었습니다. "
              "듣는 모델이 들어 보고 `audit`으로 결과를 적습니다. 말이 있었으면 `--no-cut`으로 다시 만듭니다.")
    if target == "external":
        print("이 mp3를 외부 STT 도구에 올리고, 받은 글(txt/md)을 inbox에 넣으면 이어서 처리합니다.")
    else:
        print("이 Opus로 회의를 넣고(`file --audio`, 조각이면 모두) 받아씁니다. `audio`로 다시 줄이지 않습니다.")


def register(sub) -> None:
    p = sub.add_parser("prep", help="원본 녹음에서 말이 아닌 곳을 걷어 내고 외부 STT용 mp3나 에이전트용 Opus를 만든다")
    p.add_argument("file")
    p.add_argument("--for", dest="target", required=True, choices=list(prep_record.TARGETS),
                   help="external: mp3(외부 STT에 올림), agent: Opus 조각(에이전트 받아쓰기에 첨부)")
    p.add_argument("--no-cut", action="store_true",
                   help="자르지 않고 정규화·변환만(잘린 조각 검사에서 말이 나왔을 때). 결과는 <원본>.prep-full.*")
    p.add_argument("--user-says-new", action="store_true", help="짝인지 애매할 때 사용자가 새 녹음이라고 답한 경우만")
    p.set_defaults(func=do_prep)
