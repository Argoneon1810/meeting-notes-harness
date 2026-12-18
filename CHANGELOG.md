# 변경 이력 (`CHANGELOG.md`)

이 문서는 `meeting-notes-harness` 공개 저장소의 버전별 주요 변경을 기록합니다. 버전 표기는 [Semantic Versioning 2.0.0](https://semver.org/lang/ko/)을 따릅니다.

---

## [Unreleased]

### 변경
- **공개 문서 전면 재작성 및 분리**: `docs/technical-report.md`를 [`docs/portfolio-overview.md`](docs/portfolio-overview.md)(설계 개요·책임 경계·향후 과제)와 [`docs/video-lut-report.md`](docs/video-lut-report.md)(2단계 비디오 LUT 구현 검증·실측 결과·한계)로 분리하고, `README.md`와 `guides/` 4편을 실제 코드·측정 근거에 맞춰 다시 작성했습니다.
- **검증 범위와 트레이드오프 명시**: Claude Code 오디오 모달리티 미검증·타 하네스 이론상 대체 가능(미검증)·선택 세션 시작 훅 매핑 기여 안내, `SoundCraft` `Strip Silence` 정적 임계값 설명 정정, `audit` 전수 감사 시 `agent` 경로 입력 오디오 절감 상쇄 및 향후 사람 주도 검토 전환 과제를 문서에 반영했습니다.

---

## [v0.1.0] - 2026-12-18

공개 저장소 첫 릴리스입니다.

### 추가
- **녹음 → 회의록 단일 파이프라인 스킬 (`process-meeting`)**: `.agents/skills/process-meeting/` 및 Claude Code용 `.claude/skills/process-meeting/` 동등 구성, `AGENTS.md` = `CLAUDE.md` 프로젝트 헌법.
- **4종 녹음 유형 요약 틀과 5단계 상태 머신**: 회의(`meeting`), 강의·발표(`lecture`), 인터뷰·상담(`interview`), 기타(`general`)별 요약 템플릿, 화자 확인, 근거 시각 검증(`M check`), 시리즈별 지식 축적(`people`, `glossary`, `corrections`, `context`) 및 결정 대장(`decisions.md`).
- **음성 전처리 및 다시 듣기 도구**: 이중 VAD(WebRTC + Silero) + 바닥 소리 기반 보수적 무음 절단(`SoundCraft`), 음압 정규화, 잘린 소리 감사(`M audit`), 겹치는 10분 Opus 조각 분할, 불명료 구간 필터 클립 추출(`M clip`).
- **영상 2단계 독립 LUT 및 통합 미디어 생명주기**: 1단계 샘플 실측 오프셋 역매핑(`lut1`), 2단계 장표 변화율 인덱서(`slides-probe`, `slides-index`, `slides-refine`), 온디맨드 프레임 조회(`M frame`), 원본 미디어 `processing/` 단일 보관 및 사용자 허락 기반 OS 휴지통 이동(`M media-purge`).
- **범용 외부 STT 어댑터 경계 (`external_stt/`)**: 내장 중립 타임스탬프 파서 + 저장소 밖 로컬 설정(`~/.config/meeting-notes-harness/importers.json` / `MEETING_NOTES_IMPORTERS`)을 통한 사용자 정의 파서 연결 및 상태 조회(`M importers`).
- **개인 회의록 유출 방지 훅 (`.githooks/`)**: `main`(뼈대)과 `meetings`(개인 회의록) 단방향 분리(`pre-commit`, `reference-transaction`, `pre-push`) 및 회귀 시험.
- **독자 분기형 문서 체계**: 대문 `README.md`, 사용자용 목적별 가이드 4종(`guides/`), 포트폴리오 검토자용 논문식 기술 문서(`docs/technical-report.md`), `LICENSE`(Apache 2.0), `THIRD_PARTY_NOTICES.md`.
