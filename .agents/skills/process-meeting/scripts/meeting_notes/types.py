"""녹음의 종류. 종류마다 정리 문서(minutes.md)에 항상 있어야 할 항목과 본문의 틀이 다르다.

문서의 종류(`kind`: transcript, minutes …)와 다른 것이다.
종류를 더할 때: 여기에 한 줄, `resources/`에 틀 하나, `references/summarize.md`에 쓰는 법.
"""
from __future__ import annotations

from dataclasses import dataclass

DEFAULT = "meeting"


@dataclass(frozen=True)
class RecordingType:
    label: str
    required: tuple[str, ...]           # 항상 넣는 항목. 있을 때만 넣는 것은 틀에만 있다
    template: str                       # resources/ 안의 이름


TYPES = {
    "meeting": RecordingType("회의", ("주요 토픽", "다음 할 일", "결정된 것", "주요 주제"), "minutes.md"),
    "lecture": RecordingType("강의·발표", ("주요 토픽", "핵심 내용", "용어와 개념"), "minutes-lecture.md"),
    "interview": RecordingType("인터뷰·상담", ("주요 토픽", "물음과 답", "요점"), "minutes-interview.md"),
    "general": RecordingType("그 밖의 녹음", ("주요 토픽", "요점"), "minutes-general.md"),
}


def of(meeting: dict) -> RecordingType:
    """그 녹음의 종류. 종류 칸이 생기기 전의 것은 회의다."""
    name = meeting.get("type") or DEFAULT
    if name not in TYPES:
        raise ValueError(f"모르는 녹음 종류입니다: {name} (있는 것: {', '.join(TYPES)})")
    return TYPES[name]
