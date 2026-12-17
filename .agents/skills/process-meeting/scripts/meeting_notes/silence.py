"""무음 판정: 0.03초 창마다 잰 소리 크기와 VAD 점수로 살릴 곳과 자를 곳을 정한다. 순수 함수만 둔다.

살린다(셋 중 하나라도):
  1. 그 자리의 바닥 소리보다 `ABOVE_FLOOR_DB` 넘게 큰 소리
  2. 어느 VAD 엔진이든 말이라고 한 소리(점수 ≥ SPEECH)
바닥 소리는 모든 엔진이 확실히 말이 아니라고 한 창(점수 < SURE_SILENT)에서만, 그 자리 앞뒤 몇 초로 잰다.
디지털 무음(`DIGITAL_SILENCE_DB` 아래)은 바닥 소리에 넣지 않는다(온라인 회의는 말이 없으면 0이 된다).
살린 곳 앞뒤로 `PAD`, VAD 때문에만 살린 곳은 앞뒤로 `VAD_PAD`를 더 살리고 "말 있을 수 있음"으로 적는다.
살린 곳 안에서도 디지털 무음이 `DIGITAL_GAP` 넘게 이어지면 그만큼만 남긴다(양 끝에 나눠). 디지털 무음에는
들리는 소리가 없으므로 작은 목소리를 잃지 않고, 디지털 무음이 없는 녹음에서는 판정이 그대로다.
나머지 가운데 `MIN_CUT` 넘게 이어진 곳만 자른다.
값의 근거는 결정 대장에 있다(4강 강의실 녹음과 온라인 회의 녹음의 측정).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from meeting_notes.vad.contract import SECONDS, SPEECH, SURE_SILENT

ABOVE_FLOOR_DB = 6.0
DIGITAL_SILENCE_DB = -90.0
PAD = 0.2
VAD_PAD = 0.5
MIN_CUT = 0.05
DIGITAL_GAP = 0.1                # 살린 곳 안의 디지털 무음은 이만큼만 남긴다(말 사이가 붙어 들리지 않을 만큼)
NEAR = (10, 30)                  # 바닥 소리를 잴 때 앞뒤로 보는 초. 모자라면 넓힌다
ENOUGH = 30                      # 바닥 소리를 믿으려면 있어야 할 창의 수
SETTINGS = (f"살림: 바닥 소리+{ABOVE_FLOOR_DB:g}dB 초과 또는 VAD 하나라도 말(점수≥{SPEECH}), "
            f"앞뒤 {PAD}초, VAD로만 살린 곳 앞뒤 {VAD_PAD}초, 그 안의 디지털 무음({DIGITAL_SILENCE_DB:g}dB 아래)은 "
            f"{DIGITAL_GAP}초까지. 자름: {MIN_CUT}초 넘는 나머지")


@dataclass(frozen=True)
class Plan:
    cuts: list[tuple[float, float]]          # 자를 구간(초, 원본 기준)
    maybe_speech: list[tuple[float, float]]  # VAD 때문에만 살린 구간(마진 포함)
    floor_db: float | None                   # 바닥 소리의 중앙값(잴 수 없었으면 None)
    total: float                             # 판정한 길이(초)

    @property
    def removed(self) -> float:
        return sum(b - a for a, b in self.cuts)


def _grow(mask: list[bool], k: int) -> list[bool]:
    """참인 창의 앞뒤 k창까지 참으로."""
    n = len(mask)
    if k <= 0:
        return list(mask)
    diff = [0] * (n + 1)
    for i, v in enumerate(mask):
        if v:
            diff[max(0, i - k)] += 1
            diff[min(n, i + k + 1)] -= 1
    out, run = [], 0
    for i in range(n):
        run += diff[i]
        out.append(run > 0)
    return out


def _runs(mask: list[bool]) -> list[tuple[int, int]]:
    """참이 이어진 [시작, 끝) 창 번호."""
    out, start = [], None
    for i, v in enumerate(mask + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i))
            start = None
    return out


def _trim_digital(keep: list[bool], levels: list[float]) -> list[bool]:
    """살린 곳 안에서 `DIGITAL_GAP`보다 길게 이어진 디지털 무음을 양 끝에 나눠 `DIGITAL_GAP`만 남긴다."""
    cap = max(1, round(DIGITAL_GAP / SECONDS))
    out = list(keep)
    silent = [k and lv < DIGITAL_SILENCE_DB for k, lv in zip(keep, levels)]
    for a, b in _runs(silent):
        if b - a > cap:
            for i in range(a + cap // 2, b - (cap - cap // 2)):
                out[i] = False
    return out


def floors(levels: list[float], sure_silent: list[bool]) -> list[float | None]:
    """초마다 바닥 소리. 확실히 말이 아닌 창이 모자라면 넓히고, 그래도 없으면 None."""
    per_second = max(1, round(1 / SECONDS))
    seconds = (len(levels) + per_second - 1) // per_second
    bins: list[list[float]] = [[] for _ in range(seconds)]
    for i, (lv, quiet) in enumerate(zip(levels, sure_silent)):
        if quiet and lv > DIGITAL_SILENCE_DB:
            bins[i // per_second].append(lv)
    everything = [v for b in bins for v in b]
    fallback = statistics.median(everything) if len(everything) >= ENOUGH else None
    out: list[float | None] = []
    for s in range(seconds):
        for w in NEAR:
            near = [v for b in bins[max(0, s - w):s + w + 1] for v in b]
            if len(near) >= ENOUGH:
                out.append(statistics.median(near))
                break
        else:
            out.append(fallback)
    return out


def decide(levels: list[float], verdicts: list[list[float]]) -> Plan:
    """levels: 창마다 RMS dB. verdicts: 엔진마다 창별 점수(길이가 다르면 짧은 쪽에 맞춘다)."""
    n = min([len(levels)] + [len(v) for v in verdicts])
    levels = levels[:n]
    speech = [any(v[i] >= SPEECH for v in verdicts) for i in range(n)]
    sure_silent = [all(v[i] < SURE_SILENT for v in verdicts) for i in range(n)]
    per_second = max(1, round(1 / SECONDS))
    by_second = floors(levels, sure_silent)
    loud = []
    for i, lv in enumerate(levels):
        f = by_second[i // per_second]
        loud.append(lv > (f if f is not None else DIGITAL_SILENCE_DB) + ABOVE_FLOOR_DB)
    forced = [speech[i] and not loud[i] for i in range(n)]
    margin = _grow(forced, round(VAD_PAD / SECONDS))
    keep = _grow([loud[i] or speech[i] for i in range(n)], round(PAD / SECONDS))
    keep = _trim_digital([keep[i] or margin[i] for i in range(n)], levels)
    shortest = max(1, round(MIN_CUT / SECONDS))
    cuts = [(a * SECONDS, b * SECONDS) for a, b in _runs([not k for k in keep]) if b - a >= shortest]
    maybe = [(a * SECONDS, b * SECONDS) for a, b in _runs(margin)]
    known = [f for f in by_second if f is not None]
    return Plan(cuts, maybe, statistics.median(known) if known else None, n * SECONDS)


def to_kept_time(t: float, cuts: list[tuple[float, float]]) -> float:
    """원본의 시각 → 자른 뒤의 시각."""
    removed = 0.0
    for a, b in cuts:
        if t >= b:
            removed += b - a
        elif t > a:
            return a - removed
        else:
            break
    return t - removed
