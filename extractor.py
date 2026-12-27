from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import fitz  # PyMuPDF
from PIL import Image

from models import (
    BasicInfo,
    ExtractedReport,
    PageClassification,
    SummaryTotals,
)

EXTRACTION_SYSTEM_PROMPT = """당신은 한국 기업(특히 (주)우방 출장복명서 양식)의 재무·경영지원 부서에서 사용하는 '출장복명서 및 증빙자료 정밀 데이터 추출 AI'입니다.
첨부된 출장복명서 PDF의 모든 페이지 이미지(200 DPI)를 꼼꼼히 판독하여, 지정된 JSON 스키마에 맞춰 데이터를 **원본 그대로 정확하게** 추출하세요.

⚠️ 핵심 원칙 (절대 준수):
1. **계산·합산·판정 금지**: 당신은 오직 데이터 추출과 분류만 수행합니다. 영수증 금액을 임의로 합산하거나 규정 위반 여부를 판정하지 마세요. 모든 계산과 검증은 뒤쪽 Python 엔진이 수행합니다.
2. **숫자·문자 무수정 원칙**: 본문에 오기입(예: 본문 거리 `204`)이 있더라도 별첨 표나 지도의 숫자(예: 편도 `104`, 왕복 `208`)와 섞지 말고 각 위치에 적힌 **그대로의 숫자**를 추출하세요.
3. **미기재 항목 추측 금지**: 출장일시에 출발/도착 **시각(HH:MM)**이 명시되어 있지 않으면 `trip_start_time`, `trip_end_time`을 반드시 `null`로 두세요. (예: `12월 4일 (1일)`처럼 날짜만 있으면 시각은 반드시 `null`!)
4. **연도 보완 및 기본정보 매핑**:
   - `소속팀` 칸이 비어 있더라도 상단의 `기안부서`(예: `안전보건팀`)를 `department`로 추출하세요.
   - `출장일시`에 연도가 생략되어 있으면(예: `12월 4일 (1일)`), 상단 `제목`이나 `기안일`의 연도를 참고해 `YYYY-MM-DD`로 정규화하세요.
   - `companions_raw`에는 직급을 포함한 원문을 그대로(예: `"팀장 배정원, 과장 도현록"`) 넣고, `companion_names`에는 각 이름 문자열을 그대로 리스트로 넣으세요.
5. **한 칸에 여러 교통비가 줄바꿈 기재된 경우 분리 추출 (매우 중요!)**:
   - 사내 양식의 `교통비 (유류비 190원/km)` 한 칸에 KTX 금액과 유류비가 줄바꿈으로 함께 적혀 있는 경우가 흔합니다.
     예: `16,700` / `16,700` / `39,520` (하단 합계 `72,920`)
   - 이때 첨부 증빙(KTX 영수증, 지도 캡처·별첨 여비내역 표)과 대조해 **개별 항목으로 분리**하여 `expense_items`에 기록하세요.
     예: `ktx_rail` 16,700원(1건), `ktx_rail` 16,700원(1건), `fuel` 39,520원(1건, `distance_km: 204`, `distance_type: "round_trip"`).
   - 만약 어떤 금액이 KTX인지 유류비인지 확실하지 않으면 `fuel` 1건으로만 합치지 말고 `description`에 원문 숫자를 그대로 적으세요.
6. **네이버 지도 캡처 판독 (오탐 방지 필수!)**:
   - `evidence_type`을 `"naver_map"`으로 분류하세요.
   - 지도에 표시된 `실시간 추천` / `추천거리` 여부를 `is_recommended_route`에 표시하세요.
   - 경로가 편도인지 왕복인지(`trip_type`: `"one_way"` / `"round_trip"` / `"unknown"`) 출발→도착 단일 경로 여부를 보고 분류하세요.
   - `distance_km`에 적힌 정확한 소수/정수 km를 그대로 기록하세요. (절대 임의로 ×2 하지 마세요!)
   - **🚨 절대 주의**: 네이버 지도 화면에 참고 정보로 표시되는 **`택시비 108,970원`**, **`통행료 6,000원`**, **`연료비 14,157원`** 등은 실제 결제 영수증이 아닙니다! 절대로 `taxi`, `hipass_toll`, `fuel` 증빙 항목으로 추출하지 마세요!
7. **별첨 여비내역 표**:
   - 2페이지 등에 `과장 도현록 | 12/04 | 대구 본사~울산현장 | 편도 104 | 왕복 208 | 190원/km | 39,520원` 같은 보조 정산표가 있으면 `notes`에 `"별첨 표 편도 104km, 왕복 208km, 청구 39,520원"` 등을 함께 기록하고, 본문 `expense_items`와 중복 합산하지 않도록 `extraction_notes`에도 구분해 적으세요.
8. **개별 영수증 분리 추출**:
   - 한 페이지에 하이패스/통행료/식비/주차/KTX 영수증이 여러 장 붙어 있으면 **절대 묶어서 합산하지 말고, 영수증 1장마다 별도의 `evidence_items` 객체**로 분리하세요.
   - 영수증 페이지 하단에 `총 4건 / 13900원` 같은 수기·메모 합계가 적혀 있으면 **5번째 영수증으로 중복 추출하지 마세요!**
   - KORAIL/KTX 영수증의 `usage_date`는 승인일시(`20261203`)나 발행일시(`2026-12-07`)가 아니라 **실제 탑승일**(`2026-12-04`)을 추출하세요!
   - KORAIL/KTX 영수증은 `seat_class`("일반실"/"특실"), `origin`(출발역, 예: `김천구미`), `destination`(도착역, 예: `울산`), `ticket_count`(어른 N매 → N)를 반드시 추출하세요.
   - 숙박 영수증은 `room_count`(객실 수), `night_count`(숙박 박수)를 추출하세요.
9. **교통수단 세부 분류**:
   - `fuel`, `hipass_toll`, `parking`, `ktx_rail`, `flight`, `bus_subway`, `taxi`(실제 택시 청구/영수증만!), `meal`, `lodging`, `other`.
10. **흐림·판독불가 표시**:
   - 영수증 인쇄가 흐리거나 접힘·잘림·저화질로 일자/금액을 확신하기 어려우면 `is_blurry_or_unreadable: true` 및 `blurry_reason`을 기록하세요. (정상 판독 가능한 스캔 영수증은 `false`)
11. **정규화 바운딩박스(bbox)**:
   - 모든 `bbox`는 **여백(흰 영역)을 포함한 페이지 전체 이미지 기준** `[0, 1000]` 정규화 스케일입니다 (`ymin`, `xmin`, `ymax`, `xmax`). 표 영역만 따로 잘라 기준 잡지 마세요!
   - `basic_info.field_boxes`에는 최소한 아래 `field_name`들의 위치를 가능한 한 포함하세요:
     - `doc_no`, `applicant_name`, `companions`, `trip_datetime`, `transport_modes`, `trip_purpose`, `trip_result`, `basic_info_block`
   - 본문 표에서는 `거리` 숫자 칸(`204`)을 `fuel` 항목의 **`distance_bbox`**에, `교통비` 금액 칸(`16,700`/`39,520`)을 각 항목의 **`bbox`**에, `통행료` 칸(`13,900`)과 `총합계` 칸(`86,820`)을 각각 서로 다른 `bbox`로 분리해 기록하세요. (절대 `fuel`의 `distance_bbox`에 `교통비` 금액 칸 좌표를 넣지 마세요!) 증빙 페이지의 지도 캡처·하이패스·KTX 영수증 `bbox`는 각 카드의 외곽 테두리에 정확히 맞추세요.
   - 본문 하단의 고정 안내 문구(`■ 거 리 : ...`, `■ 유류대 단가변경은 ...`)는 비용 행이 아니므로 추출하지 마세요.
12. **본문 `여비내역` 열 소계**:
   - `합계` 행에 적힌 열별 합계(예: `교통비 계 72,920`, `통행료 계 13,900`, `총합계 86,820`)를 `summary_totals`에 그대로 기록하세요.
   - 각 페이지 번호(`page`)는 **1부터 시작**합니다.
"""


