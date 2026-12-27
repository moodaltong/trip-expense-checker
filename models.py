from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class BoundingBox(BaseModel):
    """0~1000 정규화 좌표 [ymin, xmin, ymax, xmax]"""

    ymin: float = Field(..., description="상단 Y 좌표 (0~1000)")
    xmin: float = Field(..., description="좌측 X 좌표 (0~1000)")
    ymax: float = Field(..., description="하단 Y 좌표 (0~1000)")
    xmax: float = Field(..., description="우측 X 좌표 (0~1000)")

    def clamped(self) -> "BoundingBox":
        y0 = max(0.0, min(1000.0, float(self.ymin)))
        x0 = max(0.0, min(1000.0, float(self.xmin)))
        y1 = max(0.0, min(1000.0, float(self.ymax)))
        x1 = max(0.0, min(1000.0, float(self.xmax)))
        if y1 < y0:
            y0, y1 = y1, y0
        if x1 < x0:
            x0, x1 = x1, x0
        return BoundingBox(ymin=y0, xmin=x0, ymax=y1, xmax=x1)


class FieldBox(BaseModel):
    """특정 기재 필드의 페이지 및 바운딩박스"""

    field_name: str = Field(..., description="필드 식별자 (예: trip_datetime, applicant_name, companions, fuel_row)")
    page: int = Field(1, description="1-based 페이지 번호")
    text: Optional[str] = Field(None, description="원본 기재 텍스트")
    bbox: Optional[BoundingBox] = Field(None, description="정규화 바운딩박스")


class BasicInfo(BaseModel):
    """출장복명서 기본 정보"""

    doc_no: Optional[str] = Field(None, description="문서번호")
    department: Optional[str] = Field(None, description="소속팀/부서")
    position: Optional[str] = Field(None, description="직급/직책")
    applicant_name: Optional[str] = Field(None, description="성명(기안자)")
    companions_raw: Optional[str] = Field(None, description="동행자란 원문 그대로")
    companion_names: List[str] = Field(default_factory=list, description="동행자란에 적힌 이름 목록")
    trip_start_date: Optional[str] = Field(None, description="출장 시작일 (YYYY-MM-DD)")
    trip_end_date: Optional[str] = Field(None, description="출장 종료일 (YYYY-MM-DD)")
    trip_start_time: Optional[str] = Field(None, description="출발 시각 (HH:MM). 미기재 시 반드시 null")
    trip_end_time: Optional[str] = Field(None, description="도착 시각 (HH:MM). 미기재 시 반드시 null")
    trip_datetime_raw: Optional[str] = Field(None, description="출장일시 원문 그대로")
    trip_days_stated: Optional[int] = Field(None, description="본문에 기재된 출장일수")
    nights_stated: Optional[int] = Field(None, description="본문에 기재된 숙박일수(박)")
    origin: Optional[str] = Field(None, description="출발지")
    destination: Optional[str] = Field(None, description="출장지/도착지")
    transport_modes_raw: Optional[str] = Field(None, description="교통수단 원문 그대로")
    trip_purpose: Optional[str] = Field(None, description="출장목적")
    trip_result: Optional[str] = Field(None, description="출장결과/수행내용")
    field_boxes: List[FieldBox] = Field(default_factory=list, description="주요 필드의 위치 좌표")

    def get_field_box(self, field_name: str) -> Optional[FieldBox]:
        for fb in self.field_boxes:
            if fb.field_name == field_name:
                return fb
        return None


ExpenseCategory = Literal[
    "fuel",
    "hipass_toll",
    "parking",
    "ktx_rail",
    "flight",
    "bus_subway",
    "taxi",
    "meal",
    "lodging",
    "other",
]


