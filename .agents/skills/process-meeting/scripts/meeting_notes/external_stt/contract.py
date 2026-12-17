"""외부 STT 텍스트 파서 계약(Contract).

특정 외부 서비스 형식에 종속되지 않도록, 파서가 반환하는 정규화 문서 모델과
프로토콜 및 외부 CLI JSON 응답 검증기를 정의한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from meeting_notes.transcript import Turn


class ExternalSttError(RuntimeError):
    """외부 STT 어댑터 설정 또는 실행 규약 위반."""


@dataclass
class ExternalDocument:
    kind: str                       # "transcript" | "reference"
    title: str
    date: str                       # YYYY-MM-DD 또는 빈 문자열
    date_from: str                  # "name" | "header" | "none"
    duration: int                   # 초 단위 정수(0 이상)
    speakers: list[str]
    turns: list[Turn] = field(default_factory=list)
    body: str = ""
    origin: str = "external"


@runtime_checkable
class ExternalImporter(Protocol):
    """외부 STT 텍스트 파서 인터페이스."""

    def parse(self, text: str, name: str) -> ExternalDocument | None:
        ...


def parse_importer_json(raw: object) -> ExternalDocument | None:
    """외부 CLI 어댑터가 stdout으로 반환한 JSON 객체를 검증해 `ExternalDocument`로 바꾼다.

    인식하지 못한 형식이면 `None`을 허용(`null` 또는 `{"matched": false}`).
    규격을 어긴 필드는 조용히 무시하지 않고 `ExternalSttError`를 낸다.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ExternalSttError("외부 STT 파서 출력은 JSON 객체 또는 null이어야 합니다.")
    if raw.get("matched") is False:
        return None

    kind = raw.get("kind")
    if kind not in ("transcript", "reference"):
        raise ExternalSttError(f"알 수 없는 kind 값입니다: {kind!r} ('transcript' 또는 'reference')")

    title = str(raw.get("title") or "").strip()
    date = str(raw.get("date") or "").strip()
    date_from = str(raw.get("date_from") or ("header" if date else "none")).strip()
    try:
        duration = int(raw.get("duration") or 0)
    except (TypeError, ValueError) as e:
        raise ExternalSttError(f"duration은 정수(초)여야 합니다: {raw.get('duration')!r}") from e
    if duration < 0:
        raise ExternalSttError(f"duration은 0 이상이어야 합니다: {duration}")

    raw_speakers = raw.get("speakers") or []
    if not isinstance(raw_speakers, list) or not all(isinstance(s, str) for s in raw_speakers):
        raise ExternalSttError("speakers는 문자열 목록이어야 합니다.")
    speakers = [s.strip() for s in raw_speakers if s.strip()]

    origin = str(raw.get("origin") or "external").strip() or "external"

    if kind == "reference":
        body = str(raw.get("body") or "").strip()
        if not body:
            raise ExternalSttError("reference 문서는 비어 있지 않은 body가 필요합니다.")
        return ExternalDocument(
            kind="reference",
            title=title,
            date=date,
            date_from=date_from,
            duration=duration,
            speakers=speakers,
            body=body + "\n",
            origin=origin,
        )

    raw_turns = raw.get("turns")
    if not isinstance(raw_turns, list) or not raw_turns:
        raise ExternalSttError("transcript 문서는 1개 이상의 turns가 필요합니다.")
    turns: list[Turn] = []
    for i, item in enumerate(raw_turns):
        if not isinstance(item, dict):
            raise ExternalSttError(f"turns[{i}]가 객체가 아닙니다.")
        try:
            sec = int(item["seconds"])
        except (KeyError, TypeError, ValueError) as e:
            raise ExternalSttError(f"turns[{i}].seconds가 유효한 정수가 아닙니다.") from e
        speaker = str(item.get("speaker") or "").strip().replace(":", " ")
        text = " ".join(str(item.get("text") or "").split())
        if not speaker or not text:
            raise ExternalSttError(f"turns[{i}]에 speaker와 text가 모두 있어야 합니다.")
        turns.append(Turn(sec, speaker, text))
    if not speakers:
        speakers = list(dict.fromkeys(t.speaker for t in turns))
    if duration == 0 and turns:
        duration = max(t.seconds for t in turns)
    return ExternalDocument(
        kind="transcript",
        title=title,
        date=date,
        date_from=date_from,
        duration=duration,
        speakers=speakers,
        turns=turns,
        origin=origin,
    )
