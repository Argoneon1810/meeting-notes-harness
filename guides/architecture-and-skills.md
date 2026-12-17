# 구조와 스킬 (`guides/architecture-and-skills.md`)

> [← 대문 (`README.md`)](../README.md) · [처음 설정](getting-started.md) · [선택 외부 도구와 어댑터](optional-tools.md) · [개인 기록·브랜치 보안](privacy-and-branches.md) · [기술 문서 (포폴)](../docs/technical-report.md)

이 문서는 `process-meeting` 스킬의 상태 머신, 녹음 유형별 요약 틀, 시리즈별 지식 축적, 2단계 영상 LUT 구조, 그리고 지원 하네스별 경계를 설명합니다. 2단계 비디오 LUT의 설계 근거와 실측 검증·한계는 포트폴리오 검토자용 [기술 문서 (`docs/technical-report.md`)](../docs/technical-report.md)에 별도로 정리되어 있습니다.

---

## 1. 단일 파이프라인과 5단계 상태 머신

출처가 외부 STT 텍스트(`external`)든 에이전트 직접 받아쓰기(`agent`)든 **글을 얻는 입구만 다르고 이후 화자 확인·요약·검증·지식 축적은 완전히 같은 경로**를 탑니다.

```text
글 얻기                         화자 확인          요약·칩          사용 가능   사용자 검토 완료
needs-transcript ─(agent)────┐
                             ├→ needs-speakers → needs-summary → ready ───→ done
            (external 글 있음)┘
```

- **상태의 기준**: 각 회의 폴더의 `meeting.json`입니다. 모든 마크다운 파일의 프론트매터(머리말)는 스크립트(`M sync`)가 `meeting.json`에 맞춰 동기화합니다.
- **사용 시점 (`ready` vs `done`)**: `M check`를 통과해 `ready`가 된 회의록은 다른 프로젝트의 에이전트가 읽고 참고할 수 있습니다. `done`은 사용자가 직접 대조·검토를 마쳤다는 표시입니다.

---

## 2. 녹음 유형 4종과 산출물 구성

회의 하나(`series/<시리즈>/meetings/<YYYY-MM-DD>-<이름>/`)에는 아래 문서가 생성됩니다.

| 파일 | 역할 | 기계 검증(`M check`) 대상 |
|---|---|---|
| `transcript.md` | `[MM:SS] 화자: 발화` 원문 (음성을 듣지 않고 임의 수정 금지) | 줄 형식, 시각 역전, 녹음 길이 초과, 60초 이상 공백 경고 |
| `timeline.md` | 주제 변화 기준 시간대별 요약(`### [MM:SS~MM:SS] 제목`, 5분 이내 구간) | 구간 역전·겹침, 끝까지 덮는지 여부, 근거 시각 실재 여부 |
| `minutes.md` | 녹음 종류(`type`)별 정리 문서 | 종류별 필수 섹션, 주요 토픽 칩 줄 일치, 근거 시각 실재 여부 |
| `review.md` | 뜻을 확신할 수 없는 구간 원문 인용(`> `)과 의심 사유 | 인용 줄이 `transcript.md`와 글자까지 일치하는지 검증 |
| `reference.md` | 외부 STT가 함께 준 요약 참고(있을 때만, 원문 보존) | 프론트매터 일치 |

`minutes.md`의 필수 섹션은 `--type`에 따라 달라집니다(`meeting_notes/types.py`).
- **`meeting` (회의)**: 주요 토픽, 다음 할 일, 결정된 것, 주요 주제 (+ 아직 정해지지 않은 것, 지난 할 일의 결과)
- **`lecture` (강의·발표)**: 주요 토픽, 핵심 내용, 용어와 개념 (+ 과제와 공지, 질문과 답)
- **`interview` (인터뷰·상담)**: 주요 토픽, 물음과 답, 요점 (+ 다음 할 일, 더 확인할 것)
- **`general` (그 밖의 녹음)**: 주요 토픽, 요점 (+ 다음 할 일, 결정된 것)

---

## 3. 시리즈별 지식 축적과 결정 대장

