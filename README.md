# meeting-notes-harness — 녹음을 근거 있는 회의록으로 바꾸는 에이전트 하네스

회의·강의·발표·인터뷰 녹음(음성·영상)이나 외부 STT 텍스트를 에이전트에게 건네면, 화자 확인·요약·시간대별 정리·주요 토픽·확인이 필요한 곳을 근거 시각(`[MM:SS]`)과 함께 구조화된 마크다운으로 정리하고, 시리즈별 지식(`people`·`glossary`·`corrections`·`context`)과 결정 대장(`decisions.md`)을 쌓습니다.

- **출처가 달라도 처리 경로는 하나입니다.** 외부 STT 텍스트(`external`)와 에이전트 직접 받아쓰기(`agent`)를 같은 상태 머신·검증 스크립트로 처리하며, 외부 요약은 참고(`reference.md`)로만 둡니다.
- **들리지 않은 말을 지어내지 않습니다.** 음성을 듣지 않고 원문(`transcript.md`)을 임의로 고치지 않으며, 불확실한 구간은 `review.md`에 원문 인용과 함께 남깁니다. 화자 이름은 사용자 확인 뒤에만 적습니다.
- **기계적 검증은 스크립트가 맡습니다.** 형식·시각 순서·인용 일치·칩 횟수(`M check`), 원본 미디어 보관·휴지통 이동(`M media-purge`), 개인 회의록 유출 방지(`.githooks/`)를 코드로 강제합니다.

---

## 어떤 목적으로 오셨나요?

방문 목적에 따라 바로 맞는 경로로 이동하세요.

| 방문 목적 | 먼저 열 문서 |
|---|---|
| **이 하네스를 직접 설치해 써 보고 싶다** (사용자 경로) | [처음 설정과 첫 녹음 처리 (`guides/getting-started.md`)](guides/getting-started.md) |
| **포트폴리오·엔지니어링 설계와 검증을 검토하고 싶다** (검토자 경로) | [2단계 비디오 LUT 기반 영상→음성인식 기술 문서 (`docs/technical-report.md`)](docs/technical-report.md) |

---

## 빠른 시작 (사용자용 3단계)

필요한 도구: **에이전트**(공식 지원: **Claude Code**, **Google Antigravity**), **git**(Windows는 Git Bash 포함), **Python 3.11+**, **FFmpeg**(음성·영상 처리 시). 별도 전역 스킬이나 추가 설정 없이 **이 저장소만으로 단독 동작**합니다.

1. 이 저장소를 복제(clone)하거나 포크(fork)합니다.
2. 내려받은 폴더에서 개인 회의록 유출 방지 훅을 켭니다.

   ```sh
   git config core.hooksPath .githooks
   ```

3. `inbox/`에 녹음 파일이나 외부 STT `.txt`를 넣고, 이 폴더에서 에이전트를 열어 `/process-meeting`으로 처리를 요청합니다. 실제 회의록과 결정 대장은 개인용 `meetings` 브랜치에만 기록하며, `.githooks/`가 `main` 유입과 원격 푸시를 차단합니다.
   - 음성과 추출된 영상 프레임은 연결된 LLM 프로바이더로 전송됩니다. 민감 정보 사전 점검과 브랜치 운영 책임은 사용자 본인에게 있습니다([개인 기록 보관·브랜치·유출 방지](guides/privacy-and-branches.md) 참고).

---

## 목적별 가이드 (사용자 경로)

| 지금 하려는 일 | 문서 |
|---|---|
| 처음 설치하고 첫 녹음·텍스트를 처리하고 싶다 | [처음 설정과 첫 녹음 처리](guides/getting-started.md) |
| SoundCraft·VAD·영상 스캐너 등 선택 외부 도구와 커스텀 STT 파서를 연결하고 싶다 | [선택 외부 도구와 외부 STT 어댑터](guides/optional-tools.md) |
| 내 회의록·원본 녹음이 GitHub에 실수로 올라가지 않는지 확인하고 싶다 | [개인 기록 보관·브랜치·유출 방지](guides/privacy-and-branches.md) |
| 5단계 상태 머신, 4종 요약 틀, 지식 축적과 2단계 영상 LUT 구조가 궁금하다 | [구조와 스킬](guides/architecture-and-skills.md) |
| 버전별 변경 이력을 보고 싶다 | [변경 이력 (패치노트)](CHANGELOG.md) |

## 설계·검증 검토 (포트폴리오 경로)

| 검토 항목 | 문서 |
|---|---|
| 문제 정의 → 가설 → 2단계 LUT 아키텍처 → 구현 회귀 검증 → 실영상 실측(부분 기각·한계 포함) | [기술 문서 (`docs/technical-report.md`)](docs/technical-report.md) |

---

## 면책 · 라이선스 · 크레딧

- **보안·유출 면책**: 이 저장소는 [Apache License 2.0](LICENSE) §7~§8에 따라 "있는 그대로(AS IS)" 제공됩니다. `.githooks/`는 실수를 줄이는 보조 안전장치일 뿐 절대적인 보안 보장이 아니며, 훅 비활성화·`--no-verify` 강제 실행·`main` 직접 커밋·GitHub 웹 업로드 등으로 발생한 유출은 막지 못합니다. LLM 전송 범위 결정, 사전 점검, 브랜치 운영의 최종 책임은 사용자 본인에게 있습니다.
- **라이선스**: [Apache License 2.0](LICENSE)으로 배포됩니다. 복제·포크·수정·재배포 시 `LICENSE`와 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)를 함께 유지해야 합니다.
- **미동봉 외부 도구·런타임 고지**: `FFmpeg`, `SoundCraft`(`storytold/soundcraft`), `Silero VAD`(`snakers4/silero-vad`), Python `.venv` 선택 패키지(`webrtcvad-wheels`, `onnxruntime`, `numpy`, `opencv-python-headless`, `Pillow`, `imagehash`, `send2trash`) 및 런타임(`Python 3`, `Git`)은 동봉하지 않으며, 출처와 라이선스는 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)에 정리되어 있습니다.
