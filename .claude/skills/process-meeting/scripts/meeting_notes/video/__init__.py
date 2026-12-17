"""비디오→음성인식 2단계 룩업테이블(LUT) 서브패키지.

역할 경계:
- `lut1`: 1단계 오프셋 LUT 순수 도메인(표준 라이브러리 전용)
- `contract`: 2단계 DTO·프로토콜(`SlideDetector`, `FrameExtractor`)·예외
- `probe`: `ffmpeg`/`ffprobe` 외부 바이너리 어댑터
- `scanner`/`worker`: 2단계 기계식 변화율 스캐너(`.venv` 격리)
- `index_store`: 인덱스 저장·통합 뷰·조회 리졸버
"""
