# 선택 외부 도구와 외부 STT 어댑터 (`guides/optional-tools.md`)

> [← 대문 (`README.md`)](../README.md) · [처음 설정](getting-started.md) · [개인 기록·브랜치 보안](privacy-and-branches.md) · [구조와 스킬](architecture-and-skills.md) · [기술 문서 (포폴)](../docs/technical-report.md)

이 저장소의 핵심 CLI(`meeting.py`)는 **Python 3.11+ 표준 라이브러리**만으로 실행됩니다. 무음 절단 전처리, 2단계 장표 스캐너, OS 휴지통 정리, 커스텀 외부 STT 파서가 필요할 때만 아래 선택 외부 도구를 설치하거나 연결해 쓸 수 있습니다.

---

## 1. 선택 외부 도구 (미동봉 · 무승인 자동 설치 금지)

이 저장소는 아래 외부 도구의 소스 코드·바이너리·패키지·모델 가중치를 **동봉·재배포·자동 설치하지 않습니다**. 사용자가 자기 기기에 직접 설치한 경우에만 스크립트가 호출하며, 미설치 환경에서는 안전하게 폴백하거나 설치 안내 후 멈춥니다.

| 도구 / 구성요소 | 역할 | 환경 변수 재정의 | 미설치 시 동작 및 대안 |
|---|---|---|---|
| **FFmpeg (`ffmpeg`, `ffprobe`)** | 길이 측정, Opus/mp3 변환, 다시 듣기 클립, 1단계 영상 프레임 추출 및 SSIM 샘플링 | `PATH`에서 탐색 | 음성·영상 변환 명령이 설치 안내를 내고 종료. 이미 외부 텍스트만 넣는 경로는 FFmpeg 없이도 동작 |
| **SoundCraft (`soundcraft-cli`)** | VAD가 판정한 무음 구간 절단(`edit.clear` · `edit.space_clips`) 및 영상 1단계 LUT용 실측 클립 좌표 추출 | `SOUNDCRAFT_CLI` | 탐지 순서: `SOUNDCRAFT_CLI` → `PATH` → Windows 기본 자리(`C:\Program Files\SoundCraft\soundcraft-cli.exe`). 없으면 `--no-cut` 또는 `M audio`(무절단 정규화·조각)로 대체 |
| **VAD 패키지 + Silero ONNX (`.venv`)** | WebRTC VAD + Silero VAD로 말소리 판정(작은 목소리 보호) | `MEETING_VAD_PYTHON`, `MEETING_SILERO_MODEL` | VAD 엔진이 0개면 **아무것도 자르지 않고** 정규화·변환만 수행(작은 목소리 손실 방지) |
| **영상 스캐너 패키지 (`.venv`)** | 2단계 장표 전환 감지기(`M slides-index`) | `MEETING_VIDEO_PYTHON` | 미설치 시 1단계 `lut1` + `ffmpeg` 단건 프레임 추출 폴백은 그대로 유지, `slides-index`만 설치 안내 후 종료 코드 `2` |
| **`send2trash` (`.venv`)** | 완료(`done`) 후 사용자 허락 시 원본 미디어를 OS 휴지통으로 안전 이동(`M media-purge`) | `MEETING_VIDEO_PYTHON` | 미설치 시 **영구 삭제(`rm`)로 폴백하지 않고** 설치 안내 후 종료 코드 `2`로 멈춤 |

- **설치 동의 원칙**: 에이전트는 사용자 승인 없이 패키지나 바이너리를 설치하지 않습니다.
- **출처와 라이선스**: 모든 미동봉 외부 도구의 공식 저장소 URL과 확인일 기준 라이선스는 [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)에 정리되어 있습니다.

---

## 2. 선택 가상환경(`.venv`)과 SoundCraft 설치 안내

### 2.1 Python `.venv` (VAD · 2단계 영상 스캐너 · OS 휴지통)
공통 저장소 루트에서 한 번만 구성합니다(`.venv/`는 `.gitignore`에 포함됨).

```sh
# 1) Python 3.11+ 가상환경 생성 (Windows 예시; macOS/Linux는 python3 -m venv .venv)
py -3.11 -m venv .venv

# 2) 필요한 패키지 설치 (Windows: .venv/Scripts/python, macOS/Linux: .venv/bin/python)
.venv/Scripts/python -m pip install webrtcvad-wheels onnxruntime numpy send2trash opencv-python-headless Pillow imagehash
```

