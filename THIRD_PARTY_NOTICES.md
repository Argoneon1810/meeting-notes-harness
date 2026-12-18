# Third-Party Notices & Credits (`THIRD_PARTY_NOTICES.md`)

이 저장소는 [Apache License 2.0](LICENSE)으로 배포됩니다. 아래에는 이 저장소가 **동봉·재배포하지 않으며** 사용자 기기에서 선택적으로 호출하는 외부 도구·라이브러리·런타임의 출처와 확인일(`2026-12-18`) 기준 라이선스를 정리합니다.

---

## 1. 동봉하지 않는 선택 외부 도구 (Optional External Tools)

이 저장소는 아래 외부 도구의 소스 코드·바이너리·패키지·모델 가중치를 **동봉·재배포·자동 설치하지 않습니다**. 사용자가 자기 기기에 직접 설치한 경우에만 스크립트가 서브프로세스 또는 격리 Python 가상환경(`.venv`)에서 호출합니다. 미설치 시 해당 기능만 안전하게 생략하거나 설치 안내 후 멈춥니다(상세 동작과 수동 대안: [`guides/optional-tools.md`](guides/optional-tools.md)).

| 도구 / 패키지 | 사용 범위 | 공식 출처 | 라이선스 (`2026-12-18` 확인) | 비고 |
|---|---|---|---|---|
| **FFmpeg (`ffmpeg`, `ffprobe`)** | 오디오 길이 측정, Opus 조각·mp3 변환, 다시 듣기 클립 추출, 1단계 영상 프레임 추출 및 SSIM 샘플링 | https://ffmpeg.org/ | **LGPL v2.1+** (선택 GPL 코덱·필터 포함 빌드 시 **GPL v2+**) | 사용자 기기 설치본 실행 |
| **SoundCraft (`soundcraft-cli`)** | 전처리 무음 구간 절단(`edit.clear` · `edit.space_clips`) 및 영상 1단계 오프셋 LUT용 실측 클립 좌표 추출 | https://github.com/storytold/soundcraft | **Apache License 2.0** (브랜드 자산은 별도 `LICENSE-brand.txt`) | 사전 빌드 CLI. 미설치 또는 VAD 미설치 시 절단 없이 정규화·변환만 수행 |
| **Silero VAD (`silero_vad.onnx`)** | 전처리 말소리 판별(VAD) 모델 가중치 | https://github.com/snakers4/silero-vad | **MIT License** | 사용자가 `.venv/models/silero_vad.onnx`에 직접 내려받아 배치 |
| **`webrtcvad-wheels`** | 전처리 보조 말소리 판별(WebRTC VAD) | https://github.com/daanzu/py-webrtcvad-wheels | **MIT License** | `.venv` 선택 설치 |
| **`onnxruntime`** | `silero_vad.onnx` 추론 런타임 | https://github.com/microsoft/onnxruntime | **MIT License** | `.venv` 선택 설치 |
| **`numpy`** | 오디오 프레임 레벨·영상 타일 차이 연산 | https://github.com/numpy/numpy | **BSD 3-Clause License** | `.venv` 선택 설치 |
| **`opencv-python-headless`** | 2단계 장표 전환 감지기(`video/worker.py`) | https://github.com/opencv/opencv-python | **MIT License** (래퍼) / **Apache 2.0** (OpenCV 본체 및 동봉 서드파티 별도 라이선스) | `.venv` 선택 설치 |
| **`Pillow`** | 2단계 장표 이미지 해시·다운스케일 처리 | https://github.com/python-pillow/Pillow | **HPND License** (Historical Permission Notice and Disclaimer) | `.venv` 선택 설치 |
| **`imagehash`** | 2단계 장표 중복 제거용 지각 해시(`dhash`) | https://github.com/JohannesBuchner/imagehash | **BSD 2-Clause License** | `.venv` 선택 설치 |
| **`send2trash`** | 완료(`done`) 후 사용자 허락 시 원본 미디어를 OS 휴지통으로 안전 이동(`media-purge`) | https://github.com/arsenetar/send2trash | **BSD 3-Clause License** | `.venv` 선택 설치 (영구 삭제 폴백 금지) |

---

## 2. 동봉하지 않는 런타임 환경 (Python 3 · Git)

이 저장소의 핵심 CLI 스크립트(`meeting.py` 및 표준 하위 모듈)는 외부 패키지 없이 **Python 3.11+ 표준 라이브러리**만으로 실행되며, 런타임과 Git 바이너리를 동봉하지 않습니다.

| 구성요소 | 사용 범위 | 배포 여부 | 적용 라이선스 | 참고 URL |
|---|---|---|---|---|
| **Python 3.11+ 및 표준 라이브러리** | CLI 명령, 파일/프론트매터 관리, 상태·결정 대장, 테스트 실행 | 미동봉 (사용자 기기 설치본 실행) | **PSF License Version 2** (및 배포판 내 표준 라이브러리 서드파티 라이선스) | https://docs.python.org/3/license.html |
| **Git** | `main`/`meetings` 브랜치 분리 및 `.githooks/` 유출 방지 훅 실행 | 미동봉 (사용자 기기 설치본 실행) | **GNU General Public License v2.0** (GPL-2.0) | https://git-scm.com/ |

---

## 3. 문서에서 참고·검증 출처로 언급한 외부 자산

- [`docs/portfolio-overview.md`](docs/portfolio-overview.md)에서 선행 로컬 파이프라인 조사 대상으로 언급한 공개 모델(`Nemotron`, `Qwen3-ASR`, `Qwen3-ForcedAligner`, `MOSS-Transcribe-Diarize`, `Qwen3-Omni`, `Qwen3.6-35B-A3B`)의 코드나 가중치는 이 저장소에 포함하지 않습니다.
- [`docs/video-lut-report.md`](docs/video-lut-report.md)의 구현 검증과 대조 실험에 사용한 공개 YouTube 영상은 임시 격리 환경에서만 사용하고 삭제했으며, 이 저장소에 포함하지 않습니다.
