# 처음 설정과 첫 녹음 처리 (`guides/getting-started.md`)

> [← 대문 (`README.md`)](../README.md) · [선택 외부 도구와 어댑터](optional-tools.md) · [개인 기록·브랜치 보안](privacy-and-branches.md) · [구조와 스킬](architecture-and-skills.md) · [기술 문서 (포폴)](../docs/technical-report.md)

이 문서는 저장소를 처음 내려받은 뒤 git 유출 방지 훅을 켜고, 첫 녹음이나 외부 STT 텍스트를 정리된 회의록으로 만들기까지의 실행 순서를 안내합니다.

---

## 1. 시작 전 준비물 확인

| 필요한 도구 | 역할 | 확인 명령 |
|---|---|---|
| 에이전트 (공식 지원: **Claude Code**, **Google Antigravity**) | 프로젝트 헌법(`AGENTS.md` = `CLAUDE.md`)과 `process-meeting` 스킬(`.agents/skills/` = `.claude/skills/`) 실행 | 각 도구 설치 확인 |
| **Git** (Windows는 Git Bash 포함) | `main`/`meetings` 브랜치 분리와 `.githooks/` 유출 방지 훅 실행 | `git --version` |
| **Python 3.11 이상** | CLI 스크립트(`meeting.py`) 실행(표준 라이브러리만 사용) | `python --version` |
| **FFmpeg / FFprobe** | 음성·영상 길이 측정, Opus/mp3 변환, 다시 듣기 클립, 영상 프레임 추출 | `ffmpeg -version` |

- 별도 전역 스킬이나 전역 헌법이 없어도 **이 저장소 하나만으로 단독 동작**합니다.
- 무음 절단 전처리(`SoundCraft` + VAD), 2단계 장표 인덱서(`OpenCV`), OS 휴지통 정리(`send2trash`)는 선택 기능입니다. 설치하지 않아도 기본 회의록 파이프라인과 1단계 영상 폴백은 동작합니다(상세: [선택 외부 도구와 외부 STT 어댑터](optional-tools.md)).

---

## 2. 저장소 설정 (최초 1회)

1. 이 저장소를 복제(clone)하거나 포크(fork)합니다.
2. 내려받은 폴더에서 개인 회의록 유출 방지 훅을 켭니다.

   ```sh
   git config core.hooksPath .githooks
   ```

3. 훅과 기본 도구가 정상 동작하는지 임시 환경에서 검증할 수 있습니다.

   ```sh
   python -B -X utf8 -m unittest discover -s .githooks/tests
   python -B -X utf8 -m unittest discover -s .agents/skills/process-meeting/scripts/tests
   ```

4. 개인 회의록을 기록할 `meetings` 브랜치를 만들고 그 브랜치로 전환합니다(아직 없다면).

   ```sh
   git switch -c meetings
   ```

5. *(Google Antigravity 선택 사항)* 세션이 열릴 때 `inbox/`의 새 파일을 자동 점검하는 훅을 등록하려면 아래를 실행합니다. 폴더를 옮겼으면 다시 실행합니다.

   ```sh
   python -X utf8 .agents/skills/process-meeting/scripts/install_hook.py
   ```

   훅을 켜지 않아도 `/process-meeting` 첫 단계(`M scan`)가 같은 점검을 수행합니다.

---

## 3. 첫 녹음·텍스트 처리 흐름

`M`은 `python -X utf8 .agents/skills/process-meeting/scripts/meeting.py`의 줄임입니다. 평소에는 직접 명령을 칠 필요 없이 `inbox/`에 파일을 넣고 에이전트에게 요청하면 됩니다.

### 경로 A — 에이전트가 직접 받아쓰기 (음성을 들을 수 있는 모델)
1. 원본 녹음(`.mkv`, `.mp4`, `.m4a`, `.wav` 등)을 `inbox/`에 넣습니다.
2. 음성을 직접 들을 수 있는 모델로 새 대화를 열고 `/process-meeting`으로 전처리·받아쓰기를 요청합니다.
3. 에이전트가 무음 제거 전처리(`M prep --for agent`) 또는 무절단 압축(`M audio`)으로 겹치는 10분 Opus 조각을 만든 뒤, 잘린 소리에 말이 섞였는지 검사(`M audit`)하고 회의로 편입(`M file`)합니다.
4. 조각별로 받아쓴 뒤 불명료 구간은 필터로 다시 듣고(`M clip`), 경계를 이어(`M received`) 화자를 묶습니다(`M unify`).

### 경로 B — 외부 STT 텍스트 가져오기 (모든 지원 하네스)
1. 전처리만 먼저 하고 싶다면 녹음을 `inbox/`에 넣고 `M prep inbox/<녹음> --for external`로 64kbps 모노 `.prep.mp3`를 만든 뒤 원하는 외부 STT 도구에 올립니다.
2. 외부 STT가 만든 `.txt`(내장 중립 타임스탬프 형식 또는 `importers.json` 커스텀 파서 지원 형식)나 `.md`를 `inbox/`에 넣습니다.
3. 에이전트에게 `/process-meeting`으로 처리를 요청하면 `M scan`이 `.txt`를 프론트매터가 있는 `.md`로 변환(원본 보존)하고 회의로 편입합니다.

### 그다음은 두 경로가 완전히 같습니다
1. **영상 2단계 장표 인덱싱(영상 녹화일 때만, 선택)**: 에이전트가 장표 위주 영상인지 묻고(무응답 시 샘플링 자동 판별), 장표 위주면 전환 프레임을 미리 추출해 둡니다. 받아쓰기·요약 중 화면 확인이 필요할 때만 `M frame`으로 해당 시점 이미지를 꺼내 봅니다.
2. **화자 확인**: 에이전트가 대표 발언과 지난 회의의 사람을 보여 주면 이름을 답합니다(`M speakers --map`).
3. **요약·시간대·칩·검증**: 녹음 종류(`meeting`, `lecture`, `interview`, `general`)에 맞는 틀로 `timeline.md`, `minutes.md`, `review.md`를 만들고 `M check`를 통과하면 `ready` 상태가 됩니다.
4. **검토와 원본 정리**: 사용자가 내용을 확인했다고 답하면 `done`으로 바뀌며, `processing/`에 보관된 원본 녹음은 **사용자가 허락할 때만** `M media-purge`로 OS 휴지통에 옮깁니다(영구 삭제하지 않음).
5. **시리즈별 지식 축적**: 에이전트가 용어·사람·자주 틀린 말·열린 할 일을 근거와 함께 판단해 `series/<시리즈>/knowledge/`와 `decisions.md`에 기록합니다.

---

## 4. 자주 부딪히는 주의사항

- **음성을 듣지 못하는 하네스(예: 텍스트 전용 환경)**: 경로 A의 직접 받아쓰기와 잘린 조각 검사(`M audit`)는 실행하지 않고 멈춥니다. 경로 B(외부 STT 결과물 투입)와 요약·화자 확인·지식 축적은 그대로 동작합니다.
- **LLM 전송 주의**: 직접 받아쓰기나 영상 프레임 확인(`M frame`)을 실행하면 오디오 조각과 추출 프레임이 연결된 LLM 프로바이더로 전송됩니다. 화면에 비밀번호·메신저·민감 정보가 없는지 먼저 확인하세요.
- **브랜치 유지**: 평소 회의록 처리는 `meetings` 브랜치에서 하고, 하네스 코드를 수정할 때만 별도 `main` 워크트리를 씁니다([개인 기록 보관·브랜치·유출 방지](privacy-and-branches.md)).
