from __future__ import annotations

import datetime
import re
from typing import Any, Dict, List, Optional, Tuple

from config import PolicyConfig, parse_people_names
from models import (
    BasicInfo,
    BoundingBox,
    CheckFinding,
    CheckStatus,
    EvidenceItem,
    ExpenseLineItem,
    ExtractedReport,
    LinkedAnnotation,
    OverallVerdict,
    ValidationResult,
)


def _fmt_krw(amount: Optional[int]) -> str:
    if amount is None:
        return "-"
    return f"{int(amount):,}원"


def _fmt_km(km: Optional[float]) -> str:
    if km is None:
        return "-"
    if abs(km - round(km)) < 1e-6:
        return f"{int(round(km))}km"
    return f"{km:.1f}km"


def _parse_date(date_str: Optional[str]) -> Optional[datetime.date]:
    if not date_str:
        return None
    s = date_str.strip()
    m = re.search(r"(\d{4})[-./년\s]+(\d{1,2})[-./월\s]+(\d{1,2})", s)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m2 = re.search(r"(\d{2})[-./](\d{1,2})[-./](\d{1,2})", s)
    if m2:
        try:
            yr = 2000 + int(m2.group(1))
            return datetime.date(yr, int(m2.group(2)), int(m2.group(3)))
        except ValueError:
            return None
    return None


def _has_time_value(time_str: Optional[str]) -> bool:
    if not time_str:
        return False
    return bool(re.search(r"\d{1,2}\s*[:시]\s*\d{0,2}", time_str.strip()))


def _normalize_place(text: Optional[str]) -> str:
    """지역/역명 비교를 위한 정규화. 예: '동대구역' -> '대구', '서울역' -> '서울'."""
    if not text:
        return ""
    s = re.sub(r"\s+", "", text.strip())
    s = re.sub(r"(특별시|광역시|특별자치시|특별자치도|도|시|군|구|읍|면|동|역|터미널|IC|JC|TG|영업소|공항)$", "", s)
    # 자주 등장하는 광역역 별칭
    aliases = {
        "동대구": "대구",
        "서대구": "대구",
        "북대구": "대구",
        "신대구": "대구",
        "수서": "서울",
        "용산": "서울",
        "영등포": "서울",
        "광명": "서울",
        "청량리": "서울",
        "동서울": "서울",
        "송정": "광주",
        "광주송정": "광주",
        "천안아산": "천안",
        "신경주": "경주",
        "울산(통도사)": "울산",
        "김천(구미)": "김천구미",
    }
    return aliases.get(s, s)


def _places_match(a: Optional[str], b: Optional[str]) -> bool:
    na = _normalize_place(a)
    nb = _normalize_place(b)
    if not na or not nb:
        return True  # 비교 불가 시 불일치 단정 금지
    if na == nb:
        return True
    if na in nb or nb in na:
        return True
    return False


def _short_terms_for_amount(amount: Optional[int]) -> List[str]:
    if amount is None:
        return []
    return [f"{amount:,}", str(amount)]


def _is_taxi_item(item: ExpenseLineItem) -> bool:
    if item.category == "taxi":
        return True
    desc = f"{item.description or ''} {item.notes or ''}"
    return "택시" in desc or "taxi" in desc.lower() or "카카오t" in desc.lower()


def _is_taxi_evidence(ev: EvidenceItem) -> bool:
    if ev.evidence_type == "taxi":
        return True
    desc = f"{ev.merchant_or_route or ''} {ev.notes or ''}"
    return "택시" in desc or "taxi" in desc.lower()


def _sum_amounts(items: List[int]) -> int:
    return int(sum(x for x in items if x is not None))


def _resolve_trip_duration(basic: BasicInfo) -> Tuple[int, int, Optional[datetime.date], Optional[datetime.date]]:
    """(trip_days, nights, start_date, end_date) 결정론적 산출."""
    start_d = _parse_date(basic.trip_start_date)
    end_d = _parse_date(basic.trip_end_date)

    if start_d is None and basic.trip_datetime_raw:
        dates = re.findall(r"\d{4}[-./년\s]+\d{1,2}[-./월\s]+\d{1,2}", basic.trip_datetime_raw)
        if dates:
            start_d = _parse_date(dates[0])
            end_d = _parse_date(dates[-1]) if len(dates) >= 2 else start_d

    if start_d and end_d is None:
        end_d = start_d

    if start_d and end_d and end_d >= start_d:
        nights = (end_d - start_d).days
        days = nights + 1
        return days, nights, start_d, end_d

    if basic.trip_days_stated and basic.trip_days_stated >= 1:
        days = int(basic.trip_days_stated)
        nights = int(basic.nights_stated) if basic.nights_stated is not None else max(0, days - 1)
        return days, nights, start_d, end_d

    return 1, 0, start_d, end_d


def _detect_transport_scenario(
    expense_items: List[ExpenseLineItem],
    evidence_items: List[EvidenceItem],
    basic: BasicInfo,
    total_people: int,
) -> Tuple[str, bool, bool, int]:
    """
    (시나리오명, 자차포함여부, 대중교통포함여부, 추정 자차 대수) 반환
    """
    fuel_items = [i for i in expense_items if i.category == "fuel"]
    has_car_expense = any(i.category in ("fuel", "hipass_toll", "parking") for i in expense_items)
    has_car_evidence = any(e.evidence_type in ("naver_map", "hipass_toll", "fuel", "parking") for e in evidence_items)
    has_car_text = any(k in (basic.transport_modes_raw or "") for k in ("자차", "자가용", "차량", "승용차", "법인차", "개인차"))
    has_car = has_car_expense or has_car_evidence or has_car_text

    has_transit_expense = any(i.category in ("ktx_rail", "flight", "bus_subway") for i in expense_items)
    has_transit_evidence = any(e.evidence_type in ("ktx_rail", "flight", "bus_subway") for e in evidence_items)
    has_transit_text = any(k in (basic.transport_modes_raw or "") for k in ("KTX", "SRT", "기차", "철도", "버스", "지하철", "항공", "비행기", "대중교통"))
    has_transit = has_transit_expense or has_transit_evidence or has_transit_text

    # 자차 대수 추정 (유류비 행 수 / 서로 다른 차량번호 / 서로 다른 지도 캡처 수)
    distinct_vehicles = {
        (i.vehicle_or_person or "").strip()
        for i in fuel_items
        if (i.vehicle_or_person or "").strip()
    }
    distinct_plates = {
        (e.vehicle_number or "").strip()
        for e in evidence_items
        if e.evidence_type in ("hipass_toll", "fuel") and (e.vehicle_number or "").strip()
    }
    car_count = max(len(distinct_vehicles), len(distinct_plates), len(fuel_items) if len(fuel_items) > 1 else (1 if has_car else 0))

    if has_car and has_transit:
        return "혼합 이동 (자차+대중교통)", True, True, max(1, car_count)
    has_carpool_text = any(
        k in (basic.transport_modes_raw or "") for k in ("동승", "합승", "1대", "동일차량", "같은차")
    )
    if has_car and not has_transit:
        if total_people >= 2:
            if has_carpool_text:
                return "자차 동승 (1대 이동)", True, False, 1
            if car_count >= 2:
                return f"자차 복수 이용 (추정 {car_count}대)", True, False, car_count
            return "자차 동승 (1대 이동)", True, False, 1
        return "자차 단독", True, False, 1
    if has_transit and not has_car:
        return "전원 대중교통", False, True, 0
    return "미확인", False, False, 0


def _first_bbox_for_field(basic: BasicInfo, *field_names: str) -> Tuple[int, Optional[BoundingBox]]:
    for name in field_names:
        fb = basic.get_field_box(name)
        if fb and fb.bbox:
            return fb.page, fb.bbox
    return 1, None


