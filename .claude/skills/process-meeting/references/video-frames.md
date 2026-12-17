# 영상 프레임 조회·2단계 장표 인덱싱 (`video-frames.md`)

읽는 이: 영상이 연결된 회의(`meeting.json["video"]`가 있음)를 처리하는 에이전트.
공통부에는 모델 등급과 절차 원칙만 적고, 하네스마다 다른 타이머·서브에이전트 도구와 모델 이름은 맨 아래 부록에 둔다.

---

## 1. 언제 이 문서를 따르는가

1. **`M file` 직후 (2단계 장표 인덱싱 진입)**: `meeting.json["video"]`가 있을 때만 실행한다(순수 음성은 생략). `M file` 스크립트가 자동으로 연쇄 실행하지 않으며, 에이전트가 독립 절차로 진행한다.
2. **받아쓰기(`transcript.md`)·요약(`minutes.md`, `timeline.md`) 중 시각 확인 필요 시 (`M frame`)**: 오디오나 글만으로 해결되지 않는 신호가 있을 때만 필요한 시점의 프레임을 인출한다.

---

## 2. 2단계 장표 여부 판단과 비차단 3분 질의

### 사전 지시 확인
- 사용자가 이번 대화에서 이미 "장표 위주" 또는 "장표 아님"을 말했으면 다시 묻지 않고 `M slides-probe <회의> --record --decided-by user --is-slides true|false --reason "사용자 사전 지시"`로 기록한다.
- 사용자가 `M slides-index <회의> --force`를 직접 지시했으면 질의 없이 즉시 실행한다.

### 비차단 질의와 3분 대기
- 사전 지시가 없으면 **블로킹 질문 도구(`AskUserQuestion` 등)를 절대 쓰지 않는다.** 오래 걸리는 녹화 처리 중에 사용자가 자리를 비우면 전체 파이프라인이 멈추기 때문이다.
- 일반 텍스트로 `"이 영상이 장표 위주 영상인지"` 묻고, 하네스 부록에 따라 최대 3분 비차단 타이머를 건 뒤 턴을 종료한다.
  - **3분 이내 사용자 응답 시**: 타이머가 자동 취소되며, `M slides-probe <회의> --record --decided-by user --is-slides true|false --reason "사용자 응답"`을 기록한다.
  - **무관한 이벤트로 조기 깨어남 시**: 장표 여부 답변인지 확인하고 무관하면 남은 시간만큼 타이머를 다시 건다.
  - **3분 이후 지연 반대 답변 시**: 사용자 의사를 우선한다. "장표 아님"이면 `video/slides.*.json`과 `processing/<시리즈>__<회의>/frames/`를 비우고, "장표 맞음"이면 `M slides-index <회의> --force`로 덮어쓴다.

### 3분 무응답 → `M slides-probe` + 별도 경량 비전 세션 판별
1. `M slides-probe <회의>`를 실행해 중앙 70% SSIM 정적 비율(`static_ratio`), Canny 에지 밀도(`edge_density`), 1차 수치 힌트(`slides` | `non-slides` | `borderline`), 저해상도 샘플(`processing/.../probe/p_01.jpg`…) JSON을 얻는다.
2. **최종 판별은 항상 주 모델과 분리된 별도 경량 비전 서브에이전트 세션이 수행한다.** 주 모델 컨텍스트에 샘플 이미지를 직접 넣지 않는다(비전 오염 방지).
   - 서브에이전트 지시: `samples` 경로 이미지와 `metrics`·`hint`를 보고, 실시간 IDE/터미널/문서 화면공유가 아닌 PPT·PDF·발표 장표 위주 영상인지 판단해 `is_slides`(true/false)와 한 줄 `reason`만 반환하게 한다.
3. 판별 결과를 `M slides-probe <회의> --record --decided-by auto-probe --is-slides true|false --hint <hint> --reason "…"`로 기록한다.
4. **서브에이전트 실패·쿼타 소진·비전 미지원 시**: 안전하게 `M slides-probe <회의> --record --decided-by probe-fallback --is-slides false --reason "…"`로 기록하고 1단계 `ffmpeg` 단건 폴백으로 격리 진행하며, 사용자가 원하면 사후 `M slides-index <회의> --force`로 실행할 수 있음을 알린다.

---

## 3. 기계식 장표 추출과 별도 경량 비전 세션 배치 정제

1. `is_slides: true`이면 `M slides-index <회의>`를 실행한다.
   - `.venv` 격리 워커가 VFR 타임스탬프 기반 2fps 스트리밍과 4분류 상태 머신으로 전환 전후(`first`·`pre`·`post`·`last`) 원본 해상도 프레임을 `processing/<시리즈>__<회의>/frames/`에 저장하고 `video/slides.raw.json`을 만든다.
   - 서킷 브레이커(`600장/시간`) 초과 시 `aborted_too_many_frames`로 중단하고 1단계 `ffmpeg` 단건 폴백을 유지한다.
