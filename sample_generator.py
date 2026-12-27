from __future__ import annotations

import io
from typing import Tuple

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from models import (
    BasicInfo,
    BoundingBox,
    EvidenceItem,
    ExpenseLineItem,
    ExtractedReport,
    FieldBox,
    PageClassification,
    SummarySubtotal,
    SummaryTotals,
)
from report_generator import _ensure_korean_fonts


def create_sample_trip_report() -> Tuple[bytes, ExtractedReport]:
    """
    실제 사내 양식((주)우방 안전보건팀-2026-211 예시 구조)을 재현한
    데모·테스트용 출장복명서(4페이지) PDF와 추출 데이터를 생성.

    포함된 실전 검증 포인트:
    - 본인 중복 제거: 성명 '도현록', 동행자 '팀장 배정원, 과장 도현록' -> N=2명
    - 출발/도착 시각 미기재: '12월 4일 (1일)' -> WARN
    - KTX + 자차 혼합 이동 (2명)
    - 단일 '교통비(유류비)' 칸에 16,700 / 16,700 / 39,520원(합계 72,920원) 병합 기재
    - 거리 오기입: 본문 204km vs 별첨 표/네이버 지도 왕복 208km (편도 104km×2) -> FAIL
    - 유류비 계산: 지도 왕복 208km × 190원 = 39,520원 일치 -> PASS
    - 하이패스 영수증 4건 합산: 6,800 + 2,500 + 2,900 + 1,700 = 13,900원 일치 -> PASS
    - KTX 영수증 2건: 김천구미↔울산 일반실 16,700원 × 2 = 33,400원 (본문 '대구' vs '김천구미' WARN)
    - 총합계: 72,920 + 13,900 = 86,820원 일치 -> PASS
    """
    font_reg, font_bold = _ensure_korean_fonts()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4

    def _to_bbox(x0: float, y_top: float, x1: float, y_bot: float) -> BoundingBox:
        return BoundingBox(
            ymin=round((y_top / h) * 1000, 1),
            xmin=round((x0 / w) * 1000, 1),
            ymax=round((y_bot / h) * 1000, 1),
            xmax=round((x1 / w) * 1000, 1),
        )

    def _draw_top_rect(x0: float, y_top: float, x1: float, y_bot: float, stroke="#334155", fill=None, lw=0.7):
        c.setStrokeColor(colors.HexColor(stroke))
        c.setLineWidth(lw)
        if fill:
            c.setFillColor(colors.HexColor(fill))
            c.rect(x0, h - y_bot, x1 - x0, y_bot - y_top, stroke=1, fill=1)
        else:
            c.rect(x0, h - y_bot, x1 - x0, y_bot - y_top, stroke=1, fill=0)

    def _text_top(x: float, y_top: float, txt: str, size: float = 9.0, bold: bool = False, color="#0F172A"):
        c.setFillColor(colors.HexColor(color))
        c.setFont(font_bold if bold else font_reg, size)
        c.drawString(x, h - y_top - size, txt)

    # ---------- Page 1: 출장복명서 본문 ----------
    _text_top(235, 32, "출 장 복 명 서", 18, bold=True)
    _text_top(45, 72, "문서번호   안전보건팀-2026-211", 8.8)
    _text_top(45, 92, "기 안 자   도현록", 8.8)
    _text_top(45, 112, "기안부서   안전보건팀", 8.8)
    _text_top(45, 132, "기 안 일   2026/12/07", 8.8)
    _text_top(45, 152, "제    목   [정기안전점검] 출장복명서(26.12.04.)  (샘플 데모)", 8.8)

    # 결재란(우상단)
    _draw_top_rect(350, 72, 550, 132, stroke="#334155", fill="#FFFFFF")
    c.line(395, h - 132, 395, h - 72)
    c.line(472, h - 132, 472, h - 72)
    c.line(350, h - 90, 550, h - 90)
    _text_top(363, 76, "결재", 8, bold=True)
    _text_top(420, 76, "과장", 8, bold=True)
    _text_top(498, 76, "팀장", 8, bold=True)
    _text_top(414, 98, "도현록 / 상신", 7.3)
    _text_top(490, 98, "배정원 / 승인", 7.3)

    # 기본정보 표
    _draw_top_rect(45, 185, 550, 355, fill="#FFFFFF")
    for yy in (212, 239, 266, 293, 320):
        c.line(45, h - yy, 550, h - yy)
    c.line(130, h - 355, 130, h - 185)
    c.line(220, h - 212, 220, h - 185)
    c.line(310, h - 212, 310, h - 185)
    c.line(420, h - 212, 420, h - 185)

    _text_top(68, 194, "소속팀", 8.8, bold=True)
    _text_top(158, 194, "직 급", 8.8, bold=True)
    _text_top(252, 194, "과장", 8.8)
    _text_top(348, 194, "성 명", 8.8, bold=True)
    _text_top(470, 194, "도현록", 8.8)

    _text_top(63, 221, "출장일시", 8.8, bold=True)
    _text_top(310, 221, "12월 4일 (1일)", 8.8)
    _text_top(63, 248, "교통수단", 8.8, bold=True)
    _text_top(316, 248, "KTX,자차", 8.8)
    _text_top(63, 275, "동 행 자", 8.8, bold=True)
    _text_top(292, 275, "팀장 배정원, 과장 도현록", 8.8)
    _text_top(63, 302, "출장목적", 8.8, bold=True)
    _text_top(276, 302, "건설안전협의회 참석(CSMA)", 8.8)
    _text_top(63, 333, "출장결과", 8.8, bold=True)
    _text_top(268, 333, "출장결과보고서 및 별도 결과보고", 8.8)

    # 여비내역 표
    _text_top(45, 378, "▶ 여비내역", 9.5, bold=True)
    cols_x = [45, 102, 152, 204, 242, 314, 366, 412, 458, 502, 550]
    _draw_top_rect(45, 398, 550, 442, fill="#F8FAFC")
    hdrs = ["일자", "출발지", "도착지", "거리", "교통비\n(190원)", "통행료", "주차료", "숙박비", "식대", "합계"]
    for i, lbl in enumerate(hdrs):
        _text_top(cols_x[i] + 6, 412, lbl.replace("\n", " "), 7.4, bold=True)

    _draw_top_rect(45, 442, 550, 500, fill="#FFFFFF")
    for x in cols_x[1:-1]:
        c.line(x, h - 500, x, h - 398)

    _text_top(53, 466, "12월 4일", 8)
    _text_top(115, 466, "대구", 8)
    _text_top(162, 466, "울산역", 8)
    _text_top(212, 466, "204", 8.5, bold=True)
    _text_top(260, 450, "16,700", 8)
    _text_top(260, 465, "16,700", 8)
    _text_top(260, 480, "39,520", 8)
    _text_top(323, 466, "13,900", 8)
    _text_top(385, 466, "-", 8)
    _text_top(432, 466, "-", 8)
    _text_top(478, 466, "-", 8)
    _text_top(511, 466, "86,820", 8.2, bold=True)

    _draw_top_rect(45, 500, 550, 524, fill="#F1F5F9")
    for x in cols_x[3:-1]:
        c.line(x, h - 524, x, h - 500)
    _text_top(105, 508, "합  계", 8.5, bold=True)
    _text_top(212, 508, "204", 8.2, bold=True)
    _text_top(260, 508, "72,920", 8.2, bold=True)
    _text_top(323, 508, "13,900", 8.2, bold=True)
    _text_top(511, 508, "86,820", 8.4, bold=True)

    # 하단 식대발생 상세내역 (공란)
    _text_top(45, 556, "▶ 식대발생 상세내역", 9.5, bold=True)
    _draw_top_rect(45, 574, 550, 625, fill="#FFFFFF")
    c.line(45, h - 596, 550, h - 596)
    _text_top(75, 581, "구분", 8, bold=True)
    _text_top(165, 581, "일자", 8, bold=True)
    _text_top(245, 581, "인원", 8, bold=True)
    _text_top(340, 581, "사용자", 8, bold=True)
    _text_top(440, 581, "금액", 8, bold=True)
    _text_top(510, 581, "비고", 8, bold=True)
    _text_top(295, 606, "- (식대 청구 없음)", 8, color="#64748B")

    _text_top(45, 648, "■ 출장일시 : 출발/도착시각 정확히 기재요망", 8, color="#334155")
    _text_top(45, 666, "■ 거 리 : 왕복거리 (대구 ↔ 출장지) 네이버 지도 '추천거리기준' 첨부", 8, color="#334155")

    c.showPage()

    # ---------- Page 2: 별첨 여비내역 표 + 네이버 지도 캡처 ----------
    _text_top(45, 38, "■ 출장복명서 여비내역", 12, bold=True)
    _text_top(55, 66, "■ 과장 도현록", 9.5, bold=True)
    _draw_top_rect(45, 86, 550, 146, fill="#F8FAFC")
    c.line(45, h - 114, 550, h - 114)
    _text_top(58, 96, "일자", 8, bold=True)
    _text_top(108, 96, "출장지", 8, bold=True)
    _text_top(190, 96, "편도거리(km)", 8, bold=True)
    _text_top(268, 96, "왕복거리(km)", 8, bold=True)
    _text_top(348, 96, "적용 단가", 8, bold=True)
    _text_top(420, 96, "교통비 금액", 8, bold=True)
    _text_top(495, 96, "청구 금액", 8, bold=True)

    _text_top(56, 125, "12/04", 8.5)
    _text_top(94, 125, "대구 본사~울산현장", 8)
    _text_top(208, 125, "104", 9, bold=True)
    _text_top(286, 125, "208", 9, bold=True)
    _text_top(348, 125, "190원/km", 8.5)
    _text_top(422, 125, "39,520원", 8.5)
    _text_top(496, 125, "39,520원", 8.5, bold=True)

    _draw_top_rect(45, 165, 550, 420, stroke="#16A34A", fill="#F0FDF4")
    _text_top(60, 182, "[네이버 지도 자동차 길찾기 캡처]", 11, bold=True, color="#15803D")
    _text_top(60, 214, "출발: 우방  →  도착: 울산KTX우방아이유쉘퍼스트아파트", 9.5)
    _text_top(60, 248, "① 실시간 추천   1시간 16분   104km (편도)", 13, bold=True, color="#166534")
    _text_top(60, 286, "※ 화면 참고치: 택시비 108,970원 · 통행료 6,000원 · 연료비 14,157원 (청구 아님)", 8.5, color="#475569")
    map_bbox = _to_bbox(45, 165, 550, 420)

    c.showPage()

    # ---------- Page 3: 하이패스 영수증 4건 ----------
    _text_top(45, 38, "첨부 증빙 — 하이패스 통행료 영수증 (4건)", 12, bold=True)
    hipass_specs = [
        (45, 78, 210, 255, "한국도로공사 유천영업소", "2026년 12월 04일 17시11분", "서울산", 6800),
        (215, 78, 380, 255, "한국도로공사 서울산영업소", "2026년 12월 04일 08시24분", "밀양입구JC", 2500),
        (385, 78, 550, 255, "한국도로공사 밀양입구JC영업소", "2026년 12월 04일 07시50분", "수성", 2900),
        (45, 270, 210, 445, "대구남부순환도로 앞산영업소", "2026년 12월 04일 07시25분", "-", 1700),
    ]
    hipass_bboxes = []
    for x0, yt, x1, yb, office, dt, entry, amt in hipass_specs:
        _draw_top_rect(x0, yt, x1, yb, stroke="#475569", fill="#F8FAFC")
        _text_top(x0 + 10, yt + 16, "하이패스 영수증", 9.0, bold=True)
        _text_top(x0 + 10, yt + 42, office, 7.6)
        _text_top(x0 + 10, yt + 64, dt, 7.2)
        _text_top(x0 + 10, yt + 86, f"입구영업소: {entry}", 7.6)
        _text_top(x0 + 10, yt + 118, f"결제: {amt:,}원(카드)", 9.2, bold=True)
        hipass_bboxes.append(_to_bbox(x0, yt, x1, yb))
    _text_top(230, 560, "총 4건 / 13900원", 10, bold=True, color="#334155")

    c.showPage()

    # ---------- Page 4: KORAIL KTX 영수증 2건 ----------
    _text_top(45, 38, "첨부 증빙 — KORAIL KTX 영수증 (2건)", 12, bold=True)
    ktx_specs = [
        (45, 78, 285, 325, "82233-1203-12692-40", "2026년 12월 04일(금) KTX-산천 141", "김천구미 07:39 → 울산 08:27", 16700),
        (310, 78, 550, 325, "82266-1203-11093-42", "2026년 12월 04일(금) KTX-산천 048", "울산 16:32 → 김천구미 17:23", 16700),
    ]
    ktx_bboxes = []
    for x0, yt, x1, yb, no, train, route, amt in ktx_specs:
        _draw_top_rect(x0, yt, x1, yb, stroke="#2563EB", fill="#EFF6FF")
        _text_top(x0 + 12, yt + 16, "영수증(고객용)   KORAIL", 9.8, bold=True, color="#1D4ED8")
        _text_top(x0 + 12, yt + 42, f"NO {no}", 7.8)
        _text_top(x0 + 12, yt + 68, f"{train}  일반실", 8.0)
        _text_top(x0 + 12, yt + 96, route, 9.6, bold=True)
        _text_top(x0 + 12, yt + 126, "어른 1매, 어린이 0매", 8.0)
        _text_top(x0 + 12, yt + 158, "승인일시: 20261203 (사전결제)", 7.6, color="#475569")
        _text_top(x0 + 12, yt + 188, f"결제금액: {amt:,}원", 10.2, bold=True)
        ktx_bboxes.append(_to_bbox(x0, yt, x1, yb))

    c.save()

    extracted = ExtractedReport(
        page_count=4,
        pages=[
            PageClassification(page=1, page_type="trip_report_main", summary="출장복명서 본문 (안전보건팀-2026-211)"),
            PageClassification(page=2, page_type="map_capture", summary="별첨 여비내역 표 및 네이버 지도 캡처"),
            PageClassification(page=3, page_type="receipts", summary="하이패스 통행료 영수증 4건"),
            PageClassification(page=4, page_type="receipts", summary="KORAIL KTX 승차권 영수증 2건"),
        ],
        basic_info=BasicInfo(
            doc_no="안전보건팀-2026-211",
            department="안전보건팀",
            position="과장",
            applicant_name="도현록",
            companions_raw="팀장 배정원, 과장 도현록",
            companion_names=["배정원", "도현록"],
            trip_start_date="2026-12-04",
            trip_end_date="2026-12-04",
            trip_start_time=None,
            trip_end_time=None,
            trip_datetime_raw="12월 4일 (1일)",
            trip_days_stated=1,
            nights_stated=0,
            origin="대구",
            destination="울산역",
            transport_modes_raw="KTX,자차",
            trip_purpose="건설안전협의회 참석(CSMA)",
            trip_result="출장결과보고서 및 별도 결과보고",
            field_boxes=[
                FieldBox(field_name="applicant_name", page=1, text="도현록", bbox=_to_bbox(420, 185, 550, 212)),
                FieldBox(field_name="companions", page=1, text="팀장 배정원, 과장 도현록", bbox=_to_bbox(130, 266, 550, 293)),
                FieldBox(field_name="transport_modes", page=1, text="KTX,자차", bbox=_to_bbox(130, 239, 550, 266)),
                FieldBox(field_name="trip_datetime", page=1, text="12월 4일 (1일)", bbox=_to_bbox(130, 212, 550, 239)),
                FieldBox(field_name="basic_info_block", page=1, text="기본정보 표", bbox=_to_bbox(45, 185, 550, 355)),
            ],
        ),
        expense_items=[
            ExpenseLineItem(
                page=1,
                category="fuel",
                description="유류비 (204km 본문 기재 / 39,520원)",
                usage_date="2026-12-04",
                origin="대구",
                destination="울산역",
                distance_km=204,
                distance_type="round_trip",
                amount=39520,
                vehicle_or_person="도현록(자차)",
                bbox=_to_bbox(45, 442, 550, 500),
            ),
            ExpenseLineItem(
                page=1,
                category="ktx_rail",
                description="KTX 일반실 (김천구미→울산)",
                usage_date="2026-12-04",
                origin="대구",
                destination="울산역",
                seat_class="일반실",
                amount=16700,
                vehicle_or_person="배정원",
                bbox=_to_bbox(242, 442, 314, 464),
            ),
            ExpenseLineItem(
                page=1,
                category="ktx_rail",
                description="KTX 일반실 (울산→김천구미)",
                usage_date="2026-12-04",
                origin="울산역",
                destination="대구",
                seat_class="일반실",
                amount=16700,
                vehicle_or_person="배정원",
                bbox=_to_bbox(242, 462, 314, 480),
            ),
            ExpenseLineItem(
                page=1,
                category="hipass_toll",
                description="하이패스 통행료 4건",
                usage_date="2026-12-04",
                amount=13900,
                vehicle_or_person="도현록(자차)",
                bbox=_to_bbox(314, 442, 366, 500),
            ),
        ],
        meal_detail_entries=[],
        summary_totals=SummaryTotals(
            page=1,
            subtotals=[
                SummarySubtotal(label="교통비(유류비) 합계", category="fuel", stated_amount=72920, page=1, bbox=_to_bbox(242, 500, 314, 524)),
                SummarySubtotal(label="통행료 합계", category="hipass_toll", stated_amount=13900, page=1, bbox=_to_bbox(314, 500, 366, 524)),
            ],
            grand_total_stated=86820,
            bbox=_to_bbox(45, 500, 550, 524),
        ),
        evidence_items=[
            EvidenceItem(
                page=2,
                evidence_type="naver_map",
                origin="우방",
                destination="울산KTX우방아이유쉘퍼스트아파트",
                distance_km=104,
                trip_type="one_way",
                is_recommended_route=True,
                notes="별첨 여비내역 표: 편도 104km / 왕복 208km / 청구 39,520원",
                bbox=map_bbox,
            ),
            EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", usage_time="17:11", origin="서울산", destination="유천", amount=6800, bbox=hipass_bboxes[0]),
            EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", usage_time="08:24", origin="밀양입구JC", destination="서울산", amount=2500, bbox=hipass_bboxes[1]),
            EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", usage_time="07:50", origin="수성", destination="밀양입구JC", amount=2900, bbox=hipass_bboxes[2]),
            EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", usage_time="07:25", origin="대구남부순환도로", destination="앞산", amount=1700, bbox=hipass_bboxes[3]),
            EvidenceItem(page=4, evidence_type="ktx_rail", usage_date="2026-12-04", usage_time="07:39", origin="김천구미", destination="울산", seat_class="일반실", ticket_count=1, amount=16700, bbox=ktx_bboxes[0]),
            EvidenceItem(page=4, evidence_type="ktx_rail", usage_date="2026-12-04", usage_time="16:32", origin="울산", destination="김천구미", seat_class="일반실", ticket_count=1, amount=16700, bbox=ktx_bboxes[1]),
        ],
    )

    return buf.getvalue(), extracted