def validate_report(extracted: ExtractedReport, policy: PolicyConfig) -> ValidationResult:
    """
    Python 결정론적 규칙 엔진.
    LLM이 추출한 구조화 데이터(extracted)와 사내 정책(policy)을 받아
    모든 금액 계산·한도 검증·백데이터 대조를 정확히 수행한다.
    """
    basic = extracted.basic_info
    expense_items = extracted.expense_items
    evidence_items = extracted.evidence_items
    meal_details = extracted.meal_detail_entries

    findings: List[CheckFinding] = []
    breakdown: Dict[str, Any] = {}

    def _add(
        *,
        page: int,
        category: str,
        title: str,
        short_label: str,
        claimed_text: str,
        rule_text: str,
        evidence_text: str,
        status: CheckStatus,
        bbox: Optional[BoundingBox] = None,
        search_terms: Optional[List[str]] = None,
        linked_annotations: Optional[List[LinkedAnnotation]] = None,
        claimed_amount: Optional[int] = None,
        verified_amount: Optional[int] = None,
        detail_note: Optional[str] = None,
        priority: int = 50,
    ) -> None:
        findings.append(
            CheckFinding(
                tag_id="#0",
                page=max(1, page or 1),
                category=category,
                title=title,
                short_label=short_label,
                claimed_text=claimed_text,
                rule_text=rule_text,
                evidence_text=evidence_text,
                status=status,
                bbox=bbox,
                search_terms=search_terms or [],
                linked_annotations=linked_annotations or [],
                claimed_amount=claimed_amount,
                verified_amount=verified_amount,
                detail_note=detail_note,
                priority=priority,
            )
        )

    # =====================================================================
    # 0) 총 출장인원(N명) 산정 (필수 선행 로직: 본인 중복 제거)
    # =====================================================================
    unique_names = parse_people_names(
        basic.applicant_name,
        basic.companions_raw,
        basic.companion_names,
    )
    total_people = max(1, len(unique_names))
    comp_page, comp_bbox = _first_bbox_for_field(basic, "companions", "applicant_name", "basic_info_block")
    dedup_note = ""
    if basic.companions_raw and basic.applicant_name:
        norm_app = parse_people_names(basic.applicant_name, None, None)
        if norm_app and norm_app[0] in (basic.companions_raw or ""):
            dedup_note = " (동행자란 본인 중복 제거)"

    if unique_names:
        comp_terms: List[str] = []
        if basic.companions_raw and len(basic.companions_raw.strip()) >= 2:
            comp_terms.append(basic.companions_raw.strip())
        # 기안자(결재란) 대신 동행자란 이름 우선 매칭
        for n in reversed(unique_names):
            if len(n) >= 2:
                comp_terms.append(n)
        _add(
            page=comp_page,
            category="인원산정",
            title="총 출장인원(N명)",
            short_label=f"총 {total_people}명 ({', '.join(unique_names)})",
            claimed_text=f"기안자: {basic.applicant_name or '-'} / 동행자: {basic.companions_raw or '없음'}",
            rule_text="기안자 + 동행자 중복 제거 고유 인원 산정",
            evidence_text=f"N = {total_people}명 [{', '.join(unique_names)}]{dedup_note}",
            status="PASS",
            bbox=comp_bbox,
            search_terms=comp_terms,
            priority=15,
        )
    else:
        _add(
            page=comp_page,
            category="인원산정",
            title="총 출장인원(N명)",
            short_label="성명 미인식 - 인원 확인",
            claimed_text=f"기안자: {basic.applicant_name or '미기재'} / 동행자: {basic.companions_raw or '미기재'}",
            rule_text="기안자 + 동행자 중복 제거 고유 인원 산정",
            evidence_text="이름 미인식으로 기본 N=1명 적용 (육안 확인 필요)",
            status="WARN",
            bbox=comp_bbox,
            priority=12,
        )

    trip_days, nights, start_date, end_date = _resolve_trip_duration(basic)
    breakdown["people"] = {
        "total_people": total_people,
        "unique_names": unique_names,
        "applicant_raw": basic.applicant_name,
        "companions_raw": basic.companions_raw,
        "dedup_applied": bool(dedup_note),
    }
    breakdown["duration"] = {
        "trip_days": trip_days,
        "nights": nights,
        "start_date": start_date.isoformat() if start_date else None,
        "end_date": end_date.isoformat() if end_date else None,
    }

    # =====================================================================
    # 4-1) 복명서 필수 기재 항목 체크 & 출발/도착 시각 체크
    # =====================================================================
    missing_fields: List[str] = []
    if not (basic.department or "").strip():
        missing_fields.append("소속팀")
    if not (basic.position or "").strip():
        missing_fields.append("직급")
    if not (basic.applicant_name or "").strip():
        missing_fields.append("성명")
    if not (basic.transport_modes_raw or "").strip():
        missing_fields.append("교통수단")
    if not (basic.trip_purpose or "").strip():
        missing_fields.append("출장목적")
    if not (basic.trip_result or "").strip():
        missing_fields.append("출장결과")

    info_page, info_bbox = _first_bbox_for_field(basic, "basic_info_block", "trip_purpose", "trip_result")
    if missing_fields:
        _add(
            page=info_page,
            category="기재사항",
            title="필수 기본정보 기재",
            short_label=f"필수항목 누락: {', '.join(missing_fields[:3])}",
            claimed_text=f"누락 의심: {', '.join(missing_fields)}",
            rule_text="소속팀·직급·성명·동행자·교통수단·목적·결과 필수 기재",
            evidence_text=f"{len(missing_fields)}개 항목 미기재 또는 판독 누락",
            status="WARN",
            bbox=info_bbox,
            priority=22,
        )
    else:
        _add(
            page=info_page,
            category="기재사항",
            title="필수 기본정보 기재",
            short_label="기본정보 필수항목 기재",
            claimed_text=f"{basic.department} / {basic.position} {basic.applicant_name}",
            rule_text="소속팀·직급·성명·교통수단·목적·결과 필수 기재",
            evidence_text="필수 기본 항목 모두 기재 확인",
            status="PASS",
            bbox=info_bbox,
            search_terms=[t for t in [basic.trip_purpose, basic.department, "출장목적"] if t],
            priority=90,
        )

    # 출발/도착 시각 체크
    dt_page, dt_bbox = _first_bbox_for_field(basic, "trip_datetime", "basic_info_block")
    has_start_time = _has_time_value(basic.trip_start_time)
    has_end_time = _has_time_value(basic.trip_end_time)
    if policy.require_departure_arrival_time:
        if not has_start_time or not has_end_time:
            missing_t = []
            if not has_start_time:
                missing_t.append("출발시각")
            if not has_end_time:
                missing_t.append("도착시각")
            _add(
                page=dt_page,
                category="출장일시",
                title="출장 출발/도착시각",
                short_label="출발/도착시각 미기재",
                claimed_text=basic.trip_datetime_raw or f"{basic.trip_start_date or '-'} ~ {basic.trip_end_date or '-'}",
                rule_text="날짜와 출발/도착 시각(HH:MM) 정확히 기재 필수",
                evidence_text=f"{', '.join(missing_t)} 미기재 — 육안/보완 확인 필요",
                status="WARN",
                bbox=dt_bbox,
                search_terms=[basic.trip_datetime_raw] if basic.trip_datetime_raw else [],
                priority=18,
            )
        else:
            _add(
                page=dt_page,
                category="출장일시",
                title="출장 출발/도착시각",
                short_label=f"{trip_days}일({nights}박) 시각 기재 확인",
                claimed_text=(
                    f"{basic.trip_start_date or '-'} {basic.trip_start_time} ~ "
                    f"{basic.trip_end_date or '-'} {basic.trip_end_time}"
                ),
                rule_text="날짜와 출발/도착 시각(HH:MM) 정확히 기재 필수",
                evidence_text=f"출장일수 {trip_days}일 ({nights}박 {trip_days}일) / 시각 기재 완료",
                status="PASS",
                bbox=dt_bbox,
                search_terms=[basic.trip_start_time or "", basic.trip_end_time or ""],
                priority=85,
            )

    # =====================================================================
    # 1) 교통비 다인 이동 수단 조합 판별
    # =====================================================================
    scenario, has_car, has_transit, est_cars = _detect_transport_scenario(
        expense_items, evidence_items, basic, total_people
    )
    breakdown["transport_scenario"] = {
        "scenario": scenario,
        "has_car": has_car,
        "has_transit": has_transit,
        "estimated_cars": est_cars,
    }

    # 총 청구/검증 금액 누적 (카테고리별 결정론적 산정)
    verified_by_cat: Dict[str, int] = {}
    claimed_by_cat: Dict[str, int] = {}

    # =====================================================================
    # 1-A) 택시비 검증 (지원 불가 -> 즉시 FAIL)
    # =====================================================================
    taxi_expenses = [i for i in expense_items if _is_taxi_item(i)]
    taxi_evidences = [e for e in evidence_items if _is_taxi_evidence(e)]
    if taxi_expenses or taxi_evidences:
        taxi_exp_sum = _sum_amounts([i.amount or 0 for i in taxi_expenses])
        taxi_ev_sum = _sum_amounts([e.amount or 0 for e in taxi_evidences])
        taxi_claimed = taxi_exp_sum if taxi_exp_sum > 0 else taxi_ev_sum
        claimed_by_cat["taxi"] = taxi_claimed
        if not policy.allow_taxi:
            verified_by_cat["taxi"] = 0
            first_taxi = taxi_expenses[0] if taxi_expenses else None
            t_page = first_taxi.page if first_taxi else taxi_evidences[0].page
            t_bbox = first_taxi.bbox if first_taxi else taxi_evidences[0].bbox
            links = [
                LinkedAnnotation(
                    page=e.page,
                    sub_label="택시비 영수증(지원불가)",
                    bbox=e.bbox,
                    search_terms=_short_terms_for_amount(e.amount),
                )
                for e in taxi_evidences
            ]
            _add(
                page=t_page,
                category="택시비",
                title="택시비 지원 불가 위반",
                short_label=f"택시비 {_fmt_krw(taxi_claimed)} 지원불가",
                claimed_text=f"본문 {len(taxi_expenses)}건 ({_fmt_krw(taxi_exp_sum)})",
                rule_text="택시비 지원 불가 (전액 불인정)",
                evidence_text=f"택시 증빙 {len(taxi_evidences)}건 ({_fmt_krw(taxi_ev_sum)}) 확인",
                status="FAIL",
                bbox=t_bbox,
                search_terms=["택시"] + _short_terms_for_amount(taxi_claimed),
                linked_annotations=links,
                claimed_amount=taxi_claimed,
                verified_amount=0,
                priority=5,
            )
        else:
            verified_by_cat["taxi"] = taxi_claimed

    # =====================================================================
    # 사내 양식 보정: '교통비(유류비)' 한 칸에 KTX+유류비가 합산 추출된 경우 결정론적 분리
    # (예: 안전보건팀-2026-211의 16,700 + 16,700 + 39,520 = 72,920원)
    # =====================================================================
    _raw_fuel = [i for i in expense_items if i.category == "fuel" and not _is_taxi_item(i)]
    _raw_rail = [i for i in expense_items if i.category == "ktx_rail"]
    _raw_rail_ev = [e for e in evidence_items if e.evidence_type == "ktx_rail"]
    _raw_map_ev = [e for e in evidence_items if e.evidence_type == "naver_map" and e.distance_km]
    if _raw_fuel and not _raw_rail and _raw_rail_ev and _raw_map_ev:
        _fuel_sum = _sum_amounts([i.amount or 0 for i in _raw_fuel])
        _rail_ev_sum = _sum_amounts([e.amount or 0 for e in _raw_rail_ev])
        _m0 = _raw_map_ev[0]
        _m_rt = float(_m0.distance_km) * (2.0 if _m0.trip_type == "one_way" else 1.0)
        _exp_fuel = int(round(_m_rt * policy.fuel_rate_per_km))
        if abs(_fuel_sum - (_exp_fuel + _rail_ev_sum)) <= policy.amount_tolerance_krw:
            _template_fuel = _raw_fuel[0]
            adjusted_items: List[ExpenseLineItem] = [
                i for i in expense_items if i not in _raw_fuel
            ]
            adjusted_items.append(
                _template_fuel.model_copy(
                    update={
                        "amount": _exp_fuel,
                        "description": f"{_template_fuel.description or '유류비'} (교통비 열 자동분리: 유류비 {_fmt_krw(_exp_fuel)})",
                    }
                )
            )
            adjusted_items.append(
                ExpenseLineItem(
                    page=_template_fuel.page,
                    category="ktx_rail",
                    description=f"KTX 영수증 {len(_raw_rail_ev)}건 (교통비 열 자동분리: {_fmt_krw(_rail_ev_sum)})",
                    origin=basic.origin,
                    destination=basic.destination,
                    amount=_rail_ev_sum,
                    bbox=_template_fuel.bbox,
                )
            )
            expense_items = adjusted_items
            breakdown["template_column_split"] = {
                "original_merged_amount": _fuel_sum,
                "split_fuel_amount": _exp_fuel,
                "split_ktx_amount": _rail_ev_sum,
                "note": "교통비(유류비) 단일 열에 KTX+유류비가 함께 기재된 것으로 확인되어 영수증 기준으로 자동 분리 검증함",
            }

    # =====================================================================
    # 1-B) 유류비 (자차) 검증
    # =====================================================================
    fuel_items = [i for i in expense_items if i.category == "fuel" and not _is_taxi_item(i)]
    map_evidences = [e for e in evidence_items if e.evidence_type == "naver_map"]
    fuel_evidences = [e for e in evidence_items if e.evidence_type == "fuel"]

    if fuel_items or map_evidences:
        claimed_fuel_total = _sum_amounts([i.amount or 0 for i in fuel_items])
        claimed_by_cat["fuel"] = claimed_fuel_total
        first_fuel = fuel_items[0] if fuel_items else None
        f_page = first_fuel.page if first_fuel else (map_evidences[0].page if map_evidences else 1)
        f_bbox = first_fuel.bbox if first_fuel else (map_evidences[0].bbox if map_evidences else None)

        # (1) 자차 동승 중복 청구 체크
        if len(fuel_items) >= 2:
            if total_people == 1 or ("동승" in scenario) or len(map_evidences) <= 1:
                _add(
                    page=f_page,
                    category="유류비",
                    title="자차 유류비 중복 청구 의심",
                    short_label=f"유류비 {len(fuel_items)}건 중복 청구 확인",
                    claimed_text=f"유류비 {len(fuel_items)}건 합계 {_fmt_krw(claimed_fuel_total)}",
                    rule_text="자차 동승 시 유류비·통행료·주차료 차량 1대분만 인정",
                    evidence_text=f"총 인원 {total_people}명 / 지도 {len(map_evidences)}건 대비 유류비 {len(fuel_items)}건 청구 — 중복 여부 확인 필수",
                    status="FAIL",
                    bbox=f_bbox,
                    search_terms=_short_terms_for_amount(claimed_fuel_total),
                    priority=6,
                )
            elif est_cars > total_people:
                _add(
                    page=f_page,
                    category="유류비",
                    title="자차 대수 초과",
                    short_label=f"자차 {est_cars}대 > 인원 {total_people}명",
                    claimed_text=f"유류비 {len(fuel_items)}건 ({_fmt_krw(claimed_fuel_total)})",
                    rule_text="자차 이용 대수는 총 출장인원(N명) 이내",
                    evidence_text=f"추정 차량 {est_cars}대가 인원 {total_people}명을 초과",
                    status="FAIL",
                    bbox=f_bbox,
                    priority=6,
                )

        # (2) 네이버 지도 캡처 거리 vs 본문 거리 대조 + 왕복 60km 이상 + 단가 계산
        map_roundtrip_km: Optional[float] = None
        map_calc_desc = ""
        map_links: List[LinkedAnnotation] = []
        map_ambiguous = False

        if map_evidences:
            # 지도 캡처들이 왕복인지 편도인지 계산
            valid_maps = [m for m in map_evidences if m.distance_km is not None and m.distance_km > 0]
            for idx_m, me in enumerate(map_evidences, start=1):
                map_links.append(
                    LinkedAnnotation(
                        page=me.page,
                        sub_label=f"지도 {_fmt_km(me.distance_km)}" if me.distance_km else "지도 캡처",
                        bbox=me.bbox,
                        search_terms=[str(int(round(me.distance_km)))] if me.distance_km else [],
                    )
                )
            if len(valid_maps) == 1:
                m0 = valid_maps[0]
                if m0.trip_type == "round_trip":
                    map_roundtrip_km = float(m0.distance_km)
                    map_calc_desc = f"지도 왕복 {_fmt_km(m0.distance_km)}"
                elif m0.trip_type == "one_way":
                    map_roundtrip_km = float(m0.distance_km) * 2.0
                    map_calc_desc = f"지도 편도 {_fmt_km(m0.distance_km)}×2 = 왕복 {_fmt_km(map_roundtrip_km)}"
                else:
                    # unknown: 본문 거리와 더 가까운 해석 선택하되 ambiguous 표시
                    body_d = first_fuel.distance_km if first_fuel else None
                    d_raw = float(m0.distance_km)
                    if body_d is not None:
                        diff_same = abs(body_d - d_raw)
                        diff_dbl = abs(body_d - d_raw * 2.0)
                        if diff_dbl <= diff_same:
                            map_roundtrip_km = d_raw * 2.0
                            map_calc_desc = f"지도 {_fmt_km(d_raw)}(편도추정)×2 = 왕복 {_fmt_km(map_roundtrip_km)}"
                        else:
                            map_roundtrip_km = d_raw
                            map_calc_desc = f"지도 {_fmt_km(d_raw)}(왕복추정)"
                    else:
                        map_roundtrip_km = d_raw * 2.0
                        map_calc_desc = f"지도 {_fmt_km(d_raw)}(편도추정)×2 = {_fmt_km(map_roundtrip_km)}"
                    map_ambiguous = True
            elif len(valid_maps) >= 2:
                # 2장 이상이면 편도 출발+복귀 합산으로 해석
                if all(m.trip_type == "one_way" for m in valid_maps):
                    map_roundtrip_km = sum(float(m.distance_km) for m in valid_maps)
                    parts = "+".join(_fmt_km(m.distance_km) for m in valid_maps)
                    map_calc_desc = f"지도 편도 {len(valid_maps)}건 합산({parts}) = 왕복 {_fmt_km(map_roundtrip_km)}"
                else:
                    # 복수 지도 중 왕복 표기가 있으면 첫 왕복거리 사용하되 확인 권장
                    rt_maps = [m for m in valid_maps if m.trip_type == "round_trip"]
                    if rt_maps:
                        map_roundtrip_km = float(rt_maps[0].distance_km)
                        map_calc_desc = f"지도 왕복 {_fmt_km(map_roundtrip_km)} (캡처 {len(valid_maps)}장)"
                    else:
                        map_roundtrip_km = sum(float(m.distance_km) for m in valid_maps[:2])
                        map_calc_desc = f"지도 {len(valid_maps)}건 합산(추정) = {_fmt_km(map_roundtrip_km)}"
                        map_ambiguous = True

            # '추천거리' 미확인 체크
            non_rec = [m for m in map_evidences if m.is_recommended_route is False]
            if non_rec:
                _add(
                    page=non_rec[0].page,
                    category="유류비",
                    title="네이버 지도 추천거리 여부",
                    short_label="추천거리 여부 확인필요",
                    claimed_text="네이버 지도 캡처 첨부됨",
                    rule_text="네이버 지도 '추천거리' 캡처 첨부 필수",
                    evidence_text="추천경로가 아닌 최단/다른 경로 캡처 가능성 — 육안 확인",
                    status="WARN",
                    bbox=non_rec[0].bbox,
                    priority=25,
                )
        elif fuel_items and policy.require_naver_map_capture:
            _add(
                page=f_page,
                category="유류비",
                title="네이버 지도 캡처 첨부",
                short_label="지도 캡처 미첨부",
                claimed_text=f"유류비 {_fmt_krw(claimed_fuel_total)} 청구",
                rule_text="네이버 지도 '추천거리' 캡처 첨부 필수",
                evidence_text="첨부 PDF에서 네이버 지도 거리 캡처를 찾지 못함",
                status="FAIL",
                bbox=f_bbox,
                search_terms=_short_terms_for_amount(claimed_fuel_total),
                priority=10,
            )

        # 본문 거리 추출 (복수 유류비면 합산, 단일이면 해당 행)
        body_roundtrip_km: Optional[float] = None
        if fuel_items:
            raw_dists = []
            for fi in fuel_items:
                if fi.distance_km is not None and fi.distance_km > 0:
                    if fi.distance_type == "one_way" and len(fuel_items) == 1:
                        raw_dists.append(float(fi.distance_km) * 2.0)
                    else:
                        raw_dists.append(float(fi.distance_km))
            if raw_dists:
                body_roundtrip_km = sum(raw_dists)

        # 거리 대조: 본문 vs 지도 캡처 (예: 204 vs 208 -> FAIL)
        # 반드시 '교통비 금액 칸(f_bbox)'이 아니라 '거리 숫자 칸(distance_bbox)'을 사용!
        # distance_bbox가 없으면 None으로 넘겨 텍스트 스냅이 페이지 내 '204'를 직접 찾게 한다.
        dist_bbox = next((fi.distance_bbox for fi in fuel_items if fi.distance_bbox is not None), None)
        if body_roundtrip_km is not None and map_roundtrip_km is not None:
            dist_diff = abs(body_roundtrip_km - map_roundtrip_km)
            dist_terms = [
                f"{int(round(body_roundtrip_km))}km",
                str(int(round(body_roundtrip_km))),
            ]
            if dist_diff > policy.distance_tolerance_km + 1e-6:
                _add(
                    page=f_page,
                    category="유류비",
                    title="본문 거리 vs 지도 거리 대조",
                    short_label=f"본문 {_fmt_km(body_roundtrip_km)} ≠ 지도 왕복 {_fmt_km(map_roundtrip_km)}",
                    claimed_text=f"본문 왕복 {_fmt_km(body_roundtrip_km)}",
                    rule_text=f"본문 거리 = 네이버 지도 추천거리 왕복 (허용오차 ±{_fmt_km(policy.distance_tolerance_km)})",
                    evidence_text=f"{map_calc_desc} (차이 {_fmt_km(dist_diff)})",
                    status="FAIL",
                    bbox=dist_bbox,
                    search_terms=dist_terms,
                    linked_annotations=map_links,
                    detail_note=(
                        f"본문 거리({_fmt_km(body_roundtrip_km)})와 지도 왕복거리({_fmt_km(map_roundtrip_km)})가 "
                        f"{_fmt_km(dist_diff)} 차이납니다."
                        + (" 편도/왕복 표기를 육안 확인하세요." if map_ambiguous else "")
                    ),
                    priority=7,
                )
            else:
                _add(
                    page=f_page,
                    category="유류비",
                    title="본문 거리 vs 지도 거리 대조",
                    short_label=f"거리 {_fmt_km(body_roundtrip_km)} 지도 일치",
                    claimed_text=f"본문 왕복 {_fmt_km(body_roundtrip_km)}",
                    rule_text="본문 거리 = 네이버 지도 추천거리 왕복",
                    evidence_text=map_calc_desc + (" (편도/왕복 해석 육안확인)" if map_ambiguous else " 일치"),
                    status="WARN" if map_ambiguous else "PASS",
                    bbox=dist_bbox,
                    search_terms=dist_terms,
                    linked_annotations=map_links,
                    priority=60 if not map_ambiguous else 30,
                )

        # 유류비 금액 및 최소거리(60km) 검증
        effective_km = map_roundtrip_km if map_roundtrip_km is not None else body_roundtrip_km
        body_expected_amt = (
            int(round(body_roundtrip_km * policy.fuel_rate_per_km))
            if body_roundtrip_km is not None
            else None
        )
        map_expected_amt = (
            int(round(effective_km * policy.fuel_rate_per_km))
            if effective_km is not None
            else None
        )

        # 동승 중복 청구가 있는 경우 자차 1대 기준 검증
        if effective_km is not None and fuel_items:
            if effective_km < policy.fuel_min_roundtrip_km:
                verified_by_cat["fuel"] = 0
                _add(
                    page=f_page,
                    category="유류비",
                    title="유류비 최소 왕복거리(60km) 기준",
                    short_label=f"왕복 {_fmt_km(effective_km)} < 최소 {_fmt_km(policy.fuel_min_roundtrip_km)}",
                    claimed_text=f"유류비 {_fmt_krw(claimed_fuel_total)} ({_fmt_km(effective_km)})",
                    rule_text=f"왕복 {_fmt_km(policy.fuel_min_roundtrip_km)} 이상에 한해 지급",
                    evidence_text="최소 거리 미달로 유류비 지급 대상 아님",
                    status="FAIL",
                    bbox=f_bbox,
                    search_terms=_short_terms_for_amount(claimed_fuel_total),
                    linked_annotations=map_links,
                    claimed_amount=claimed_fuel_total,
                    verified_amount=0,
                    priority=8,
                )
            else:
                amt_diff = abs(claimed_fuel_total - (map_expected_amt or 0))
                verified_by_cat["fuel"] = map_expected_amt or 0
                breakdown["fuel"] = {
                    "body_roundtrip_km": body_roundtrip_km,
                    "map_roundtrip_km": map_roundtrip_km,
                    "rate_per_km": policy.fuel_rate_per_km,
                    "body_expected_amount": body_expected_amt,
                    "map_expected_amount": map_expected_amt,
                    "claimed_amount": claimed_fuel_total,
                    "diff": claimed_fuel_total - (map_expected_amt or 0),
                }
                if amt_diff > policy.amount_tolerance_krw:
                    extra_hint = ""
                    if body_expected_amt is not None and abs(claimed_fuel_total - body_expected_amt) <= policy.amount_tolerance_krw and map_roundtrip_km is not None:
                        extra_hint = (
                            f" (본문 {_fmt_km(body_roundtrip_km)}×{policy.fuel_rate_per_km}원={_fmt_krw(body_expected_amt)}로 계산됨 → "
                            f"지도 왕복 {_fmt_km(map_roundtrip_km)} 기준 {_fmt_krw(map_expected_amt)} 적용 필요)"
                        )
                    _add(
                        page=f_page,
                        category="유류비",
                        title="유류비 단가·금액 계산",
                        short_label=f"유류비 {_fmt_krw(claimed_fuel_total)} ≠ {_fmt_krw(map_expected_amt)}",
                        claimed_text=f"{_fmt_krw(claimed_fuel_total)}",
                        rule_text=f"왕복거리 × {policy.fuel_rate_per_km:,}원/km ({policy.effective_date_note})",
                        evidence_text=(
                            f"기준 {_fmt_km(effective_km)} × {policy.fuel_rate_per_km:,}원 = "
                            f"{_fmt_krw(map_expected_amt)} (차액 {_fmt_krw(claimed_fuel_total - (map_expected_amt or 0))}){extra_hint}"
                        ),
                        status="FAIL",
                        bbox=f_bbox,
                        search_terms=_short_terms_for_amount(claimed_fuel_total),
                        linked_annotations=map_links,
                        claimed_amount=claimed_fuel_total,
                        verified_amount=map_expected_amt,
                        priority=9,
                    )
                else:
                    _add(
                        page=f_page,
                        category="유류비",
                        title="유류비 단가·금액 계산",
                        short_label=f"유류비 {_fmt_krw(claimed_fuel_total)} 일치",
                        claimed_text=f"{_fmt_krw(claimed_fuel_total)}",
                        rule_text=f"왕복 {_fmt_km(policy.fuel_min_roundtrip_km)}↑ · {policy.fuel_rate_per_km:,}원/km",
                        evidence_text=f"{_fmt_km(effective_km)} × {policy.fuel_rate_per_km:,}원 = {_fmt_krw(map_expected_amt)} 일치",
                        status="PASS",
                        bbox=f_bbox,
                        search_terms=_short_terms_for_amount(claimed_fuel_total),
                        linked_annotations=map_links,
                        claimed_amount=claimed_fuel_total,
                        verified_amount=map_expected_amt,
                        priority=62,
                    )
        elif fuel_items:
            # 거리 미기재/지도 미첨부로 금액만 있는 경우
            verified_by_cat["fuel"] = 0 if policy.require_naver_map_capture and not map_evidences else claimed_fuel_total
            _add(
                page=f_page,
                category="유류비",
                title="유류비 거리 검증 불가",
                short_label="유류비 거리 산출 근거 확인",
                claimed_text=f"유류비 {_fmt_krw(claimed_fuel_total)}",
                rule_text=f"왕복거리 × {policy.fuel_rate_per_km:,}원/km (최소 {_fmt_km(policy.fuel_min_roundtrip_km)})",
                evidence_text="거리 정보 부족으로 자동 계산 불가 — 수기 확인 필요",
                status="WARN",
                bbox=f_bbox,
                search_terms=_short_terms_for_amount(claimed_fuel_total),
                priority=20,
            )

        # 참고: 자차 유류 영수증이 별도로 붙어 있으면 정보성 안내
        if fuel_evidences and fuel_items:
            fuel_ev_sum = _sum_amounts([e.amount or 0 for e in fuel_evidences])
            breakdown.setdefault("fuel", {})["fuel_receipt_sum"] = fuel_ev_sum

    # =====================================================================
    # 1-C) 통행료 (하이패스 등 다건 합산 대조)
    # =====================================================================
    toll_items = [i for i in expense_items if i.category == "hipass_toll"]
    toll_evidences = [e for e in evidence_items if e.evidence_type == "hipass_toll"]
    if toll_items or toll_evidences:
        claimed_toll = _sum_amounts([i.amount or 0 for i in toll_items])
        ev_toll_sum = _sum_amounts([e.amount or 0 for e in toll_evidences])
        claimed_by_cat["hipass_toll"] = claimed_toll
        t_page = toll_items[0].page if toll_items else toll_evidences[0].page
        t_bbox = toll_items[0].bbox if toll_items else toll_evidences[0].bbox
        toll_links = [
            LinkedAnnotation(
                page=e.page,
                sub_label=f"통행료 {_fmt_krw(e.amount)}" if e.amount is not None else "통행료 영수증",
                bbox=e.bbox,
                search_terms=_short_terms_for_amount(e.amount),
            )
            for e in toll_evidences
        ]
        breakdown["hipass_toll"] = {
            "claimed_amount": claimed_toll,
            "evidence_count": len(toll_evidences),
            "evidence_amounts": [e.amount for e in toll_evidences],
            "evidence_sum": ev_toll_sum,
            "diff": claimed_toll - ev_toll_sum,
        }

        if not toll_evidences and claimed_toll > 0:
            verified_by_cat["hipass_toll"] = 0
            _add(
                page=t_page,
                category="통행료",
                title="통행료 영수증 대조",
                short_label=f"통행료 {_fmt_krw(claimed_toll)} 증빙 누락",
                claimed_text=f"통행료 {_fmt_krw(claimed_toll)}",
                rule_text="실비 지급 (하이패스/통행료 영수증 첨부 필수)",
                evidence_text="첨부된 통행료 영수증 0건",
                status="FAIL",
                bbox=t_bbox,
                search_terms=_short_terms_for_amount(claimed_toll),
                claimed_amount=claimed_toll,
                verified_amount=0,
                priority=11,
            )
        elif abs(claimed_toll - ev_toll_sum) <= policy.amount_tolerance_krw:
            verified_by_cat["hipass_toll"] = ev_toll_sum
            parts = " + ".join(f"{e.amount:,}" for e in toll_evidences if e.amount is not None)
            _add(
                page=t_page,
                category="통행료",
                title="통행료 영수증 합산 대조",
                short_label=f"통행료 {len(toll_evidences)}건 합계 {_fmt_krw(ev_toll_sum)} 일치",
                claimed_text=f"본문 통행료 {_fmt_krw(claimed_toll)}",
                rule_text="실비 지급 (영수증 합계 = 본문 청구액)",
                evidence_text=f"영수증 {len(toll_evidences)}건 ({parts} = {_fmt_krw(ev_toll_sum)}) 일치",
                status="PASS",
                bbox=t_bbox,
                search_terms=_short_terms_for_amount(claimed_toll),
                linked_annotations=toll_links,
                claimed_amount=claimed_toll,
                verified_amount=ev_toll_sum,
                priority=65,
            )
        else:
            verified_by_cat["hipass_toll"] = ev_toll_sum
            parts = " + ".join(f"{e.amount:,}" for e in toll_evidences if e.amount is not None)
            _add(
                page=t_page,
                category="통행료",
                title="통행료 영수증 합산 대조",
                short_label=f"통행료 {_fmt_krw(claimed_toll)} ≠ 영수증 {_fmt_krw(ev_toll_sum)}",
                claimed_text=f"본문 통행료 {_fmt_krw(claimed_toll)}",
                rule_text="실비 지급 (영수증 합계 = 본문 청구액)",
                evidence_text=f"영수증 {len(toll_evidences)}건 합계 {_fmt_krw(ev_toll_sum)} ({parts}) — 차액 {_fmt_krw(claimed_toll - ev_toll_sum)}",
                status="FAIL",
                bbox=t_bbox,
                search_terms=_short_terms_for_amount(claimed_toll),
                linked_annotations=toll_links,
                claimed_amount=claimed_toll,
                verified_amount=ev_toll_sum,
                priority=11,
            )

    # =====================================================================
    # 1-D) 주차료 검증
    # =====================================================================
    park_items = [i for i in expense_items if i.category == "parking"]
    park_evidences = [e for e in evidence_items if e.evidence_type == "parking"]
    if park_items or park_evidences:
        claimed_park = _sum_amounts([i.amount or 0 for i in park_items])
        ev_park_sum = _sum_amounts([e.amount or 0 for e in park_evidences])
        claimed_by_cat["parking"] = claimed_park
        p_page = park_items[0].page if park_items else park_evidences[0].page
        p_bbox = park_items[0].bbox if park_items else park_evidences[0].bbox
        park_links = [
            LinkedAnnotation(
                page=e.page,
                sub_label=f"주차료 {_fmt_krw(e.amount)}" if e.amount is not None else "주차 영수증",
                bbox=e.bbox,
                search_terms=_short_terms_for_amount(e.amount),
            )
            for e in park_evidences
        ]
        if claimed_park > 0 and not park_evidences and policy.require_parking_receipt:
            verified_by_cat["parking"] = 0
            _add(
                page=p_page,
                category="주차료",
                title="주차료 영수증 첨부",
                short_label=f"주차료 {_fmt_krw(claimed_park)} 영수증 누락",
                claimed_text=f"주차료 {_fmt_krw(claimed_park)}",
                rule_text="출장지 발생 주차료 영수증 첨부 필수",
                evidence_text="주차 영수증 미첨부",
                status="FAIL",
                bbox=p_bbox,
                search_terms=_short_terms_for_amount(claimed_park),
                claimed_amount=claimed_park,
                verified_amount=0,
                priority=12,
            )
        elif abs(claimed_park - ev_park_sum) <= policy.amount_tolerance_krw:
            verified_by_cat["parking"] = ev_park_sum
            _add(
                page=p_page,
                category="주차료",
                title="주차료 영수증 대조",
                short_label=f"주차료 {_fmt_krw(claimed_park)} 일치",
                claimed_text=f"주차료 {_fmt_krw(claimed_park)}",
                rule_text="출장지 주차 실비 (영수증 일치 필수)",
                evidence_text=f"영수증 {len(park_evidences)}건 합계 {_fmt_krw(ev_park_sum)} 일치",
                status="PASS",
                bbox=p_bbox,
                search_terms=_short_terms_for_amount(claimed_park),
                linked_annotations=park_links,
                claimed_amount=claimed_park,
                verified_amount=ev_park_sum,
                priority=68,
            )
        else:
            verified_by_cat["parking"] = ev_park_sum
            _add(
                page=p_page,
                category="주차료",
                title="주차료 영수증 대조",
                short_label=f"주차료 {_fmt_krw(claimed_park)} ≠ {_fmt_krw(ev_park_sum)}",
                claimed_text=f"주차료 {_fmt_krw(claimed_park)}",
                rule_text="출장지 주차 실비 (영수증 일치 필수)",
                evidence_text=f"영수증 {len(park_evidences)}건 합계 {_fmt_krw(ev_park_sum)} (차액 {_fmt_krw(claimed_park - ev_park_sum)})",
                status="FAIL",
                bbox=p_bbox,
                search_terms=_short_terms_for_amount(claimed_park),
                linked_annotations=park_links,
                claimed_amount=claimed_park,
                verified_amount=ev_park_sum,
                priority=12,
            )

    # =====================================================================
    # 1-E) 철도 (KTX/SRT) 검증
    # =====================================================================
    rail_items = [i for i in expense_items if i.category == "ktx_rail"]
    rail_evidences = [e for e in evidence_items if e.evidence_type == "ktx_rail"]
    if rail_items or rail_evidences:
        claimed_rail = _sum_amounts([i.amount or 0 for i in rail_items])
        ev_rail_sum = _sum_amounts([e.amount or 0 for e in rail_evidences])
        claimed_by_cat["ktx_rail"] = claimed_rail
        r_page = rail_items[0].page if rail_items else rail_evidences[0].page
        r_bbox = rail_items[0].bbox if rail_items else rail_evidences[0].bbox
        rail_links = [
            LinkedAnnotation(
                page=e.page,
                sub_label=f"승차권 {_fmt_krw(e.amount)}" if e.amount is not None else "철도 영수증",
                bbox=e.bbox,
                search_terms=_short_terms_for_amount(e.amount)
                + ([e.origin] if e.origin else [])
                + ([e.destination] if e.destination else []),
            )
            for e in rail_evidences
        ]
        breakdown["ktx_rail"] = {
            "claimed_amount": claimed_rail,
            "evidence_count": len(rail_evidences),
            "evidence_amounts": [e.amount for e in rail_evidences],
            "evidence_sum": ev_rail_sum,
        }

        # (1) 금액 일치
        if claimed_rail > 0 and not rail_evidences:
            verified_by_cat["ktx_rail"] = 0
            _add(
                page=r_page,
                category="철도(KTX)",
                title="철도 승차권 영수증 대조",
                short_label=f"KTX {_fmt_krw(claimed_rail)} 영수증 누락",
                claimed_text=f"철도 {_fmt_krw(claimed_rail)}",
                rule_text="KTX 일반실 기준 실비 지원 (영수증 필수)",
                evidence_text="첨부된 철도 승차권 영수증 0건",
                status="FAIL",
                bbox=r_bbox,
                search_terms=_short_terms_for_amount(claimed_rail),
                claimed_amount=claimed_rail,
                verified_amount=0,
                priority=10,
            )
        elif abs(claimed_rail - ev_rail_sum) <= policy.amount_tolerance_krw:
            verified_by_cat["ktx_rail"] = ev_rail_sum
            # 본문 표에 합계(33,400) 대신 개별 영수증 금액(16,700)으로 줄바꿈 기재된 경우도 정확히 스냅
            rail_terms = _short_terms_for_amount(claimed_rail)
            for re_ev in rail_evidences:
                for tm in _short_terms_for_amount(re_ev.amount):
                    if tm not in rail_terms:
                        rail_terms.append(tm)
            _add(
                page=r_page,
                category="철도(KTX)",
                title="철도 승차권 합계 대조",
                short_label=f"KTX {len(rail_evidences)}건 {_fmt_krw(ev_rail_sum)} 일치",
                claimed_text=f"철도 {_fmt_krw(claimed_rail)}",
                rule_text="KTX 일반실 기준 실비 지원",
                evidence_text=f"영수증 {len(rail_evidences)}건 합계 {_fmt_krw(ev_rail_sum)} 일치",
                status="PASS",
                bbox=r_bbox,
                search_terms=rail_terms,
                linked_annotations=rail_links,
                claimed_amount=claimed_rail,
                verified_amount=ev_rail_sum,
                priority=64,
            )
        else:
            verified_by_cat["ktx_rail"] = ev_rail_sum
            _add(
                page=r_page,
                category="철도(KTX)",
                title="철도 승차권 합계 대조",
                short_label=f"KTX {_fmt_krw(claimed_rail)} ≠ 영수증 {_fmt_krw(ev_rail_sum)}",
                claimed_text=f"철도 {_fmt_krw(claimed_rail)}",
                rule_text="KTX 일반실 기준 실비 지원",
                evidence_text=f"영수증 {len(rail_evidences)}건 합계 {_fmt_krw(ev_rail_sum)} (차액 {_fmt_krw(claimed_rail - ev_rail_sum)})",
                status="FAIL",
                bbox=r_bbox,
                search_terms=_short_terms_for_amount(claimed_rail),
                linked_annotations=rail_links,
                claimed_amount=claimed_rail,
                verified_amount=ev_rail_sum,
                priority=10,
            )

        # (2) 특실 이용 여부 확인
        first_class = [
            e for e in rail_evidences if e.seat_class and "특실" in e.seat_class
        ] + [i for i in rail_items if i.seat_class and "특실" in i.seat_class]
        if first_class:
            fc = first_class[0]
            _add(
                page=fc.page,
                category="철도(KTX)",
                title="철도 좌석등급(특실) 확인",
                short_label="KTX 특실 이용 - 일반실 차액 확인",
                claimed_text="좌석등급: 특실",
                rule_text="KTX 일반실 기준 실비 지원 (특실 차액 본인부담 확인)",
                evidence_text="특실 기재 확인 — 일반실 운임 대비 차액 공제 여부 검토 필요",
                status="WARN",
                bbox=fc.bbox,
                search_terms=["특실"],
                priority=20,
            )

        # (3) 출발지/도착지 구간 대조 (예: 본문 대구 vs KTX 김천구미 -> WARN)
        body_origin = (rail_items[0].origin if rail_items and rail_items[0].origin else basic.origin)
        body_dest = (rail_items[0].destination if rail_items and rail_items[0].destination else basic.destination)
        for re_ev in rail_evidences:
            mismatches = []
            # 왕복이므로 출발/도착이 뒤바뀐 경우는 정상으로 허용
            route_matches_fwd = _places_match(body_origin, re_ev.origin) and _places_match(body_dest, re_ev.destination)
            route_matches_rev = _places_match(body_origin, re_ev.destination) and _places_match(body_dest, re_ev.origin)
            if not (route_matches_fwd or route_matches_rev):
                # 왕복 방향을 고려해 본문 출발/도착지 중 어느 쪽과도 일치하지 않는 역만 불일치로 표시
                if body_origin and re_ev.origin and not _places_match(body_origin, re_ev.origin) and not _places_match(body_dest, re_ev.origin):
                    mismatches.append(f"본문({body_origin}) vs KTX 출발역({re_ev.origin})")
                if body_dest and re_ev.destination and not _places_match(body_dest, re_ev.destination) and not _places_match(body_origin, re_ev.destination):
                    # 복귀편(예: 울산 → 김천구미)인 경우 도착역이 본문 출발지와 다른 것임을 명확히 표기
                    mismatches.append(f"본문({body_origin or body_dest}) vs KTX 도착역({re_ev.destination})")
                if mismatches:
                    _add(
                        page=re_ev.page,
                        category="철도(KTX)",
                        title="출장지 vs 승차권 구간 대조",
                        short_label=mismatches[0],
                        claimed_text=f"본문: {body_origin or '-'} → {body_dest or '-'}",
                        rule_text="본문 출장 구간과 승차권 출발/도착역 정합성 확인",
                        evidence_text=f"KTX: {re_ev.origin or '-'} → {re_ev.destination or '-'} ({', '.join(mismatches)})",
                        status="WARN",
                        bbox=re_ev.bbox,
                        search_terms=[t for t in [re_ev.origin, re_ev.destination] if t],
                        priority=21,
                    )

        # (4) 인원 대비 매수 체크 (편도 기준 최대 2 * 허용인원)
        max_rail_people = max(1, total_people - est_cars) if (has_car and est_cars < total_people) else total_people
        total_ticket_units = sum(max(1, e.ticket_count or 1) for e in rail_evidences)
        if total_ticket_units > 2 * max_rail_people:
            _add(
                page=r_page,
                category="철도(KTX)",
                title="철도 승차권 매수 초과 확인",
                short_label=f"승차권 {total_ticket_units}매 > 허용 {2 * max_rail_people}매",
                claimed_text=f"철도 영수증 {len(rail_evidences)}건 (총 {total_ticket_units}인·편도분)",
                rule_text=f"왕복 기준 최대 {max_rail_people}명 × 2매 = {2 * max_rail_people}매 이내 ({scenario})",
                evidence_text="출장인원(자차 제외 대중교통 인원) 대비 승차권 매수 초과 의심",
                status="FAIL",
                bbox=r_bbox,
                linked_annotations=rail_links,
                priority=13,
            )

    # =====================================================================
    # 1-F) 항공 검증
    # =====================================================================
    flight_items = [i for i in expense_items if i.category == "flight"]
    flight_evidences = [e for e in evidence_items if e.evidence_type == "flight"]
    if flight_items or flight_evidences:
        claimed_flight = _sum_amounts([i.amount or 0 for i in flight_items])
        ev_flight_sum = _sum_amounts([e.amount or 0 for e in flight_evidences])
        claimed_by_cat["flight"] = claimed_flight
        verified_by_cat["flight"] = ev_flight_sum if flight_evidences else 0
        fl_page = flight_items[0].page if flight_items else flight_evidences[0].page
        fl_bbox = flight_items[0].bbox if flight_items else flight_evidences[0].bbox
        _add(
            page=fl_page,
            category="항공",
            title="항공료 KTX 일반실 한도 확인",
            short_label=f"항공료 {_fmt_krw(claimed_flight)} 한도 육안확인",
            claimed_text=f"항공 {_fmt_krw(claimed_flight)} / 영수증 {_fmt_krw(ev_flight_sum)}",
            rule_text="출장지 기준 KTX 일반실 금액 한도 지원 (차액 본인부담)",
            evidence_text="동일 구간 KTX 일반실 기준 운임과 비교하여 초과액 본인부담 확인 필요",
            status="WARN" if flight_evidences else "FAIL",
            bbox=fl_bbox,
            search_terms=_short_terms_for_amount(claimed_flight),
            claimed_amount=claimed_flight,
            verified_amount=ev_flight_sum if flight_evidences else 0,
            priority=24,
        )

    # =====================================================================
    # 1-G) 버스/지하철 검증
    # =====================================================================
    bus_items = [i for i in expense_items if i.category == "bus_subway"]
    bus_evidences = [e for e in evidence_items if e.evidence_type == "bus_subway"]
    if bus_items or bus_evidences:
        claimed_bus = _sum_amounts([i.amount or 0 for i in bus_items])
        ev_bus_sum = _sum_amounts([e.amount or 0 for e in bus_evidences])
        claimed_by_cat["bus_subway"] = claimed_bus
        b_page = bus_items[0].page if bus_items else bus_evidences[0].page
        b_bbox = bus_items[0].bbox if bus_items else bus_evidences[0].bbox
        bus_links = [
            LinkedAnnotation(
                page=e.page,
                sub_label=f"버스/지하철 {_fmt_krw(e.amount)}" if e.amount is not None else "대중교통 영수증",
                bbox=e.bbox,
                search_terms=_short_terms_for_amount(e.amount),
            )
            for e in bus_evidences
        ]
        if claimed_bus > 0 and not bus_evidences:
            verified_by_cat["bus_subway"] = 0
            _add(
                page=b_page,
                category="버스/지하철",
                title="버스/지하철 영수증 대조",
                short_label=f"대중교통 {_fmt_krw(claimed_bus)} 증빙 누락",
                claimed_text=f"버스/지하철 {_fmt_krw(claimed_bus)}",
                rule_text="실비 지원 (영수증 첨부)",
                evidence_text="대중교통 영수증 미첨부",
                status="WARN",
                bbox=b_bbox,
                claimed_amount=claimed_bus,
                verified_amount=0,
                priority=26,
            )
        elif abs(claimed_bus - ev_bus_sum) <= policy.amount_tolerance_krw:
            verified_by_cat["bus_subway"] = ev_bus_sum
            _add(
                page=b_page,
                category="버스/지하철",
                title="버스/지하철 영수증 대조",
                short_label=f"버스/지하철 {_fmt_krw(ev_bus_sum)} 일치",
                claimed_text=f"버스/지하철 {_fmt_krw(claimed_bus)}",
                rule_text="실비 지원",
                evidence_text=f"영수증 {len(bus_evidences)}건 합계 {_fmt_krw(ev_bus_sum)} 일치",
                status="PASS",
                bbox=b_bbox,
                linked_annotations=bus_links,
                claimed_amount=claimed_bus,
                verified_amount=ev_bus_sum,
                priority=69,
            )
        else:
            verified_by_cat["bus_subway"] = ev_bus_sum
            _add(
                page=b_page,
                category="버스/지하철",
                title="버스/지하철 영수증 대조",
                short_label=f"버스/지하철 {_fmt_krw(claimed_bus)} ≠ {_fmt_krw(ev_bus_sum)}",
                claimed_text=f"버스/지하철 {_fmt_krw(claimed_bus)}",
                rule_text="실비 지원 (영수증 합계 일치)",
                evidence_text=f"영수증 {len(bus_evidences)}건 합계 {_fmt_krw(ev_bus_sum)} (차액 {_fmt_krw(claimed_bus - ev_bus_sum)})",
                status="FAIL",
                bbox=b_bbox,
                linked_annotations=bus_links,
                claimed_amount=claimed_bus,
                verified_amount=ev_bus_sum,
                priority=14,
            )

    # 다인 출장 이동수단 조합 안내 항목
    if total_people >= 2 or (has_car and has_transit):
        tm_page, tm_bbox = _first_bbox_for_field(basic, "transport_modes", "basic_info_block")
        scenario_rule = {
            "혼합 이동 (자차+대중교통)": "자차 1대분(유류+통행+주차) + 대중교통 이용 인원분 실비 인정",
            "자차 동승 (1대 이동)": "자차 1대분(유류+통행+주차)만 인정 (인원수 중복 청구 불가)",
            "전원 대중교통": f"영수증 매수가 총 인원({total_people}명) 왕복 범위 이내인지 확인",
        }.get(scenario, f"인원({total_people}명) 이내 차량 대수/영수증 매수 확인")
        tm_terms = [t for t in [basic.transport_modes_raw] if t and len(t.strip()) >= 2]
        _add(
            page=tm_page,
            category="이동조합",
            title="다인 출장 교통수단 조합",
            short_label=f"{scenario} ({total_people}명)",
            claimed_text=f"교통수단: {basic.transport_modes_raw or scenario}",
            rule_text=scenario_rule,
            evidence_text=f"총 {total_people}명 / 분류: {scenario}",
            status="PASS" if scenario != "미확인" else "WARN",
            bbox=tm_bbox,
            search_terms=tm_terms,
            priority=55,
        )

    # =====================================================================
    # 2) 식비 검증 (출장일수 × 총 인원(N명) × 9,000원)
    # =====================================================================
    meal_items = [i for i in expense_items if i.category == "meal"]
    meal_evidences = [e for e in evidence_items if e.evidence_type == "meal"]
    meal_limit = trip_days * total_people * policy.meal_per_person_per_day
    claimed_meal = _sum_amounts([i.amount or 0 for i in meal_items])
    ev_meal_sum = _sum_amounts([e.amount or 0 for e in meal_evidences])
    detail_meal_sum = _sum_amounts([d.amount or 0 for d in meal_details])

    breakdown["meal"] = {
        "trip_days": trip_days,
        "total_people": total_people,
        "unit_limit": policy.meal_per_person_per_day,
        "formula": f"{trip_days}일 × {total_people}명 × {policy.meal_per_person_per_day:,}원",
        "limit": meal_limit,
        "claimed": claimed_meal,
        "evidence_sum": ev_meal_sum,
        "detail_sum": detail_meal_sum,
    }

    if meal_items or meal_evidences or meal_details:
        claimed_by_cat["meal"] = claimed_meal
        m_page = meal_items[0].page if meal_items else (meal_evidences[0].page if meal_evidences else meal_details[0].page)
        m_bbox = meal_items[0].bbox if meal_items else (meal_evidences[0].bbox if meal_evidences else meal_details[0].bbox)
        meal_links = [
            LinkedAnnotation(
                page=e.page,
                sub_label=f"식비 {_fmt_krw(e.amount)}" if e.amount is not None else "식비 영수증",
                bbox=e.bbox,
                search_terms=_short_terms_for_amount(e.amount),
            )
            for e in meal_evidences
        ]
        # 한도 체크
        effective_meal_claim = claimed_meal if claimed_meal > 0 else max(ev_meal_sum, detail_meal_sum)
        if effective_meal_claim > meal_limit + policy.amount_tolerance_krw:
            verified_by_cat["meal"] = meal_limit
            _add(
                page=m_page,
                category="식비",
                title="식비 한도 검증",
                short_label=f"식비 {_fmt_krw(effective_meal_claim)} > 한도 {_fmt_krw(meal_limit)}",
                claimed_text=f"식비 {_fmt_krw(effective_meal_claim)}",
                rule_text=f"{trip_days}일 × {total_people}명 × {policy.meal_per_person_per_day:,}원 = {_fmt_krw(meal_limit)}",
                evidence_text=f"한도 초과 {_fmt_krw(effective_meal_claim - meal_limit)} (영수증 {len(meal_evidences)}건 {_fmt_krw(ev_meal_sum)})",
                status="FAIL",
                bbox=m_bbox,
                search_terms=_short_terms_for_amount(effective_meal_claim),
                linked_annotations=meal_links,
                claimed_amount=effective_meal_claim,
                verified_amount=meal_limit,
                priority=8,
            )
        else:
            verified_by_cat["meal"] = min(effective_meal_claim, ev_meal_sum) if meal_evidences else effective_meal_claim
            ev_mismatch = meal_evidences and abs(claimed_meal - ev_meal_sum) > policy.amount_tolerance_krw and claimed_meal > 0
            if ev_mismatch:
                _add(
                    page=m_page,
                    category="식비",
                    title="식비 한도 및 영수증 대조",
                    short_label=f"식비 {_fmt_krw(claimed_meal)} ≠ 영수증 {_fmt_krw(ev_meal_sum)}",
                    claimed_text=f"본문 식비 {_fmt_krw(claimed_meal)}",
                    rule_text=f"한도 {_fmt_krw(meal_limit)} ({trip_days}일×{total_people}명×{policy.meal_per_person_per_day:,}원)",
                    evidence_text=f"한도 이내이나 영수증 {len(meal_evidences)}건 합계({_fmt_krw(ev_meal_sum)}) 불일치",
                    status="FAIL",
                    bbox=m_bbox,
                    search_terms=_short_terms_for_amount(claimed_meal),
                    linked_annotations=meal_links,
                    claimed_amount=claimed_meal,
                    verified_amount=min(ev_meal_sum, meal_limit),
                    priority=13,
                )
            elif claimed_meal > 0 and not meal_evidences:
                verified_by_cat["meal"] = 0
                _add(
                    page=m_page,
                    category="식비",
                    title="식비 영수증 첨부",
                    short_label=f"식비 {_fmt_krw(claimed_meal)} 영수증 누락",
                    claimed_text=f"식비 {_fmt_krw(claimed_meal)}",
                    rule_text=f"한도 {_fmt_krw(meal_limit)} 이내 실비 (영수증 첨부)",
                    evidence_text="식비 영수증 미첨부",
                    status="FAIL",
                    bbox=m_bbox,
                    claimed_amount=claimed_meal,
                    verified_amount=0,
                    priority=13,
                )
            else:
                _add(
                    page=m_page,
                    category="식비",
                    title="식비 한도 및 영수증 대조",
                    short_label=f"식비 {_fmt_krw(effective_meal_claim)} ≤ {_fmt_krw(meal_limit)}",
                    claimed_text=f"식비 {_fmt_krw(effective_meal_claim)}",
                    rule_text=f"{trip_days}일 × {total_people}명 × {policy.meal_per_person_per_day:,}원 = {_fmt_krw(meal_limit)}",
                    evidence_text=f"영수증 {len(meal_evidences)}건 합계 {_fmt_krw(ev_meal_sum)} 일치 · 한도 이내",
                    status="PASS",
                    bbox=m_bbox,
                    search_terms=_short_terms_for_amount(effective_meal_claim),
                    linked_annotations=meal_links,
                    claimed_amount=effective_meal_claim,
                    verified_amount=verified_by_cat["meal"],
                    priority=66,
                )

        # 하단 식대발생 상세내역 기재 체크
        if claimed_meal > 0:
            if not meal_details:
                _add(
                    page=m_page,
                    category="식비상세",
                    title="식대발생 상세내역 기재",
                    short_label="식대 상세내역 미기재 확인",
                    claimed_text=f"식비 {_fmt_krw(claimed_meal)} 청구",
                    rule_text="하단 식대발생 상세내역(인원/사용자) 기재 확인",
                    evidence_text="하단 식대발생 상세내역 표 미기재 또는 미인식",
                    status="WARN",
                    bbox=m_bbox,
                    priority=28,
                )
            else:
                missing_users = [d for d in meal_details if not (d.users_raw or "").strip() and not d.headcount]
                if missing_users:
                    _add(
                        page=missing_users[0].page,
                        category="식비상세",
                        title="식대발생 상세내역 인원/사용자",
                        short_label="식대 사용자·인원 누락",
                        claimed_text=f"상세내역 {len(meal_details)}건 중 {len(missing_users)}건 인원/사용자 누락",
                        rule_text="식대발생 상세내역 인원 또는 사용자 기재 필수",
                        evidence_text=f"상세내역 합계 {_fmt_krw(detail_meal_sum)} vs 본문 {_fmt_krw(claimed_meal)}",
                        status="WARN",
                        bbox=missing_users[0].bbox,
                        priority=29,
                    )
                elif abs(detail_meal_sum - claimed_meal) > policy.amount_tolerance_krw and detail_meal_sum > 0:
                    _add(
                        page=meal_details[0].page,
                        category="식비상세",
                        title="식대발생 상세내역 합계",
                        short_label=f"식대상세 {_fmt_krw(detail_meal_sum)} ≠ {_fmt_krw(claimed_meal)}",
                        claimed_text=f"상세내역 합계 {_fmt_krw(detail_meal_sum)}",
                        rule_text="상세내역 합계 = 본문 식비 청구액",
                        evidence_text=f"차액 {_fmt_krw(detail_meal_sum - claimed_meal)}",
                        status="FAIL",
                        bbox=meal_details[0].bbox,
                        priority=16,
                    )

    # =====================================================================
    # 3) 숙박료 검증 (숙박일수(박) × 총 인원(N명) × 60,000원)
    # =====================================================================
    lodging_items = [i for i in expense_items if i.category == "lodging"]
    lodging_evidences = [e for e in evidence_items if e.evidence_type == "lodging"]
    lodging_limit = nights * total_people * policy.lodging_per_person_per_night
    claimed_lodging = _sum_amounts([i.amount or 0 for i in lodging_items])
    ev_lodging_sum = _sum_amounts([e.amount or 0 for e in lodging_evidences])

    breakdown["lodging"] = {
        "nights": nights,
        "total_people": total_people,
        "unit_limit": policy.lodging_per_person_per_night,
        "formula": f"{total_people}명 × {nights}박 × {policy.lodging_per_person_per_night:,}원",
        "limit": lodging_limit,
        "claimed": claimed_lodging,
        "evidence_sum": ev_lodging_sum,
        "room_counts": [e.room_count for e in lodging_evidences if e.room_count is not None],
    }

    if lodging_items or lodging_evidences:
        claimed_by_cat["lodging"] = claimed_lodging
        l_page = lodging_items[0].page if lodging_items else lodging_evidences[0].page
        l_bbox = lodging_items[0].bbox if lodging_items else lodging_evidences[0].bbox
        lodging_links = [
            LinkedAnnotation(
                page=e.page,
                sub_label=f"숙박 {_fmt_krw(e.amount)}" if e.amount is not None else "숙박 영수증",
                bbox=e.bbox,
                search_terms=_short_terms_for_amount(e.amount),
            )
            for e in lodging_evidences
        ]
        room_note = ""
        rooms = [e.room_count for e in lodging_evidences if e.room_count is not None]
        if rooms:
            room_note = f" / 객실 {sum(rooms)}실 (인원 {total_people}명 대비 적정성 확인)"
        elif total_people >= 2:
            room_note = f" / 인원 {total_people}명 대비 객실 수 육안확인"

        formula_str = f"{total_people}명 × {nights}박 × {policy.lodging_per_person_per_night:,}원 = {_fmt_krw(lodging_limit)}"

        if nights == 0 and claimed_lodging > 0:
            verified_by_cat["lodging"] = 0
            _add(
                page=l_page,
                category="숙박료",
                title="숙박료 출장일수 적정성",
                short_label="당일 출장 숙박료 청구 불가",
                claimed_text=f"숙박료 {_fmt_krw(claimed_lodging)}",
                rule_text=formula_str,
                evidence_text="당일(0박) 출장에서 숙박료 청구 확인",
                status="FAIL",
                bbox=l_bbox,
                linked_annotations=lodging_links,
                claimed_amount=claimed_lodging,
                verified_amount=0,
                priority=7,
            )
        elif claimed_lodging > lodging_limit + policy.amount_tolerance_krw:
            verified_by_cat["lodging"] = lodging_limit
            _add(
                page=l_page,
                category="숙박료",
                title="숙박료 한도 검증",
                short_label=f"숙박 {_fmt_krw(claimed_lodging)} > 한도 {_fmt_krw(lodging_limit)}",
                claimed_text=f"숙박료 {_fmt_krw(claimed_lodging)}",
                rule_text=formula_str,
                evidence_text=f"한도 초과 {_fmt_krw(claimed_lodging - lodging_limit)} (영수증 {_fmt_krw(ev_lodging_sum)}){room_note}",
                status="FAIL",
                bbox=l_bbox,
                search_terms=_short_terms_for_amount(claimed_lodging),
                linked_annotations=lodging_links,
                claimed_amount=claimed_lodging,
                verified_amount=lodging_limit,
                priority=8,
            )
        elif claimed_lodging > 0 and not lodging_evidences:
            verified_by_cat["lodging"] = 0
            _add(
                page=l_page,
                category="숙박료",
                title="숙박료 영수증 첨부",
                short_label=f"숙박 {_fmt_krw(claimed_lodging)} 영수증 누락",
                claimed_text=f"숙박료 {_fmt_krw(claimed_lodging)}",
                rule_text=formula_str,
                evidence_text="숙박 영수증 미첨부",
                status="FAIL",
                bbox=l_bbox,
                claimed_amount=claimed_lodging,
                verified_amount=0,
                priority=13,
            )
        elif lodging_evidences and abs(claimed_lodging - ev_lodging_sum) > policy.amount_tolerance_krw:
            verified_by_cat["lodging"] = min(ev_lodging_sum, lodging_limit)
            _add(
                page=l_page,
                category="숙박료",
                title="숙박료 영수증 대조",
                short_label=f"숙박 {_fmt_krw(claimed_lodging)} ≠ {_fmt_krw(ev_lodging_sum)}",
                claimed_text=f"숙박료 {_fmt_krw(claimed_lodging)}",
                rule_text=formula_str,
                evidence_text=f"영수증 합계 {_fmt_krw(ev_lodging_sum)} 불일치{room_note}",
                status="FAIL",
                bbox=l_bbox,
                linked_annotations=lodging_links,
                claimed_amount=claimed_lodging,
                verified_amount=min(ev_lodging_sum, lodging_limit),
                priority=14,
            )
        else:
            verified_by_cat["lodging"] = min(claimed_lodging, ev_lodging_sum) if lodging_evidences else claimed_lodging
            _add(
                page=l_page,
                category="숙박료",
                title="숙박료 한도 및 영수증 대조",
                short_label=f"숙박 {_fmt_krw(claimed_lodging)} ≤ {_fmt_krw(lodging_limit)}",
                claimed_text=f"숙박료 {_fmt_krw(claimed_lodging)}",
                rule_text=formula_str,
                evidence_text=f"영수증 {_fmt_krw(ev_lodging_sum)} 일치 · 한도 이내{room_note}",
                status="WARN" if (total_people >= 2 and not rooms) else "PASS",
                bbox=l_bbox,
                search_terms=_short_terms_for_amount(claimed_lodging),
                linked_annotations=lodging_links,
                claimed_amount=claimed_lodging,
                verified_amount=verified_by_cat["lodging"],
                priority=35 if (total_people >= 2 and not rooms) else 67,
            )

    # 기타 비용 처리
    other_items = [i for i in expense_items if i.category == "other" and not _is_taxi_item(i)]
    if other_items:
        other_sum = _sum_amounts([i.amount or 0 for i in other_items])
        claimed_by_cat["other"] = other_sum
        verified_by_cat["other"] = other_sum
        _add(
            page=other_items[0].page,
            category="기타비용",
            title="기타 비용 적정성 확인",
            short_label=f"기타 {_fmt_krw(other_sum)} 육안확인",
            claimed_text=f"기타 {len(other_items)}건 합계 {_fmt_krw(other_sum)}",
            rule_text="지급기준 외 기타 비용은 별도 증빙 및 적정성 검토",
            evidence_text=", ".join(i.description or "기타" for i in other_items[:3]),
            status="WARN",
            bbox=other_items[0].bbox,
            claimed_amount=other_sum,
            verified_amount=other_sum,
            priority=38,
        )

    # =====================================================================
    # 4-2) 산술 검증 (본문 행 합계 / 소계 / 총합계 재계산)
    # =====================================================================
    computed_line_sum = _sum_amounts([i.amount or 0 for i in expense_items])
    grand_stated = extracted.summary_totals.grand_total_stated
    tot_page = extracted.summary_totals.page or 1
    tot_bbox = extracted.summary_totals.bbox

    # 개별 행의 단가×수량 체크 (유류비는 별도 검증하므로 제외)
    for item in expense_items:
        if (
            item.category not in ("fuel",)
            and item.quantity is not None
            and item.unit_price is not None
            and item.amount is not None
            and item.quantity > 0
            and item.unit_price > 0
        ):
            expected_row = int(round(item.quantity * item.unit_price))
            if abs(expected_row - item.amount) > policy.amount_tolerance_krw:
                _add(
                    page=item.page,
                    category="산술검증",
                    title="행 금액(수량×단가) 오류",
                    short_label=f"행 계산 {_fmt_krw(item.amount)} ≠ {_fmt_krw(expected_row)}",
                    claimed_text=f"{item.description or item.category}: {_fmt_krw(item.amount)}",
                    rule_text="수량 × 단가 = 행 청구액",
                    evidence_text=f"{item.quantity:g} × {item.unit_price:,}원 = {_fmt_krw(expected_row)}",
                    status="FAIL",
                    bbox=item.bbox,
                    search_terms=_short_terms_for_amount(item.amount),
                    priority=15,
                )

    if grand_stated is not None:
        breakdown["arithmetic"] = {
            "computed_line_sum": computed_line_sum,
            "grand_total_stated": grand_stated,
            "diff": grand_stated - computed_line_sum,
        }
        if abs(grand_stated - computed_line_sum) > policy.amount_tolerance_krw:
            _add(
                page=tot_page,
                category="산술검증",
                title="본문 총합계 산술 검증",
                short_label=f"총합계 {_fmt_krw(grand_stated)} ≠ 합산 {_fmt_krw(computed_line_sum)}",
                claimed_text=f"기재 총합계 {_fmt_krw(grand_stated)}",
                rule_text="본문 여비내역 전체 행 합계 = 총합계",
                evidence_text=f"개별 행 합산 {_fmt_krw(computed_line_sum)} (차액 {_fmt_krw(grand_stated - computed_line_sum)})",
                status="FAIL",
                bbox=tot_bbox,
                search_terms=_short_terms_for_amount(grand_stated),
                priority=14,
            )
        else:
            _add(
                page=tot_page,
                category="산술검증",
                title="본문 총합계 산술 검증",
                short_label=f"총합계 {_fmt_krw(grand_stated)} 산술 일치",
                claimed_text=f"기재 총합계 {_fmt_krw(grand_stated)}",
                rule_text="본문 여비내역 전체 행 합계 = 총합계",
                evidence_text=f"행 {len(expense_items)}건 합산 {_fmt_krw(computed_line_sum)} 일치",
                status="PASS",
                bbox=tot_bbox,
                search_terms=_short_terms_for_amount(grand_stated),
                priority=72,
            )

    # =====================================================================
    # 4-3) 영수증 흐림/판독불가 & 출장 기간 일자 일치 여부 크로스체크
    # =====================================================================
    for ev in evidence_items:
        ev_label_type = {
            "naver_map": "네이버지도",
            "hipass_toll": "하이패스",
            "parking": "주차",
            "ktx_rail": "KTX",
            "flight": "항공",
            "bus_subway": "버스/지하철",
            "taxi": "택시",
            "fuel": "유류",
            "meal": "식비",
            "lodging": "숙박",
            "other": "영수증",
        }.get(ev.evidence_type, "증빙")

        if ev.is_blurry_or_unreadable:
            reason = ev.blurry_reason or "인쇄 흐림·저화질"
            _add(
                page=ev.page,
                category="증빙판독",
                title=f"{ev_label_type} 영수증 판독 확인",
                short_label=f"{ev_label_type} 인쇄 흐림 - 육안확인",
                claimed_text=f"p.{ev.page} {ev_label_type} ({_fmt_krw(ev.amount)})",
                rule_text="증빙 일자·금액·상호 육안 식별 가능해야 함",
                evidence_text=f"{reason} — 담당자 원본 일자/금액 직접 확인 필요",
                status="WARN",
                bbox=ev.bbox,
                search_terms=_short_terms_for_amount(ev.amount),
                priority=19,
            )

        ev_date = _parse_date(ev.usage_date)
        if ev_date and start_date and end_date and ev.evidence_type != "naver_map":
            if ev_date < start_date or ev_date > end_date:
                # KTX/항공 사전예매·숙박 결제일은 출발일 이전 30일 이내일 수 있으므로 WARN, 그 외는 FAIL
                is_prebookable = ev.evidence_type in ("ktx_rail", "flight", "lodging") and ev_date < start_date
                _add(
                    page=ev.page,
                    category="일자대조",
                    title=f"{ev_label_type} 사용일자 기간 외",
                    short_label=f"{ev_label_type} 일자({ev.usage_date}) 기간 외",
                    claimed_text=f"증빙일자: {ev.usage_date} ({_fmt_krw(ev.amount)})",
                    rule_text=f"출장기간 {start_date.isoformat()} ~ {end_date.isoformat()} 내 발생",
                    evidence_text=(
                        "사전예매/결제 가능 항목 — 실제 탑승/이용일 육안 확인 필요"
                        if is_prebookable
                        else "출장기간 외부에서 발생한 영수증 의심"
                    ),
                    status="WARN" if is_prebookable else "FAIL",
                    bbox=ev.bbox,
                    search_terms=[ev.usage_date] if ev.usage_date else [],
                    priority=23 if is_prebookable else 11,
                )

    # =====================================================================
    # 종합 금액 & 판정 산출 + 태그 번호(#1, #2...) 부여
    # =====================================================================
    total_claimed = grand_stated if grand_stated is not None else computed_line_sum
    if total_claimed == 0 and claimed_by_cat:
        total_claimed = sum(claimed_by_cat.values())

    total_verified = sum(verified_by_cat.values())

    breakdown["totals"] = {
        "claimed_by_category": claimed_by_cat,
        "verified_by_category": verified_by_cat,
        "total_claimed": total_claimed,
        "total_verified": total_verified,
        "difference": total_claimed - total_verified,
    }

    # 읽기 좋은 순서(페이지 오름차순, 동일 페이지 내 우선순위 오름차순)로 정렬 후 #1..#N 부여
    findings.sort(key=lambda f: (f.page, f.priority, f.category))
    for idx, f in enumerate(findings, start=1):
        f.tag_id = f"#{idx}"

    pass_count = sum(1 for f in findings if f.status == "PASS")
    warn_count = sum(1 for f in findings if f.status == "WARN")
    fail_count = sum(1 for f in findings if f.status == "FAIL")

    overall_status: OverallVerdict
    if fail_count > 0:
        overall_status = "보완·반려권고"
    elif warn_count > 0:
        overall_status = "확인필요"
    else:
        overall_status = "적합"

    # 담당자 크로스체크 포인트 (FAIL -> WARN 우선순위 정리)
    cross_check_points: List[str] = []
    priority_items = sorted(
        [f for f in findings if f.status in ("FAIL", "WARN")],
        key=lambda f: (0 if f.status == "FAIL" else 1, f.priority, f.page),
    )
    for pf in priority_items:
        prefix = "[필수 보완]" if pf.status == "FAIL" else "[육안 확인]"
        cross_check_points.append(
            f"{prefix} {pf.tag_id} (p.{pf.page}) {pf.title}: {pf.short_label} — {pf.evidence_text}"
        )

    if not cross_check_points:
        cross_check_points.append("모든 항목이 사내 출장비 지급기준 및 첨부 백데이터와 일치합니다.")

    return ValidationResult(
        total_people=total_people,
        unique_names=unique_names,
        trip_days=trip_days,
        nights=nights,
        transport_scenario=scenario,
        total_claimed=int(total_claimed),
        total_verified=int(total_verified),
        overall_status=overall_status,
        pass_count=pass_count,
        warn_count=warn_count,
        fail_count=fail_count,
        findings=findings,
        cross_check_points=cross_check_points,
        basic_info=basic,
        calculation_breakdown=breakdown,
        policy_snapshot=policy.to_dict(),
    )