- **Silero VAD 모델 배치**: [`snakers4/silero-vad`](https://github.com/snakers4/silero-vad) (MIT License)의 `src/silero_vad/data/silero_vad.onnx` 파일을 내려받아 `.venv/models/silero_vad.onnx`에 둡니다(다른 경로라면 `MEETING_SILERO_MODEL` 환경 변수로 지정).
- `.worktrees/` 안에서 전처리·영상 스캔을 실행할 때는 프로젝트 루트의 `.venv` 경로를 `MEETING_VAD_PYTHON`, `MEETING_VIDEO_PYTHON`으로 지정할 수 있습니다.

### 2.2 SoundCraft (`soundcraft-cli`)
- **출처**: [`storytold/soundcraft`](https://github.com/storytold/soundcraft) (Apache License 2.0, 브랜드 자산은 별도 `LICENSE-brand.txt`).
- 공식 릴리스에서 사전 빌드 바이너리를 설치하거나 소스에서 빌드한 뒤, `PATH`에 등록하거나 `SOUNDCRAFT_CLI` 환경 변수에 실행 파일 경로를 지정합니다.
- 이 하네스는 SoundCraft의 자체 `Strip Silence`(-48 dB 고정)를 쓰지 않고, `silence.py`(이중 VAD + 바닥 소리)가 계산한 구간만 `soundcraft-cli`의 무창 스크립트 모드로 절단한 뒤 `--inspect --compact` 출력에서 샘플 단위 실측 좌표를 읽어 영상 1단계 LUT를 생성합니다.

---

## 3. 사용자 정의 외부 STT 어댑터 연결 (`importers.json`)

기본 내장 파서(`DefaultTextImporter`)는 보편적인 타임스탬프 `.txt` 두 형식만 인식합니다.
- `[MM:SS] 화자: 말한 내용` (또는 `[HH:MM:SS] 화자: 말한 내용`)
- `화자 MM:SS` 다음 줄 발화 본문

Whisper·MacWhisper·기타 외부 STT 서비스의 고유 `.txt`/`.srt`/`.json` 형식을 쓰고 싶다면, **하네스 코드를 수정하지 않고 저장소 밖 로컬 설정 파일**로 자기만의 파서 스크립트를 연결할 수 있습니다.

### 3.1 설정 파일 위치 (저장소 밖 기기 로컬 전용)
탐색 우선순위는 다음과 같습니다. **저장소 내부 경로는 기기 경로·비공개 어댑터 커밋 유출을 막기 위해 읽지 않고 거부합니다.**

1. 환경 변수 `MEETING_NOTES_IMPORTERS`에 지정한 경로
2. 기본 경로 `~/.config/meeting-notes-harness/importers.json` (Windows 포함 전 OS 공통)

현재 탐색 경로와 등록 상태는 아래 명령으로 언제든 확인할 수 있습니다.

```sh
python -X utf8 .agents/skills/process-meeting/scripts/meeting.py importers
```

### 3.2 `version: 1` 스키마 예시

```json
{
  "version": 1,
  "importers": [
    {
      "id": "my-stt-parser",
      "command": "python",
      "args": ["-X", "utf8", "C:/path/to/my_stt_parser.py", "{file}"],
      "extensions": [".txt"],
      "priority": "prepend",
      "timeout_seconds": 30
    }
  ]
}
```

- **`priority`**: `prepend`(내장 파서보다 먼저 시도) 또는 `append`(내장 파서가 `None`일 때 폴백 시도).
- **허용 플레이스홀더 (`args`)**: `{file}`(입력 파일 절대 경로), `{name}`(파일명).
- **표준 출력(stdout) JSON 계약**:
  - 인식하지 못한 형식이면 `null` 또는 `{"matched": false}` 출력.
  - 대화록이면 아래 JSON 객체를 출력합니다(`reference` 요약 참고 문서는 `turns` 대신 `"kind": "reference", "body": "..."` 사용).

```json
{
  "kind": "transcript",
  "title": "주간 회의",
  "date": "2026-12-18",
  "date_from": "name",
  "duration": 185,
  "speakers": ["화자1", "화자2"],
  "turns": [
    { "seconds": 0, "speaker": "화자1", "text": "회의를 시작하겠습니다." },
    { "seconds": 12, "speaker": "화자2", "text": "네, 안건부터 공유드립니다." }
  ]
}
```

### 3.3 보안 제약과 신뢰 경계
- **하네스가 강제하는 경계**: 저장소 내부 설정 파일 경로 거부, `shell=False` 리스트 인자 실행, Windows `.bat`/`.cmd` 차단(명령 주입 방지), `timeout_seconds` 1~120초 제한, 출력 JSON 스키마 엄격 검증.
- **사용자 신뢰 경계**: 등록한 외부 파서 스크립트는 OS 샌드박스 없이 사용자 권한으로 실행됩니다. 본인이 작성했거나 직접 검증한 로컬 스크립트만 등록하세요.