주제·팀마다 `series/<시리즈>/`를 분리해 서로 다른 맥락이 섞이지 않게 합니다.

- **`series/<시리즈>/knowledge/`**: 모델 학습이 아니라 다음 받아쓰기·요약에 참고 자료(`M knowledge brief`)로 건네는 4종 목록(`people`, `glossary`, `corrections`, `context`)입니다. 에이전트가 후보를 제안(`propose`)하고 `references/learn.md`의 잣대로 근거와 함께 승인·거절(`approve`/`reject`)합니다.
- **`decisions.md` (결정 대장)**: 지식 반영, 모호한 발언 해석, 규칙 변경을 `M decide`로 뒤에 추가만 합니다(직접 수정 금지, 번복 시 `--replaces`로 이전 번호 지정).

---

## 4. 전처리와 2단계 영상 LUT 개요

1. **보수적 무음 절단(`M prep`)**: 이중 VAD(WebRTC + Silero)와 구간 바닥 소리를 함께 보아 어느 쪽이든 말일 가능성이 있는 작은 대답은 살리고, 나머지만 `SoundCraft`로 절단합니다. 잘라 낸 소리는 `.prep.removed-<지문>.opus`에 이어 두고 음성을 들을 수 있는 모델이 검사(`M audit`)합니다. 말이 섞였으면 `--no-cut`으로 무절단본을 다시 만듭니다.
2. **1단계 오프셋 LUT (`lut1`)**: 무음 절단 시 전처리 오디오 시각과 원본 영상 시각의 어긋남을 `soundcraft-cli --inspect --compact` 실측 클립 좌표로 기록해 `O(log N)` 역매핑합니다.
3. **2단계 장표 인덱서 (`lut2`, 선택)**: 장표 위주 영상(비차단 질의 또는 `M slides-probe` + 경량 비전 판별)에 한해 `.venv` 격리 OpenCV 워커가 전환 전(`pre`)·후(`post`) 프레임만 추출(`M slides-index`)하고, 필요 시 경량 비전 세션으로 중복·비장표 구간을 정제(`M slides-refine`)합니다.
4. **온디맨드 프레임 조회 (`M frame`)**: 받아쓰기·요약 중 지시어("이거/여기")나 불명료 용어가 나올 때만 해당 시점 프레임을 인출합니다.

---

## 5. 모듈 구조와 지원 하네스 경계

```text
.agents/skills/process-meeting/          (.claude/skills/process-meeting/ 동일 사본)
├── SKILL.md                             # 0~6단계 전체 절차와 CLI 명령
├── references/                          # 단계별 상세 지침(받아쓰기·화자·요약·질문·지식·영상)
├── resources/                           # 4종 minutes 틀, timeline·review 틀
└── scripts/
    ├── meeting.py                       # CLI 진입점
    ├── commands/                        # intake, prep, process, listen, learn, decide, move, speech, video
    ├── meeting_notes/
    │   ├── external_stt/                # 범용 외부 STT 계약·중립 파서·로컬 레지스트리
    │   ├── vad/                         # WebRTC·Silero VAD 계약 및 .venv 격리 워커
    │   ├── video/                       # lut1, probe, worker, scanner, index_store, contract
    │   └── (store, check, scan, pairing, media, media_lifecycle, silence, soundcraft, ...)
    └── tests/                           # 단위·통합 회귀 시험
```

| 기능 | Google Antigravity | Claude Code |
|---|---|---|
| 외부 STT 텍스트 처리 · 화자 확인 · 요약 · 지식 축적 · 영상 프레임 조회(`M frame`) | 지원 | 지원 |
| 세션 시작 자동 점검 훅(`.agents/hooks.json`) | 지원 (`install_hook.py`) | 수동 `M scan` (스킬 0단계 자동 실행) |
| 음성 직접 받아쓰기(`agent`) · 잘린 소리 청취 검사(`M audit`) | 지원 (멀티모달 오디오 읽기 + `swarm`) | 미지원 (음성 입력 불가; 경로 B 외부 STT 활용) |
| 비차단 3분 장표 질의 타이머 | 지원 (`schedule`) | 미지원 시 즉시 `M slides-probe` 자동 판별 폴백 |