class ExpenseLineItem(BaseModel):
    """복명서 본문 여비내역 표의 개별 청구 행"""

    page: int = Field(1, description="1-based 페이지 번호")
    category: ExpenseCategory = Field(..., description="비용 분류")
    description: Optional[str] = Field(None, description="적요/세부내역 원문")
    usage_date: Optional[str] = Field(None, description="사용일자 (YYYY-MM-DD)")
    origin: Optional[str] = Field(None, description="출발지")
    destination: Optional[str] = Field(None, description="도착지")
    distance_km: Optional[float] = Field(None, description="본문 기재 거리(km)")
    distance_type: Literal["one_way", "round_trip", "unknown"] = Field(
        "unknown", description="편도/왕복 구분"
    )
    quantity: Optional[float] = Field(None, description="수량/건수/일수/인원")
    unit_price: Optional[int] = Field(None, description="단가(원)")
    amount: Optional[int] = Field(None, description="청구 금액(원)")
    stated_row_total: Optional[int] = Field(None, description="행 합계란 기재액(있는 경우)")
    seat_class: Optional[str] = Field(None, description="좌석등급(일반실/특실 등)")
    vehicle_or_person: Optional[str] = Field(None, description="사용자/차량 구분 (예: 자차1, 배정원)")
    notes: Optional[str] = Field(None, description="비고")
    bbox: Optional[BoundingBox] = Field(None, description="해당 비용 금액 칸 바운딩박스")
    distance_bbox: Optional[BoundingBox] = Field(
        None, description="유류비 항목의 본문 '거리' 숫자 칸(예: 204) 별도 바운딩박스"
    )


class MealDetailEntry(BaseModel):
    """하단 식대발생 상세내역 표의 개별 행"""

    page: int = Field(1, description="1-based 페이지 번호")
    usage_date: Optional[str] = Field(None, description="사용일자 (YYYY-MM-DD)")
    merchant: Optional[str] = Field(None, description="상호/식당명")
    headcount: Optional[int] = Field(None, description="기재 인원수")
    users_raw: Optional[str] = Field(None, description="사용자/참석자 명단 원문")
    amount: Optional[int] = Field(None, description="금액(원)")
    bbox: Optional[BoundingBox] = Field(None, description="바운딩박스")


class SummarySubtotal(BaseModel):
    """복명서 내 기재된 소계/열합계"""

    label: str = Field(..., description="합계 라벨 (예: 교통비 계, 식비 계, 1일차 합계)")
    category: Optional[ExpenseCategory] = Field(None, description="해당 비용 분류(알 수 있는 경우)")
    stated_amount: int = Field(..., description="문서에 기재된 합계 금액(원)")
    page: int = Field(1, description="1-based 페이지 번호")
    bbox: Optional[BoundingBox] = Field(None, description="바운딩박스")


class SummaryTotals(BaseModel):
    """본문 여비내역 총합계 및 소계 정보"""

    page: int = Field(1, description="1-based 페이지 번호")
    subtotals: List[SummarySubtotal] = Field(default_factory=list, description="행/열 소계 목록")
    grand_total_stated: Optional[int] = Field(None, description="본문 기재 총합계(원)")
    bbox: Optional[BoundingBox] = Field(None, description="총합계 영역 바운딩박스")


EvidenceType = Literal[
    "naver_map",
    "hipass_toll",
    "parking",
    "ktx_rail",
    "flight",
    "bus_subway",
    "taxi",
    "fuel",
    "meal",
    "lodging",
    "other",
]


class EvidenceItem(BaseModel):
    """뒤쪽 첨부 백데이터(네이버 지도 캡처, 하이패스/KTX/식비/숙박 영수증 등) 개별 건"""

    page: int = Field(..., description="1-based 페이지 번호")
    evidence_type: EvidenceType = Field(..., description="증빙 유형")
    usage_date: Optional[str] = Field(None, description="영수증/캡처 일자 (YYYY-MM-DD)")
    usage_time: Optional[str] = Field(None, description="시각 (HH:MM)")
    merchant_or_route: Optional[str] = Field(None, description="가맹점명 또는 구간/경로 설명")
    origin: Optional[str] = Field(None, description="출발지/출발역/진입IC")
    destination: Optional[str] = Field(None, description="도착지/도착역/진출IC")
    distance_km: Optional[float] = Field(None, description="지도 캡처 거리(km)")
    trip_type: Literal["one_way", "round_trip", "unknown"] = Field(
        "unknown", description="편도/왕복 구분"
    )
    is_recommended_route: Optional[bool] = Field(
        None, description="네이버 지도 '추천거리' 여부"
    )
    seat_class: Optional[str] = Field(None, description="철도/항공 좌석 등급 (예: 일반실, 특실)")
    ticket_count: Optional[int] = Field(None, description="영수증 1장에 포함된 승차 인원/매수")
    room_count: Optional[int] = Field(None, description="숙박 객실 수")
    night_count: Optional[int] = Field(None, description="숙박 박수")
    amount: Optional[int] = Field(None, description="결제/승인 금액(원)")
    is_blurry_or_unreadable: bool = Field(
        False, description="인쇄 흐림·잘림·저화질로 육안 확인 필요 여부"
    )
    blurry_reason: Optional[str] = Field(None, description="흐림/판독불가 사유")
    vehicle_number: Optional[str] = Field(None, description="차량번호/하이패스 카드 구분")
    notes: Optional[str] = Field(None, description="기타 참고 메모")
    bbox: Optional[BoundingBox] = Field(None, description="증빙 영역 바운딩박스")


