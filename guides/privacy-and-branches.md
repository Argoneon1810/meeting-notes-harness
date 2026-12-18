# 개인 기록 보관과 유출 방지

> [← 대문](../README.md) · [처음 설정](getting-started.md) · [선택 외부 도구와 어댑터](optional-tools.md) · [구조와 스킬](architecture-and-skills.md)

공개할 수 있는 하네스 뼈대와 개인 회의록·녹음이 어디에 나뉘어 저장되고, `.githooks/`가 무엇을 막으며 무엇은 막지 못하는지 정리한 안내입니다.

---

## 1. 브랜치와 폴더별 보관 위치

| 구분 | 포함되는 파일 | 원격 푸시 | 비고 |
|---|---|---|---|
| `main` (공유용 뼈대) | `AGENTS.md`, `CLAUDE.md`, `.agents/skills/`, `.claude/skills/`, `.githooks/`, `guides/`, `docs/portfolio-overview.md`, `docs/video-lut-report.md`, `README.md`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `CHANGELOG.md`, `inbox/.gitkeep` | 가능 | 개인 회의록·녹음·로컬 훅 경로 없음 |
| `meetings` (개인 회의록 브랜치) | `main` 내용 + `series/`(회의록·화자·지식), `decisions.md`(결정 대장), `.agents/overrides/`, `.agents/hooks.json` | **기본 `pre-push`가 차단** | 공개 원격으로 푸시하지 않음 |
| git 비추적 영역 (로컬 디스크 전용) | `inbox/`(새 파일·임시 파일), `processing/`(보관 중인 원본 녹음·프레임), `.venv/`, `.worktrees/`, 음성·영상 파일(`*.opus`, `*.mp3`, `*.mkv`, `*.mp4` 등) | `.gitignore` 제외 | 어느 브랜치에도 커밋되지 않으므로 중요한 원본은 별도로 백업 |

---

## 2. `.githooks/`가 막는 3가지와 한계

`git config core.hooksPath .githooks`를 켜 두면 아래 세 가지를 자동으로 차단합니다.

1. **브랜치 혼입 커밋 차단 (`pre-commit`)**: `meetings`(및 `meetings-work/*`)에서는 회의 자료만, `main` 등 그 밖의 브랜치에서는 뼈대 파일만 커밋할 수 있습니다(병합 마무리는 예외).
2. **`main` 이력 오염 차단 (`reference-transaction`)**: Fast-Forward 병합이나 `git reset`을 포함해 `main`이 회의 자료가 담긴 이력을 가리키려 하면 즉시 막습니다. 병합 방향은 **`main` → `meetings` 하나뿐**입니다.
3. **회의 자료 이력 푸시 차단 (`pre-push`)**: 브랜치 이름을 바꾸더라도 커밋 이력에 `series/`, `inbox/`(`.gitkeep` 제외), `decisions.md`, `.agents/overrides/`, `.agents/hooks.json`이 들어 있으면 푸시를 막습니다.

훅 동작은 임시 저장소에서 언제든 시험할 수 있습니다.

```sh
python -B -X utf8 -m unittest discover -s .githooks/tests
```

### 한계와 면책
`.githooks/`는 실수를 줄이기 위한 보조 안전장치(best-effort)이며, 아래 상황은 막지 못합니다.

- `git config core.hooksPath .githooks`가 꺼져 있거나 훅 파일이 수정·삭제된 경우
- `git commit --no-verify`, `git push --no-verify`처럼 훅을 건너뛰는 옵션을 쓴 경우
- GitHub 웹 UI나 외부 GUI 클라이언트로 파일을 직접 올린 경우
- `main` 브랜치의 코드나 문서에 회의 내용·실명·비밀번호를 직접 써 넣은 경우

이 저장소는 [Apache License 2.0](../LICENSE) §7~§8에 따라 **"있는 그대로(AS IS)"** 제공됩니다. 브랜치 관리, 푸시 전 최종 확인, 개인정보 보호의 최종 책임은 사용자 본인에게 있습니다.

---

## 3. 원본 녹음 보관과 휴지통 정리

- **단일 보관**: 회의로 편입(`meeting.py file`)할 때 원본 녹음(영상·음성 공통)과 전처리 중간물은 프로젝트 루트의 `processing/<시리즈>__<회의>/`로 옮겨 보관합니다(git 비추적).
- **자동 삭제 금지**: 사용자가 회의록 검토를 마쳐 `done`이 되어도 원본을 바로 지우지 않고 정리 허락 대기(`purge_pending`) 상태로만 바꿉니다.
- **허락 후 휴지통 이동**: 세션 점검(`meeting.py scan`)이 용량과 함께 정리 여부를 알리고, 사용자가 허락한 뒤에만 `meeting.py media-purge <회의>`로 OS 휴지통(`send2trash`)에 옮깁니다. 영구 삭제(`rm`/`unlink`)로 폴백하지 않으므로 실수했을 때 휴지통에서 되살릴 수 있습니다.

---

## 4. 하네스 수정과 비공개 원격 백업

- **하네스 코드를 고칠 때**: 일상 회의 처리는 `meetings` 브랜치에 머무르고, 스킬·스크립트·가이드를 수정할 때는 `.worktrees/`에 별도 `main` 워크트리를 열어 수정·커밋한 뒤 `meetings`에서 `git merge main`으로 당겨 옵니다.
- **비공개 원격 백업을 병행할 때**: 이 저장소의 기본 `pre-push` 훅은 회의 자료가 포함된 푸시를 원격과 무관하게 전부 차단합니다. 비공개 GitHub 리포 백업까지 쓰고 싶다면 공개 리포(하네스 뼈대 전용)와 비공개 실무 리포를 **로컬 폴더·원격 2개로 물리 분리**해 두고, 비공개 폴더 쪽 `pre-push`에서만 지정된 비공개 원격을 허용하면서 공개 업스트림(`upstream`)을 차단하는 구성을 권장합니다.

---

## 5. 외부 전송과 동기화 폴더 주의

- **LLM 프로바이더 전송**: 직접 받아쓰기(`agent`), 잘린 조각 검사(`meeting.py audit`), 영상 프레임 조회(`meeting.py frame`)와 경량 비전 정제(`slides-refine`)를 실행하면 오디오 조각과 추출 이미지가 연결된 LLM 프로바이더로 전송됩니다. 화면에 비밀번호·메신저·민감 자료가 찍히지 않았는지, 참석자 동의가 필요한 녹음인지 미리 확인하세요.
- **외부 MCP 서버·확장 도구**: 에이전트에 연결한 외부 MCP 서버나 플러그인은 이 저장소의 규칙과 별도로 로컬 파일이나 대화 맥락을 외부로 보낼 수 있습니다.
- **클라우드 자동 동기화 폴더**: OneDrive, Google Drive, Dropbox, iCloud Drive 같은 실시간 동기화 폴더 안에 저장소를 두면 `.gitignore`·`.githooks/`와 무관하게 `inbox/`, `processing/`, `series/`와 `.git/` 이력이 자동으로 올라갑니다. 민감한 녹음은 동기화 대상 밖의 로컬 디스크에서 다루세요.
