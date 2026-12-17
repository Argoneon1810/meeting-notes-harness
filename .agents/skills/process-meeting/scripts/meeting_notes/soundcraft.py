"""SoundCraft를 창 없이(`soundcraft-cli`) 불러, 정해 준 구간을 지우고 남은 소리를 이어 붙인다.

무엇을 지울지는 `silence.py`가 정한다(SoundCraft의 Strip Silence는 쓰지 않는다: 기준이 -48 dB로
고정이라 강의실처럼 소음이 깔린 녹음에서는 아무것도 못 지우고, 조용한 녹음에서는 작은 목소리를 지웠다).
하는 일: 소리를 들여오기 → 구간마다 Clear → 빈틈 없이 붙이기(Space Clips, gap 0) → 처음부터 끝까지 Bounce.
이 파일은 SoundCraft를 부르는 일만 한다. 무엇을 어디에 남길지는 부르는 쪽이 정한다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CLI = Path(r"C:\Program Files\SoundCraft\soundcraft-cli.exe")
SETTINGS = "정해 준 구간 Clear → Space Clips(gap 0) → 처음~끝 Bounce Mix"


class SoundCraftError(RuntimeError):
    pass


@dataclass(frozen=True)
class RawClip:
    """`soundcraft-cli --inspect --compact` 오디오 트랙 클립의 샘플 단위 실측 좌표."""
    start: int
    end: int
    length: int
    offset: int


@dataclass(frozen=True)
class Compacted:
    wav: Path
    before: float              # 원본 길이(초)
    after: float               # 남은 길이(초)
    clips: int
    version: str
    clip_spans: tuple[RawClip, ...] = ()
    sample_rate: int = 0
    first_start: int = 0


def cli() -> Path:
    """`SOUNDCRAFT_CLI` → PATH → 기본 설치 자리 차례로 찾는다."""
    for found in (os.environ.get("SOUNDCRAFT_CLI"), shutil.which("soundcraft-cli")):
        if found and Path(found).is_file():
            return Path(found)
    if DEFAULT_CLI.is_file():
        return DEFAULT_CLI
    raise SoundCraftError("soundcraft-cli를 찾지 못했습니다. SoundCraft를 설치하거나 SOUNDCRAFT_CLI에 그 자리를 적어 주세요.")


def _run(args: list[str], cwd: Path) -> str:
    p = subprocess.run([str(cli()), *args], capture_output=True, stdin=subprocess.DEVNULL, cwd=cwd)
    if p.returncode:
        raise SoundCraftError(f"soundcraft-cli 실패: {p.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return p.stdout.decode("utf-8", "replace")


def _edits(track: int, cuts: list[tuple[float, float]]) -> list[str]:
    clears = [f"edit.clear {json.dumps({'start': {'seconds': a}, 'end': {'seconds': b}, 'tracks': [track]})}"
              for a, b in sorted(cuts, reverse=True)]           # 뒤에서부터 지워 앞의 시각이 흔들리지 않게
    return clears + ["edit.select_all {}", f"edit.space_clips {json.dumps({'gap': 0})}"]


def cut(src: Path, work: Path, cuts: list[tuple[float, float]]) -> Compacted:
    """`work`에 세션과 결과 wav를 만든다. SoundCraft는 세션 옆에 원본 오디오의 사본을 두므로
    `work`는 부르는 쪽이 지운다."""
    work.mkdir(parents=True, exist_ok=True)
    script = work / "steps.txt"
    session, edited = work / "import.scraft", work / "prep.scraft"
    script.write_text(f"file.import_audio {json.dumps({'path': str(src)}, ensure_ascii=False)}\n", encoding="utf-8")
    probe = _run(["script", str(script), "--save", str(session)], work).strip().splitlines()
    try:
        imported = json.loads(next(x for x in probe if x.startswith("file.import_audio:")).split(":", 1)[1])["imported"][0]
        track = imported["track"]
    except (StopIteration, KeyError, IndexError, ValueError) as e:
        raise SoundCraftError(f"soundcraft-cli의 답을 읽지 못했습니다({type(e).__name__}). 판이 바뀌었는지 봅니다.")
    script.write_text("\n".join(_edits(track, cuts)) + "\n", encoding="utf-8")
    out = _run(["script", str(script), "--in", str(session), "--save", str(edited), "--inspect", "--compact"],
               work).strip().splitlines()
    try:
        state = json.loads(out[-1])
        rate = state["sample_rate"]
        clips = [c for t in state["tracks"] if t.get("kind") == "audio" for c in t["clips"] if not c.get("muted")]
    except (IndexError, KeyError, ValueError) as e:
        raise SoundCraftError(f"soundcraft-cli의 답을 읽지 못했습니다({type(e).__name__}). 판이 바뀌었는지 봅니다.")
    if not clips:
        raise SoundCraftError("지우고 나니 남은 소리가 없습니다. 판정이 잘못됐는지 봅니다.")
    # Space Clips는 첫 조각을 제자리에 둔다. 녹음 맨 앞을 지웠으면 첫 조각이 0초가 아닌 데서 시작하므로
    # 길이는 첫 조각의 시작부터 재고, 내보낼 때도 거기서부터 내보낸다.
    first_start_samples = min(c["start"] for c in clips)
    start = first_start_samples / rate
    end = max(c["end"] for c in clips) / rate
    left = end - start
    before = imported["frames"] / rate
    removed = sum(b - a for a, b in cuts)
    if abs((before - removed) - left) > 0.5:
        raise SoundCraftError(f"지운 뒤의 길이가 맞지 않습니다(남은 {left:.1f}초, 기대 {before - removed:.1f}초).")
    if all(c.get("offset") is not None and c.get("length") is not None for c in clips):
        clip_spans = tuple(
            RawClip(int(c["start"]), int(c["end"]), int(c["length"]), int(c["offset"]))
            for c in clips
        )
    else:
        clip_spans = ()
    wav = work / "prep.wav"
    _run(["run", "--in", str(edited), "--bounce", str(wav), "--start", f"{start:.6f}", "--end", f"{end:.6f}"], work)
    version = _run(["--version"], work).strip()
    return Compacted(
        wav,
        before,
        left,
        len(clips),
        version,
        clip_spans=clip_spans,
        sample_rate=int(rate),
        first_start=int(first_start_samples),
    )
