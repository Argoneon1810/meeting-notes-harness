"""화자별 말버릇을 같은 잣대로 센다. 판단하지 않고, 차이가 되풀이되는 것만 낸다.

- 서로 견준 차이일 뿐이다. 누가 보통인지는 모른다.
- 목소리의 크기, 억양, 말끝을 흐리는 것은 글에 남지 않아 세지 못한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from meeting_notes import transcript

MIN_CHARS = 2000        # 이보다 적게 말한 사람은 재지 않는다
MIN_MEETINGS = 2        # 이만큼의 회의에서 되풀이되어야 한다
RATIO = 2.0             # 회의마다 남의 이만큼 배를 넘어야 한다
MIN_COUNT = 3           # 회의마다 이만큼은 나와야 한다
ENOUGH = 5.0            # 남의 글에서 이만큼은 기대될 때만 '뚜렷'

NOT_AFTER = r"(?<![가-힣])"
HABITS = {
    "그거": r"그거", "그냥": NOT_AFTER + "그냥", "일단": NOT_AFTER + "일단", "이제": NOT_AFTER + "이제",
    "뭐": NOT_AFTER + r"뭐(?!야)", "약간": NOT_AFTER + "약간", "근데": NOT_AFTER + "근데",
    "그러니까": NOT_AFTER + "그러니까", "사실": NOT_AFTER + "사실", "예를 들": "예를 들",
    "~거든": "거든", "~잖아": "잖아", "~거야": "거야",
    "화면을 가리키는 말(이거·저거·여기)": "이거|이것|이걸|저거|저것|저걸|여기|요거",
}
PATTERNS = {name: re.compile(p) for name, p in HABITS.items()}
LENGTH = "한 차례의 글자 수"


@dataclass
class Sample:
    chars: int = 0
    turns: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    where: dict[str, list[str]] = field(default_factory=dict)

    def rate(self, habit: str) -> float:
        """1만 글자당 횟수. 차례의 길이는 글자 수 그대로."""
        if habit == LENGTH:
            return self.chars / self.turns if self.turns else 0.0
        return self.counts.get(habit, 0) * 10000 / self.chars if self.chars else 0.0


@dataclass(frozen=True)
class Finding:
    person: str
    habit: str
    strength: str                       # 뚜렷 | 약함
    mine: list[float]
    others: list[float]
    where: list[str]


def measure(turns: list[transcript.Turn], names: set[str]) -> dict[str, Sample]:
    out = {n: Sample() for n in names}
    longest: dict[str, tuple[int, str]] = {}
    for t in turns:
        if t.speaker not in out:
            continue
        s, stamp = out[t.speaker], transcript.stamp(t.seconds)
        size = len(re.sub(r"\s", "", t.text))
        s.chars += size
        s.turns += 1
        longest[t.speaker] = max(longest.get(t.speaker, (0, "")), (size, stamp))
        for habit, pattern in PATTERNS.items():
            if n := len(pattern.findall(t.text)):
                s.counts[habit] = s.counts.get(habit, 0) + n
                s.where.setdefault(habit, []).append(stamp)
    for name, (_, stamp) in longest.items():
        out[name].where[LENGTH] = [stamp]
    return out


def findings(meetings: dict[str, dict[str, Sample]]) -> list[Finding]:
    """회의마다 되풀이되는 차이만. 잴 수 있는 사람이 둘은 있어야 견준다."""
    big = {m: {n: s for n, s in people.items() if s.chars >= MIN_CHARS} for m, people in meetings.items()}
    big = {m: people for m, people in big.items() if len(people) >= 2}
    out = []
    for person in sorted({n for people in big.values() for n in people}):
        here = [(m, people) for m, people in big.items() if person in people]
        if len(here) < MIN_MEETINGS:
            continue
        for habit in [*HABITS, LENGTH]:
            mine = [people[person].rate(habit) for _, people in here]
            others = [max(s.rate(habit) for n, s in people.items() if n != person) for _, people in here]
            if any(a == 0 or a < RATIO * b for a, b in zip(mine, others)):
                continue
            if habit != LENGTH and any(people[person].counts.get(habit, 0) < MIN_COUNT for _, people in here):
                continue
            strength = "뚜렷"
            if habit != LENGTH:
                expected: dict[str, float] = {}
                for rate, (_, people) in zip(mine, here):
                    for n, s in people.items():
                        if n != person:
                            expected[n] = expected.get(n, 0.0) + rate * s.chars / 10000
                strength = "뚜렷" if min(expected.values()) >= ENOUGH else "약함"
            where = [f"{m} [{w}]" for m, people in here for w in people[person].where.get(habit, [])[:2]]
            out.append(Finding(person, habit, strength, mine, others, where))
    return out