PageType = Literal[
    "trip_report_main",
    "meal_detail",
    "map_capture",
    "receipts",
    "mixed",
    "other",
]


class PageClassification(BaseModel):
    page: int = Field(..., description="1-based 페이지 번호")
    page_type: PageType = Field(..., description="페이지 유형")
    summary: Optional[str] = Field(None, description="페이지 간단 요약")


class ExtractedReport(BaseModel):
    """Gemini Vision 전체 추출 결과"""

    page_count: int = Field(1, description="총 페이지 수")
    pages: List[PageClassification] = Field(default_factory=list)
    basic_info: BasicInfo = Field(default_factory=BasicInfo)
    expense_items: List[ExpenseLineItem] = Field(default_factory=list)
    meal_detail_entries: List[MealDetailEntry] = Field(default_factory=list)
    summary_totals: SummaryTotals = Field(default_factory=SummaryTotals)
    evidence_items: List[EvidenceItem] = Field(default_factory=list)
    extraction_notes: List[str] = Field(default_factory=list)


class LinkedAnnotation(BaseModel):
    """하나의 점검 항목(#N)과 연결된 보조 증빙 페이지 마킹 위치"""

    page: int
    sub_label: Optional[str] = None
    bbox: Optional[BoundingBox] = None
    search_terms: List[str] = Field(default_factory=list)


CheckStatus = Literal["PASS", "WARN", "FAIL"]


class CheckFinding(BaseModel):
    """결정론적 규칙 엔진이 생성한 개별 점검 결과 항목"""

    tag_id: str = Field(..., description="마킹 번호 배지 (예: #1, #2)")
    page: int = Field(1, description="주요 표시 페이지 (1-based)")
    category: str = Field(..., description="점검 분류 (인원/기재사항/유류비/통행료/철도/식비/숙박료 등)")
    title: str = Field(..., description="짧은 점검 항목명")
    short_label: str = Field(..., description="PDF 박스 위에 표시할 짧은 한글 라벨")
    claimed_text: str = Field(..., description="청구/기재 내용")
    rule_text: str = Field(..., description="적용 기준")
    evidence_text: str = Field(..., description="백데이터 대조 결과")
    status: CheckStatus
    bbox: Optional[BoundingBox] = None
    search_terms: List[str] = Field(default_factory=list)
    linked_annotations: List[LinkedAnnotation] = Field(default_factory=list)
    claimed_amount: Optional[int] = None
    verified_amount: Optional[int] = None
    detail_note: Optional[str] = None
    priority: int = Field(50, description="크로스체크 우선순위 (낮을수록 중요)")


OverallVerdict = Literal["적합", "확인필요", "보완·반려권고"]


class ValidationResult(BaseModel):
    """규칙 엔진 최종 검증 결과"""

    total_people: int
    unique_names: List[str]
    trip_days: int
    nights: int
    transport_scenario: str
    total_claimed: int
    total_verified: int
    overall_status: OverallVerdict
    pass_count: int
    warn_count: int
    fail_count: int
    findings: List[CheckFinding]
    cross_check_points: List[str]
    basic_info: BasicInfo
    calculation_breakdown: Dict[str, Any] = Field(default_factory=dict)
    policy_snapshot: Dict[str, Any] = Field(default_factory=dict)
