"""소리 크기: 창마다 재기, 녹음 전체 재기, 정규화할지 정하기, 필터.

정규화는 작은 소리를 키우고 큰 소리를 눌러 크기를 고르게 한다. 멀리서 마이크 없이 말한 사람의 목소리를
듣게 해 주지만, 조용한 구간의 잡음도 함께 키운다. 그래서 음압 차이가 클 때만 한다. 차이는 자르기 전 원본으로
잰다(자른 양에 따라 판정이 바뀌지 않게).
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from meeting_notes.media import MediaError, run_ffmpeg
from meeting_notes.vad.contract import FRAME, RATE

GAP_DB = 20.0                    # 최대 - 평균이 이만큼 넘으면 정규화한다(4강: 평균 -28, 최대 0)
NORMALIZE = "highpass=f=80,dynaudnorm=f=150:g=15:p=0.9:m=15"
RELISTEN = "highpass=f=150,lowpass=f=3800,dynaudnorm=f=80:g=7:p=0.95:m=30"   # 다시 들을 때만, 더 세게


@dataclass(frozen=True)
class Level:
    mean_db: float
    max_db: float

    @property
    def gap(self) -> float:
        return self.max_db - self.mean_db

    @property
    def normalize(self) -> bool:
        return self.gap >= GAP_DB


def measure(path: Path) -> Level:
    out = run_ffmpeg(["-i", str(path), "-af", "volumedetect", "-f", "null", "-"], want_stderr=True)
    mean = re.search(r"mean_volume: (-?[\d.]+|-inf) dB", out)
    peak = re.search(r"max_volume: (-?[\d.]+|-inf) dB", out)
    if not mean or not peak:
        raise MediaError(f"음량을 읽지 못했습니다: {path.name}")
    value = lambda m: -120.0 if m[1] == "-inf" else float(m[1])          # noqa: E731
    return Level(value(mean), value(peak))


def decode_pcm(src: Path, dst: Path) -> int:
    """16 kHz 모노 s16le로 푼다. 샘플 수를 돌려준다."""
    run_ffmpeg(["-i", str(src), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", str(dst)])
    return dst.stat().st_size // 2


def frame_levels(pcm: Path) -> list[float]:
    """0.03초 창마다 RMS dB(소리가 없으면 -120)."""
    try:
        p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error", "-f", "s16le", "-ar", str(RATE),
                            "-ac", "1", "-i", str(pcm), "-af",
                            f"asetnsamples=n={FRAME}:p=0,astats=metadata=1:reset=1:measure_perchannel=none:"
                            "measure_overall=RMS_level,ametadata=mode=print:file=-", "-f", "null", "-"],
                           capture_output=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise MediaError("ffmpeg을 찾지 못했습니다. ffmpeg를 설치하고 PATH에 넣어 주세요.")
    if p.returncode:
        raise MediaError(f"ffmpeg 실패: {p.stderr.decode('utf-8', 'replace')[-300:]}")
    out = []
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        if "RMS_level=" in line:
            v = line.split("=", 1)[1].strip()
            out.append(-120.0 if "inf" in v or v == "nan" else float(v))
    return out[:(pcm.stat().st_size // 2) // FRAME]