2. `M slides-refine <회의> --pending`으로 미정제 목록과 긴 변 `1280px` 임시 이미지(`processing/.../refine-tmp/`) 경로를 조회한다.
   - **`over_cap: true`(후보 300장 초과)**: 경량 모델 자동 정제를 생략하고 `slides.raw.json` 무료 조회 상태로 진행하며 사용자에게 알린다(수동 실행은 가능).
3. **별도 경량 비전 서브에이전트 세션 배치 정제**:
   - 미정제 프레임을 **10~15장 단위 배치**로 나누고, 배치 경계 중복을 놓치지 않도록 **직전 배치의 마지막 유지 프레임 1~2장을 참고 맥락으로 겹쳐 전달**한다.
   - 경량 모델은 시각 판단 필드 5개만 JSON 목록으로 출력한다(`valid_from`·`valid_to`는 스크립트가 계산하므로 출력하지 않음):
     ```json
     [
       {
         "frame_id": "f_0001",
         "keep": true,
         "duplicate_of": null,
         "label": "1장 아키텍처 개요",
         "keywords": ["아키텍처", "LUT"]
       },
       {
         "frame_id": "f_0002",
         "keep": false,
         "duplicate_of": "f_0003",
         "label": "전환 중 중복 프레임",
         "keywords": []
       }
     ]
     ```
   - 비-장표 구간(브라우저·IDE 데모 등)은 `keep: false, duplicate_of: null`로 표시한다.
   - 배치마다 `M slides-refine <회의> --file <배치.json> --refined-by <모델식별자>`로 업서트 병합한다. 중단되어도 다음 세션이 `--pending`으로 이어서 재개할 수 있으며 `slides.raw.json`은 불변 유지된다.

---

## 4. 온디맨드 프레임 조회 (`M frame`)와 모달 반영 경계

### 호출 조건 (불확실 신호가 없는 구간은 호출하지 않음)
- ① 화면을 가리키는 지시어("이거", "저거", "여기", "위 표/코드")
- ② `[불명]` 또는 발음이 뭉개진 고유명사·전문용어·코드 식별자
- ③ 외부 STT 받아쓰기 글에서 문맥상 오인식이 의심되는 줄

### 명령 사용
- 받아쓰기 조각 글(`transcript.partN.md`)의 로컬 시각이면 `--part N`을 붙인다:
  `M frame <회의> --at 03:15 --part 2`
- 이은 글(`transcript.md`)이나 외부 STT 글의 시각이면 `--part` 없이 호출한다:
  `M frame <회의> --at 12:34`
- 전환 직전·직후로 어긋나거나 특정 순간의 중간 화면이 꼭 필요하면 `--at`을 ±1~2초 옮기거나 `--force-ffmpeg`를 쓴다.
- 반환 JSON의 `frames[].file` 이미지를 하네스의 파일 읽기 도구로 직접 확인한다.

### 시각 간섭 방지 경계 (오디오·비전 동일 지위 유지)
- **받아쓰기(`transcript.md`)**: 실제 발화된 불명료 용어·고유명사·지시어 표기를 확정하는 원시 근거로만 쓰고, 화자가 말하지 않은 장표 문구를 새 발화로 창작하지 않는다.
- **요약(`minutes.md`·`timeline.md`)**: 이미 확정된 `transcript.md` 원문은 고치지 않고, 프레임으로 확인한 지시어·용어·장표 맥락을 요약에 반영한다. 음성을 다시 들을 수 없는 하네스에서는 발음 유사성 + 화면 지시 맥락이 일치할 때만 반영하고, 발음·문맥이 어긋나 화면 글자만 다르면 덮어쓰지 않고 `review.md`에 확인 필요로 남긴다.

---

## 부록: 하네스마다 다른 것

| 항목 | Google Antigravity | Claude Code |
|---|---|---|
| 이미지 확인 (주 모델) | `read_file`로 반환된 `.jpg` 확인 | `Read` 도구로 반환된 `.jpg` 확인 |
| 비차단 3분 질의 | 일반 텍스트로 질문 + `schedule(DurationSeconds=180, TimerCondition="any", ...)` 호출 후 턴 종료. 무관한 이벤트로 조기 깨어나면 남은 시간 재설정 | `AskUserQuestion` 절대 금지. 비차단 one-shot wakeup 타이머가 있으면 동일하게 3분 대기; 없는 환경이면 일반 텍스트 안내만 남기고 즉시 `M slides-probe` 자가 판별로 진행하며, 사용자가 사후 지시하면 `M slides-index --force` 또는 2단계 폐기로 덮어씀 |
| 별도 경량 비전 서브에이전트 (판별·정제) | `swarm(action="add", model=<가벼운 비전 지원 등급>, workspace="inherit")`으로 별도 세션 실행 후 `swarm(action="kill")`로 즉시 회수 | `Agent(model=<경량 비전 지원 등급>)`으로 별도 서브에이전트 세션 실행 |
