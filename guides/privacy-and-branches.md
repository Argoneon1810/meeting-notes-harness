# 개인 기록 보관·브랜치·유출 방지 (`guides/privacy-and-branches.md`)

> [← 대문 (`README.md`)](../README.md) · [처음 설정](getting-started.md) · [선택 외부 도구와 어댑터](optional-tools.md) · [구조와 스킬](architecture-and-skills.md) · [기술 문서 (포폴)](../docs/technical-report.md)

이 저장소는 공개할 수 있는 하네스 본체와 개인 회의록·녹음을 **브랜치, `.gitignore`, git 훅(`.githooks/`)**으로 분리해 관리합니다. 어떤 파일이 어디에 저장되고 실수 유출을 어떻게 막는지 설명합니다.

---

## 1. 브랜치와 폴더별 보관 위치

| 구분 | 포함되는 파일 | 원격 푸시 | 비고 |
|---|---|---|---|
| `main` (공유용 뼈대) | `AGENTS.md`, `CLAUDE.md`, `.agents/skills/`, `.claude/skills/`, `.githooks/`, `guides/`, `docs/technical-report.md`, `README.md`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `CHANGELOG.md`, `inbox/.gitkeep` | 가능 | 개인 회의록·녹음·로컬 훅 경로 없음 |
| `meetings` (개인 회의록 브랜치) | `main` 내용 + `series/`(회의록·화자·지식), `decisions.md`(결정 대장), `.agents/overrides/`, `.agents/hooks.json` | **git 훅이 차단** | 공개 원격으로 푸시하지 않음 |
| git 비추적 폴더 (로컬 디스크 전용) | `inbox/`(새 녹음·임시 파일), `processing/`(처리 중 원본 녹음·프레임), `.venv/`, `.worktrees/`, `series/.../source/*.opus` | `.gitignore` 무시 | 원격에 올라가지 않으므로 원본 백업은 직접 관리 |

---

## 2. `.githooks/`가 차단하는 3가지

`git config core.hooksPath .githooks`를 켜 두면 아래 3가지를 자동으로 막습니다.

1. **브랜치 혼입 커밋 차단 (`pre-commit`)**: `meetings`(및 `meetings-work/*`)에는 개인 내용만, `main` 등 그 밖의 브랜치에는 뼈대 파일만 커밋할 수 있습니다(단방향 병합 마무리는 예외).
2. **`main` 포인터 오염 차단 (`reference-transaction`)**: Fast-Forward 병합이나 `git reset`을 포함해 `main`이 개인 회의 자료가 있는 이력을 가리키려 하면 즉시 차단합니다. 합치는 방향은 **`main` → `meetings` 하나뿐**입니다.
3. **개인 자료 이력 원격 푸시 차단 (`pre-push`)**: 브랜치 이름을 바꾸더라도 커밋 이력에 `series/`, `inbox/`( `.gitkeep` 제외), `decisions.md`, `.agents/overrides/`, `.agents/hooks.json`이 포함되어 있으면 원격 푸시를 차단합니다.

훅이 정상 동작하는지는 임시 저장소에서 언제든 검증할 수 있습니다.

```sh
python -B -X utf8 -m unittest discover -s .githooks/tests
```

### 2.1 보안 한계와 면책 조항

`.githooks/`는 실수를 줄이기 위한 **보조 안전장치(best-effort)**이며, 아래 상황에서는 유출을 막지 못합니다.

- `git config core.hooksPath .githooks`가 꺼져 있거나 훅 파일이 수정·삭제된 경우
- `git commit --no-verify`, `git push --no-verify`처럼 훅을 건너뛰는 강제 옵션을 쓴 경우
- GitHub 웹 UI나 외부 GUI 클라이언트로 파일을 직접 업로드한 경우
- `main`의 문서나 코드 안에 회의 내용·실명·비밀번호를 직접 써 넣은 경우

본 저장소는 [Apache License 2.0](../LICENSE) §7~§8에 따라 **"있는 그대로(AS IS)"** 제공됩니다. 브랜치 운영, 푸시 전 최종 확인, 개인정보 보호의 최종 책임은 사용자 본인에게 있습니다.

---

## 3. 원본 녹음 생명주기 (`processing/` → OS 휴지통)

- **단일 보관**: `M file`로 회의를 편입하면 원본 녹음(영상·음성 공통)과 전처리 중간물은 공통 git 저장소 루트의 `processing/<시리즈>__<회의>/`로 이동해 보관합니다(git 비추적).
- **자동 삭제 금지**: 회의가 검토 완료(`done`)로 확정되어도 원본을 바로 지우지 않고 `purge_pending`(정리 허락 대기)으로만 전환합니다.
- **사용자 허락 후 OS 휴지통 이동**: `M scan`이 매 세션 시작마다 용량과 함께 정리 여부를 묻고, 사용자가 허락한 뒤에만 `M media-purge <회의>`로 OS 휴지통(`send2trash`)에 옮깁니다. 영구 삭제(`rm`/`unlink`)로 폴백하지 않으므로 실수 시 휴지통에서 복원할 수 있습니다.

---

## 4. 하네스 수정과 공개·비공개 동시 관리

- **개인 작업장에서는 `meetings` 브랜치에 머무세요.** 하네스 본체(스킬·스크립트·가이드)를 고칠 때는 `.worktrees/`에 별도 `main` 워크트리를 열어 수정·시험·커밋한 뒤 `meetings`에서 `git merge main`으로 당겨 옵니다.
- **비공개 GitHub 리포 백업까지 병행하고 싶다면**: 공개 리포(하네스 뼈대 전용)와 비공개 리포(회의록·비공개 외부 STT 어댑터 포함)를 **서로 다른 로컬 폴더·git 저장소 2개**로 물리 분리해 두고, 비공개 폴더가 공개 리포를 업스트림(`upstream`)으로 받아 쓰는 방식이 오푸시 사고를 구조적으로 막아 가장 안전합니다.

---

## 5. LLM 전송 및 클라우드 동기화 주의

- **LLM 프로바이더 전송**: 에이전트 직접 받아쓰기(`agent`), 잘린 조각 검사(`M audit`), 영상 프레임 조회(`M frame`)·경량 비전 정제(`slides-refine`)는 오디오 조각과 추출 이미지를 연결된 LLM 프로바이더로 보냅니다. 화면에 비밀번호·메신저·민감 자료가 찍히지 않았는지, 참석자 동의가 필요한 녹음인지 미리 확인하세요.
- **실시간 클라우드 동기화 폴더 주의**: OneDrive, Google Drive, Dropbox, iCloud Drive 같은 자동 동기화 폴더 안에 저장소를 두면 `.gitignore`·`.githooks/`와 무관하게 `inbox/`, `processing/`, `series/`와 `.git/` 이력이 클라우드로 자동 업로드됩니다. 민감한 녹음은 동기화 대상 밖의 로컬 디스크에서 다루세요.
