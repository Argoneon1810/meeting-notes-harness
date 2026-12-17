"""ffmpeg로 길이를 재고, Opus·mp3로 바꾸고, 나누고, 잘라 낸다. 무엇을 할지는 부르는 쪽이 정한다."""
from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

ATTACH_LIMIT = 20_000_000          # 멀티모달 에이전트의 일반 파일 첨부 한도 20MB
SAFE_LIMIT = 18_500_000
BITRATE = "22k"
MP3_BITRATE = "64k"
STEP, LEAD, TAIL = 600, 10, 15     # 받아쓰기 조각: 10분마다, 앞 10초·뒤 15초를 이웃과 겹친다
CHUNK = re.compile(r"\.c(\d{2})$")  # 조각의 이름 꼬리: `<stem>.c01.opus`
MONO = "aresample=ochl=mono:rematrix_maxval=1"   # 채널을 평균해 모노로(키우지 않음). 모노 입력은 그대로


class MediaError(RuntimeError):
    pass


@dataclass(frozen=True)
class Chunk:
    path: Path
    start: float                   # 이 조각의 0초가 전체의 몇 초인가
    keep_from: float               # 이어 붙일 때 이 조각에서 쓰는 전체 시각 [keep_from, keep_to)
    keep_to: float


def _run(args: list[str], want_stderr: bool = False) -> str:
    try:
        p = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise MediaError(f"{args[0]}을 찾지 못했습니다. ffmpeg를 설치하고 PATH에 넣어 주세요.")
    if p.returncode:
        raise MediaError(f"{args[0]} 실패: {p.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return (p.stderr if want_stderr else p.stdout).decode("utf-8", "replace")


def run_ffmpeg(args: list[str], want_stderr: bool = False) -> str:
    return _run(["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info" if want_stderr else "error", "-y", *args],
                want_stderr)


def duration(path: Path) -> float:
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)])
    try:
        return float(out.strip())
    except ValueError:
        raise MediaError(f"길이를 읽지 못했습니다: {path.name}")


def _checked(part: Path, dst: Path, want: float) -> None:
    got = duration(part)
    if abs(got - want) > 1.0:
        raise MediaError(f"만든 것의 길이가 다릅니다({got:.1f}초, 기대 {want:.1f}초). 버렸습니다.")
    part.rename(dst)


def _make(dst: Path, suffix: str, build, want) -> None:
    """`dst` 옆의 `.part` 파일에 만들고, 길이가 맞으면 이름을 바꾼다. 실패하거나 끊기면 `.part`를 지운다."""
    if dst.exists():
        raise FileExistsError(f"이미 있어 만들지 않았습니다: {dst}")
    part = dst.with_name(dst.stem + ".part" + suffix)
    try:
        build(part)
        _checked(part, dst, want() if callable(want) else want)
    finally:
        part.unlink(missing_ok=True)


def _mono(af: str | None) -> list[str]:
    """모노로 합친 다음에 `af`를 거는 필터 사슬. 출력의 `-ac 1`은 필터가 다 돈 뒤에 합치고, 좌우가 같은
    스테레오를 +3 dB 키워 정규화한 최고점을 0 dB 너머로 민다. 그래서 합치기를 사슬의 맨 앞에 둔다."""
    return ["-af", f"{MONO},{af}" if af else MONO]


def to_opus(src: Path, dst: Path, start: float | None = None, length: float | None = None,
            af: str | None = None) -> None:
    cut = [] if start is None else ["-ss", f"{start:.3f}", "-t", f"{length:.3f}"]
    _make(dst, ".opus",
          lambda part: run_ffmpeg([*cut, "-i", str(src), "-vn", *_mono(af), "-ar", "16000",
                                   "-c:a", "libopus", "-b:a", BITRATE, "-application", "voip", str(part)]),
          length if length is not None else (lambda: duration(src)))