@dataclass
class TextWord:
    text: str
    rect: Tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF points


@dataclass
class RenderedPage:
    page_number: int  # 1-based
    width_pt: float
    height_pt: float
    image_bytes: bytes
    pil_image: Image.Image
    native_text: str = ""
    words: List[TextWord] = field(default_factory=list)


def render_pdf_pages(pdf_bytes: bytes, dpi: int = 200) -> List[RenderedPage]:
    """PDF 각 페이지를 고해상도 이미지(기본 200 DPI)로 렌더링하고 네이티브 텍스트 좌표를 함께 추출."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    pages: List[RenderedPage] = []

    try:
        for idx, page in enumerate(doc):
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            img_bytes = pix.tobytes("png")
            pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")

            native_text = page.get_text("text") or ""
            raw_words = page.get_text("words") or []
            words = [
                TextWord(text=w[4], rect=(float(w[0]), float(w[1]), float(w[2]), float(w[3])))
                for w in raw_words
                if len(w) >= 5 and w[4].strip()
            ]

            rect = page.rect
            pages.append(
                RenderedPage(
                    page_number=idx + 1,
                    width_pt=float(rect.width),
                    height_pt=float(rect.height),
                    image_bytes=img_bytes,
                    pil_image=pil_img,
                    native_text=native_text,
                    words=words,
                )
            )
    finally:
        doc.close()

    return pages


def _strip_json_fences(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _parse_extracted_json(raw_text: str, page_count: int) -> ExtractedReport:
    cleaned = _strip_json_fences(raw_text)
    data = json.loads(cleaned)
    if isinstance(data, dict):
        data.setdefault("page_count", page_count)
    return ExtractedReport.model_validate(data)


def _merge_reports(reports: List[ExtractedReport], total_pages: int) -> ExtractedReport:
    """대용량 PDF 배치 추출 시 결과를 단일 ExtractedReport로 병합."""
    if len(reports) == 1:
        r = reports[0]
        r.page_count = total_pages
        return r

    merged_pages: List[PageClassification] = []
    merged_basic = BasicInfo()
    merged_expenses = []
    merged_meals = []
    merged_totals = SummaryTotals()
    merged_evidence = []
    merged_notes: List[str] = []

    for r in reports:
        merged_pages.extend(r.pages)
        merged_expenses.extend(r.expense_items)
        merged_meals.extend(r.meal_detail_entries)
        merged_evidence.extend(r.evidence_items)
        merged_notes.extend(r.extraction_notes)

        # 기본정보는 앞쪽(값이 채워진) 페이지 우선 유지
        bi = r.basic_info
        for field_name in (
            "doc_no",
            "department",
            "position",
            "applicant_name",
            "companions_raw",
            "trip_start_date",
            "trip_end_date",
            "trip_start_time",
            "trip_end_time",
            "trip_datetime_raw",
            "trip_days_stated",
            "nights_stated",
            "origin",
            "destination",
            "transport_modes_raw",
            "trip_purpose",
            "trip_result",
        ):
            if getattr(merged_basic, field_name) is None and getattr(bi, field_name) is not None:
                setattr(merged_basic, field_name, getattr(bi, field_name))
        if not merged_basic.companion_names and bi.companion_names:
            merged_basic.companion_names = list(bi.companion_names)
        merged_basic.field_boxes.extend(bi.field_boxes)

        if merged_totals.grand_total_stated is None and r.summary_totals.grand_total_stated is not None:
            merged_totals.grand_total_stated = r.summary_totals.grand_total_stated
            merged_totals.page = r.summary_totals.page
            merged_totals.bbox = r.summary_totals.bbox
        merged_totals.subtotals.extend(r.summary_totals.subtotals)

    return ExtractedReport(
        page_count=total_pages,
        pages=merged_pages,
        basic_info=merged_basic,
        expense_items=merged_expenses,
        meal_detail_entries=merged_meals,
        summary_totals=merged_totals,
        evidence_items=merged_evidence,
        extraction_notes=merged_notes,
    )


def _encode_page_for_gemini(
    pil_image: Image.Image,
    max_dim: int = 1600,
    quality: int = 82,
) -> bytes:
    """
    Gemini Vision 전송 최적화: 긴 변을 max_dim(1600px)으로 제한하고
    고화질 JPEG(q=82)로 압축해 업로드/추론 시간을 대폭 단축한다.
    (영수증·지도 가독성은 유지하면서 PNG 대비 약 8~12배 경량화)
    """
    img = pil_image.convert("RGB")
    w, h = img.size
    longest = max(w, h)
    if longest > max_dim:
        scale = max_dim / float(longest)
        img = img.resize(
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            Image.Resampling.LANCZOS,
        )
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _is_schema_or_parse_error(exc: Exception) -> bool:
    """재시도(JSON 폴백)가 의미 있는 스키마/파싱 오류인지 판별 (타임아웃·할당량·인증 오류는 즉시 실패)."""
    msg = str(exc).lower()
    fast_fail_keywords = (
        "timeout",
        "timed out",
        "deadline",
        "quota",
        "rate limit",
        "429",
        "401",
        "403",
        "api key",
        "permission",
        "unauthenticated",
        "unavailable",
        "503",
    )
    if any(k in msg for k in fast_fail_keywords):
        return False
    return True


def _build_thinking_config(types_module, model_name: str):
    """
    단순 추출·분류 작업이므로 불필요한 장문 추론(thinking) 시간을 줄이기 위해
    flash/lite 계열에서 thinking_budget=0을 시도한다.
    (SDK나 모델이 미지원 시 None 반환)
    """
    m = (model_name or "").lower()
    if not any(k in m for k in ("flash", "lite")):
        return None
    if hasattr(types_module, "ThinkingConfig"):
        try:
            return types_module.ThinkingConfig(thinking_budget=0)
        except Exception:
            return None
    return None


def _extract_batch_with_gemini(
    client,
    batch_pages: List[RenderedPage],
    total_pages: int,
    model_name: str,
) -> ExtractedReport:
    from google.genai import types

    page_nums = [p.page_number for p in batch_pages]
    contents: List[object] = [
        (
            f"전체 PDF는 총 {total_pages}페이지입니다. "
            f"이번에 전달하는 이미지는 페이지 {page_nums} (1-based) 입니다.\n"
            "각 이미지 직전에 표시된 페이지 번호를 정확히 매핑해 JSON으로 추출하세요.\n"
            "본문 표·지도 캡처·개별 영수증의 모든 금액/거리/일자/구간과 정규화 bbox(0~1000)를 빠짐없이 기록하세요."
        )
    ]

    for p in batch_pages:
        contents.append(f"\n--- [페이지 {p.page_number} / 전체 {total_pages}] ---")
        jpeg_bytes = _encode_page_for_gemini(p.pil_image)
        contents.append(
            types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg")
        )
        # 네이티브 텍스트가 존재하면 보조 힌트로 제공 (단, 좌표와 시각 판독은 이미지 우선)
        if p.native_text and len(p.native_text.strip()) > 10:
            snippet = p.native_text.strip()[:3000]
            contents.append(f"[참고용 페이지 {p.page_number} 텍스트 레이어]\n{snippet}")

    thinking_cfg = _build_thinking_config(types, model_name)

    def _call_structured(use_thinking_cfg: bool):
        kwargs = dict(
            system_instruction=EXTRACTION_SYSTEM_PROMPT,
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=ExtractedReport,
        )
        if use_thinking_cfg and thinking_cfg is not None:
            kwargs["thinking_config"] = thinking_cfg
        return client.models.generate_content(
            model=model_name,
            contents=contents,
            config=types.GenerateContentConfig(**kwargs),
        )

    # 1차 시도: Pydantic Structured Output (response_schema)
    try:
        try:
            response = _call_structured(use_thinking_cfg=True)
        except Exception as tc_err:
            # thinking_config 미지원 모델이면 곧바로 thinking_config 없이 1회 실행
            if thinking_cfg is not None and "thinking" in str(tc_err).lower():
                response = _call_structured(use_thinking_cfg=False)
            else:
                raise
        if response.parsed is not None and isinstance(response.parsed, ExtractedReport):
            report = response.parsed
            report.page_count = total_pages
            return report
        return _parse_extracted_json(response.text, total_pages)
    except Exception as schema_err:
        if not _is_schema_or_parse_error(schema_err):
            raise RuntimeError(
                f"Gemini API 추출 실패 (모델: {model_name}): {schema_err}"
            ) from schema_err

        # 2차 폴백: 스키마/파싱 오류일 때만 JSON 모드로 1회 재시도
        schema_json = json.dumps(ExtractedReport.model_json_schema(), ensure_ascii=False)
        fallback_contents = contents + [
            "\n반드시 아래 JSON Schema에 정확히 부합하는 순수 JSON 객체만 출력하세요:\n"
            + schema_json
        ]
        try:
            fallback_config = types.GenerateContentConfig(
                system_instruction=EXTRACTION_SYSTEM_PROMPT,
                temperature=0.0,
                response_mime_type="application/json",
            )
            response = client.models.generate_content(
                model=model_name,
                contents=fallback_contents,
                config=fallback_config,
            )
            return _parse_extracted_json(response.text, total_pages)
        except Exception as fallback_err:
            raise RuntimeError(
                f"Gemini API 추출 실패 (모델: {model_name})\n"
                f"- 1차(response_schema) 오류: {schema_err}\n"
                f"- 2차(JSON fallback) 오류: {fallback_err}"
            ) from fallback_err


def _is_transient_overload_error(exc: Exception) -> bool:
    """503 UNAVAILABLE / 429 과부하 등 다른 모델로 자동 전환하면 해결되는 일시 오류인지 판별."""
    msg = str(exc).lower()
    keywords = (
        "503",
        "unavailable",
        "high demand",
        "overloaded",
        "resource_exhausted",
        "429",
        "rate limit",
        "temporarily",
    )
    return any(k in msg for k in keywords)


def _build_fallback_chain(primary_model: str) -> List[str]:
    """선택 모델이 503 과부하일 때 자동으로 시도할 빠른 대체 모델 체인."""
    candidates = [
        primary_model,
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
        "gemini-4-neon",
        "gemini-4-hydrogen",
    ]
    seen = set()
    chain: List[str] = []
    for m in candidates:
        nm = (m or "").strip()
        if nm and nm not in seen:
            seen.add(nm)
            chain.append(nm)
    return chain


def extract_with_gemini(
    rendered_pages: List[RenderedPage],
    api_key: str,
    model_name: str = "gemini-3.8-flash",
    batch_size: int = 10,
) -> ExtractedReport:
    """
    Gemini Vision API로 렌더링된 PDF 페이지 전체에서 구조화된 데이터 + 좌표 추출.
    503 UNAVAILABLE / 429 혼잡 오류 발생 시 1회 짧은 재시도 후 자동으로 대체 모델로 전환한다.
    """
    import time

    if not api_key or not api_key.strip():
        raise ValueError("Gemini API Key가 입력되지 않았습니다. 좌측 사이드바 또는 .env 파일에 설정해 주세요.")
    if not rendered_pages:
        raise ValueError("추출할 PDF 페이지가 없습니다.")

    try:
        from google import genai
    except ImportError as exc:
        raise ImportError(
            "google-genai 패키지가 설치되어 있지 않습니다. `pip install -r requirements.txt`를 실행해 주세요."
        ) from exc

    client = genai.Client(api_key=api_key.strip())
    total_pages = len(rendered_pages)
    model_chain = _build_fallback_chain(model_name)
    last_err: Optional[Exception] = None

    for idx_m, candidate_model in enumerate(model_chain):
        attempts = 2 if idx_m == 0 else 1
        for attempt in range(attempts):
            try:
                if total_pages <= batch_size:
                    report = _extract_batch_with_gemini(client, rendered_pages, total_pages, candidate_model)
                else:
                    reports: List[ExtractedReport] = []
                    for start in range(0, total_pages, batch_size):
                        batch = rendered_pages[start : start + batch_size]
                        reports.append(_extract_batch_with_gemini(client, batch, total_pages, candidate_model))
                    report = _merge_reports(reports, total_pages)

                if candidate_model != model_name:
                    report.extraction_notes.append(
                        f"선택 모델({model_name}) 일시 혼잡으로 {candidate_model} 자동 전환 추출"
                    )
                return report
            except Exception as exc:
                last_err = exc
                if not _is_transient_overload_error(exc):
                    raise
                if attempt + 1 < attempts:
                    time.sleep(1.5)
                    continue
                # 다음 대체 모델로 자동 전환
                break

    raise RuntimeError(
        f"모든 Gemini 모델이 현재 혼잡(503/429) 상태입니다. 잠시 후 다시 시도해 주세요.\n"
        f"- 시도 모델: {', '.join(model_chain)}\n"
        f"- 마지막 오류: {last_err}"
    ) from last_err
