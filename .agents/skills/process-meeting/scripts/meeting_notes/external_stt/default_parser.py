"""내장 중립 외부 STT 텍스트 파서.

특정 서비스 고유 포맷을 가정하지 않고, 보편적인 타임스탬프 대화록 2종만 읽는다.
- `[MM:SS] 화자: 내용` 또는 `[HH:MM:SS] 화자: 내용`
- `화자 MM:SS` (또는 `화자 HH:MM:SS`) 다음 줄 발화 본문

모르는 형식은 추측하지 않고 `None`을 반환한다.
"""
from __future__ import annotations

import re
from pathlib import Path

from meeting_notes.external_stt.contract import ExternalDocument
from meeting_notes.transcript import Turn

BRACKET_LINE = re.compile(r"^\[(?:(\d+):)?(\d{1,2}):(\d{2})\]\s*([^:\n]{1,40}?)\s*:\s*(.+)$")
SPEAKER_STAMP = re.compile(r"^(\S.{0,38}?)\s+(?:(\d+):)?(\d{1,2}):(\d{2})$")
DATE_DASH = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
DATE_COMPACT = re.compile(r"(?:^|[_\-\s])(\d{4})(\d{2})(\d{2})(?:\d{4,6})?(?:$|[_\-\s.])")


def _to_seconds(h: str | None, m: str, s: str) -> int:
    return int(h or 0) * 3600 + int(m) * 60 + int(s)


def _date_from_name(name: str) -> tuple[str, str]:
    stem = Path(name).stem
    if m := DATE_DASH.search(stem):
        return f"{m[1]}-{m[2]}-{m[3]}", "name"
    if m := DATE_COMPACT.search(stem):
        return f"{m[1]}-{m[2]}-{m[3]}", "name"
    return "", "none"


class DefaultTextImporter:
    """보편 타임스탬프 `.txt` 파서."""

    def parse(self, text: str, name: str) -> ExternalDocument | None:
        lines = [ln.strip() for ln in text.lstrip("\ufeff").replace("\r\n", "\n").splitlines() if ln.strip()]
        if not lines:
            return None

        turns = self._parse_bracket(lines) or self._parse_speaker_block(lines)
        if not turns:
            return None

        date, date_from = _date_from_name(name)
        speakers = list(dict.fromkeys(t.speaker for t in turns))
        duration = max(t.seconds for t in turns)
        return ExternalDocument(
            kind="transcript",
            title=Path(name).stem,
            date=date,
            date_from=date_from,
            duration=duration,
            speakers=speakers,
            turns=turns,
            origin="external",
        )

    @staticmethod
    def _parse_bracket(lines: list[str]) -> list[Turn] | None:
        turns: list[Turn] = []
        for line in lines:
            m = BRACKET_LINE.match(line)
            if not m:
                return None
            sec = _to_seconds(m[1], m[2], m[3])
            speaker = m[4].strip().replace(":", " ")
            body = " ".join(m[5].split())
            if not speaker or not body:
                return None
            turns.append(Turn(sec, speaker, body))
        return turns or None

    @staticmethod
    def _parse_speaker_block(lines: list[str]) -> list[Turn] | None:
        items: list[tuple[int, str, list[str]]] = []
        for line in lines:
            if m := SPEAKER_STAMP.match(line):
                sec = _to_seconds(m[2], m[3], m[4])
                items.append((sec, m[1].strip().replace(":", " "), []))
            else:
                if not items:
                    return None
                items[-1][2].append(line)
        turns = [Turn(sec, who, " ".join(words)) for sec, who, words in items if words]
        if not turns or len(turns) != len(items):
            return None
        return turns