def chunk_window(index: int, total: float) -> tuple[float, float, float, float]:
    """조각 번호(0부터) → (시작, 길이, 쓰는 구간의 시작, 끝)."""
    keep_from, keep_to = index * STEP, min(total, (index + 1) * STEP)
    start = max(0.0, keep_from - LEAD)
    end = min(total, keep_to + TAIL)
    return start, end - start, float(keep_from), float(keep_to)


def to_opus_chunks(src: Path, folder: Path, stem: str, af: str | None = None) -> list[Chunk]:
    """받아쓰기용. 짧으면 `<stem>.opus` 하나, 길면 겹치는 10분 조각 `<stem>.cNN.opus`."""
    total = duration(src)
    if total <= STEP + TAIL:
        out = folder / f"{stem}.opus"
        to_opus(src, out, af=af)
        return [Chunk(out, 0.0, 0.0, total)]
    made: list[Chunk] = []
    try:
        for i in range(math.ceil(total / STEP)):
            start, length, keep_from, keep_to = chunk_window(i, total)
            p = folder / f"{stem}.c{i + 1:02d}.opus"
            to_opus(src, p, start, length, af)
            made.append(Chunk(p, start, keep_from, keep_to))
    except BaseException:
        for c in made:
            c.path.unlink(missing_ok=True)
        raise
    return made


def chunk_of(name: str, total: float) -> tuple[float, float, float] | None:
    """조각 이름 → (시작, 쓰는 구간의 시작, 끝). 조각이 아니면 None. 조각 길이는 이름과 상수로 정해진다."""
    m = CHUNK.search(Path(name).stem)
    if not m:
        return None
    start, _, keep_from, keep_to = chunk_window(int(m[1]) - 1, total)
    return start, keep_from, keep_to


def to_mp3(src: Path, dst: Path, af: str | None = None) -> None:
    """외부 STT 도구에 올릴 mp3. 말소리에 넉넉한 64kbps 모노."""
    _make(dst, ".mp3",
          lambda part: run_ffmpeg(["-i", str(src), "-vn", *_mono(af), "-ar", "44100",
                                   "-c:a", "libmp3lame", "-b:a", MP3_BITRATE, str(part)]),
          lambda: duration(src))


def clip(src: Path, dst: Path, start: float, length: float, af: str | None) -> None:
    """다시 들을 구간 하나를 mp3로(같은 이름이 있으면 새로 만든다)."""
    run_ffmpeg(["-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(src), "-vn", *_mono(af),
                "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k", str(dst)])


def removed_mix(pcm: Path, ranges: list[tuple[float, float]], dst: Path, gap: float = 0.3,
                rate: int = 16000) -> list[tuple[float, float, float]]:
    """잘라 낸 구간들을 사이에 `gap`초 무음을 두고 이은 Opus. (원본 시작, 원본 끝, 모음에서의 시작)을 돌려준다."""
    table: list[tuple[float, float, float]] = []
    length = [0.0]

    def build(part: Path) -> None:
        p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(rate),
                              "-ac", "1", "-i", "-", "-c:a", "libopus", "-b:a", BITRATE, "-application", "voip",
                              str(part)], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            silence = b"\0\0" * int(gap * rate)
            with open(pcm, "rb") as f:
                for a, b in ranges:
                    f.seek(int(a * rate) * 2)
                    data = f.read(int((b - a) * rate) * 2)
                    p.stdin.write(data + silence)
                    table.append((round(a, 3), round(b, 3), round(length[0], 3)))
                    length[0] += len(data) / 2 / rate + gap
            p.stdin.close()
            if p.wait():
                raise MediaError("잘린 조각 모음을 만들지 못했습니다(ffmpeg 실패).")
        finally:
            if p.poll() is None:                       # 중간에 끊기면 ffmpeg를 남겨 두지 않는다
                p.kill()
                p.wait()

    _make(dst, ".opus", build, lambda: length[0])
    return table
