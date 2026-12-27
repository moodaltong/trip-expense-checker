# 출장복명서 자동 점검 및 크로스체크용 마킹 PDF 생성기

회사 재무/경영지원 담당자가 출장복명서(백데이터 포함 통합 PDF)를 업로드하면, 사내 출장비 지급기준에 따라 작성 적정성과 증빙 일치 여부를 자동 검증하고, **원본 PDF 위에 색깔 박스·번호 배지·한글 라벨을 직접 마킹한 뒤 마지막 장에 요약 리포트 페이지를 병합한 PDF**를 출력하는 Streamlit 웹 앱입니다.

## 폴더 구조

```text
trip_expense_checker/
├── app.py                        # Streamlit 웹 UI (비밀번호 게이트·기준 저장/공유 포함)
├── config.py                     # 사내 기준 단가/저장(JSON), 모델 목록, 한글 폰트 자동 탐색
├── models.py                     # Pydantic v2 입출력/검증 데이터 스키마
├── extractor.py                  # PyMuPDF 200 DPI 렌더링 + Gemini Vision Structured JSON 추출
├── validator.py                  # Python 결정론적 규칙 검증 엔진 (LLM 암산 배제)
├── pdf_annotator.py              # PyMuPDF 원본 보존 벡터 박스 + 충돌 회피 한글 배지 마킹
├── report_generator.py           # ReportLab A4 요약 리포트 생성 및 병합
├── sample_generator.py           # 데모용 샘플 출장복명서 PDF 생성기
├── requirements.txt              # Python 의존성
├── packages.txt                  # Linux 클라우드 한글 폰트(fonts-nanum, fonts-noto-cjk)
├── Dockerfile                    # Docker / Cloud Run 배포용
├── .streamlit/
│   ├── config.toml               # Streamlit 테마·업로드 한도(50MB) 설정
│   └── secrets.toml.example      # Streamlit Cloud Secrets 예시
└── .env.example                  # 로컬 환경변수 예시
```

## 지원 Gemini 모델

기본 권장: **`gemini-3.8-flash`** (빠르고 정확한 멀티모달 영수증/지도 추출)
- `gemini-3.8-flash`
- `gemini-3.5-flash-lite` (초경량·저비용)
- `gemini-4-hydrogen` / `gemini-4-neon` / `gemini-4-carbon`
- 사이드바에서 **`직접 입력`**으로 최신 모델 ID를 자유롭게 지정 가능

## 1) 내 PC에서 로컬 실행

```bash
cd trip_expense_checker
source .venv/bin/activate
streamlit run app.py
```

## 2) 다른 사람들과 웹으로 공유하는 방법

### 방법 A. Streamlit Community Cloud 무료 배포 (추천 — URL 공유)
1. `trip_expense_checker` 폴더를 **GitHub 저장소**에 업로드 (`.env`, `.venv/`, `policy_settings.json`은 제외)
2. [share.streamlit.io](https://share.streamlit.io) 접속 → GitHub 로그인 → **Create app**
3. 저장소 / 브랜치 / Main file path(`app.py` 또는 `trip_expense_checker/app.py`) 선택
4. **Advanced settings → Secrets**에 아래 내용 입력 (참고: `.streamlit/secrets.toml.example`):
   ```toml
   GEMINI_API_KEY = "발급받은_API_키"
   GEMINI_MODEL = "gemini-3.8-flash"
   APP_PASSWORD = "사내_공용_비밀번호"
   ```
5. **Deploy** 클릭 → 생성된 `https://xxx.streamlit.app` 주소를 동료에게 공유!
   - `packages.txt`가 리눅스 한글 폰트(`fonts-nanum`, `fonts-noto-cjk`)를 자동 설치합니다.
   - `APP_PASSWORD`를 설정하면 비밀번호를 아는 사람만 접속할 수 있습니다.
   - 클라우드 서버는 재시작 시 로컬 파일이 초기화될 수 있으므로, 변경한 기준 단가는 사이드바 **`기준 JSON 다운로드`**로 백업해 두세요.

### 방법 B. 같은 사무실(사내 Wi-Fi/LAN)에서 즉시 공유
```bash
cd trip_expense_checker
source .venv/bin/activate
streamlit run app.py --server.address 0.0.0.0 --server.port 8501
```
터미널에 표시되는 `Network URL` (예: `http://192.168.0.x:8501`)을 같은 네트워크의 동료 브라우저에 공유하면 됩니다.

### 방법 C. Docker / Cloud Run / 사내 서버 배포
```bash
docker build -t trip-expense-checker ./trip_expense_checker
docker run -p 8501:8501 -e GEMINI_API_KEY="키" -e APP_PASSWORD="비번" trip-expense-checker
```
