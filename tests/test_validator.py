from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import PolicyConfig, find_korean_font, normalize_person_name, parse_people_names
from models import (
    BasicInfo,
    EvidenceItem,
    ExpenseLineItem,
    ExtractedReport,
    MealDetailEntry,
    SummaryTotals,
)
from validator import validate_report


class TestNameParsing(unittest.TestCase):
    def test_basic_pair(self):
        names = parse_people_names("김총무", "박인사")
        self.assertEqual(names, ["김총무", "박인사"])

    def test_self_deduplication_with_titles(self):
        names = parse_people_names("도현록", "팀장 배정원, 과장 도현록")
        self.assertEqual(names, ["도현록", "배정원"])

    def test_parenthetical_and_suffix_titles(self):
        names = parse_people_names("김영희 과장", "홍길동(팀장) / 박철수님, 김영희")
        self.assertEqual(names, ["김영희", "홍길동", "박철수"])

    def test_none_companion(self):
        self.assertEqual(parse_people_names("이순신", "없음"), ["이순신"])
        self.assertEqual(normalize_person_name("해당없음"), "")


class TestValidatorRules(unittest.TestCase):
    def setUp(self):
        self.policy = PolicyConfig()

    def test_mixed_trip_204_vs_208_missing_time_hipass4_ktx_mismatch(self):
        ext = ExtractedReport(
            page_count=3,
            basic_info=BasicInfo(
                doc_no="HR-2026-0415",
                department="경영지원팀",
                position="과장",
                applicant_name="도현록",
                companions_raw="팀장 배정원, 과장 도현록",
                companion_names=["배정원", "도현록"],
                trip_start_date="2026-04-14",
                trip_end_date="2026-04-15",
                trip_start_time=None,
                trip_end_time=None,
                origin="대구",
                destination="서울",
                transport_modes_raw="자차 + KTX",
                trip_purpose="계약 협의",
                trip_result="완료",
            ),
            expense_items=[
                ExpenseLineItem(page=1, category="fuel", distance_km=204, distance_type="round_trip", amount=38760, vehicle_or_person="도현록"),
                ExpenseLineItem(page=1, category="hipass_toll", amount=13900, vehicle_or_person="도현록"),
                ExpenseLineItem(page=1, category="ktx_rail", origin="대구", destination="서울", seat_class="일반실", amount=87000, vehicle_or_person="배정원"),
                ExpenseLineItem(page=1, category="meal", amount=28000),
                ExpenseLineItem(page=1, category="lodging", amount=110000),
            ],
            meal_detail_entries=[
                MealDetailEntry(page=1, usage_date="2026-04-14", merchant="한밭식당", headcount=2, users_raw="도현록, 배정원", amount=15000),
                MealDetailEntry(page=1, usage_date="2026-04-15", merchant="서울국밥", headcount=2, users_raw="도현록, 배정원", amount=13000),
            ],
            summary_totals=SummaryTotals(page=1, grand_total_stated=277660),
            evidence_items=[
                EvidenceItem(page=2, evidence_type="naver_map", distance_km=104, trip_type="one_way", is_recommended_route=True),
                EvidenceItem(page=2, evidence_type="ktx_rail", usage_date="2026-04-14", origin="김천구미", destination="서울", seat_class="일반실", ticket_count=1, amount=43500),
                EvidenceItem(page=2, evidence_type="ktx_rail", usage_date="2026-04-15", origin="서울", destination="김천구미", seat_class="일반실", ticket_count=1, amount=43500),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-04-14", amount=3400),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-04-14", amount=3500),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-04-15", amount=3400),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-04-15", amount=3600),
                EvidenceItem(page=3, evidence_type="meal", usage_date="2026-04-14", amount=15000),
                EvidenceItem(page=3, evidence_type="meal", usage_date="2026-04-15", amount=13000, is_blurry_or_unreadable=True),
                EvidenceItem(page=3, evidence_type="lodging", usage_date="2026-04-14", room_count=1, night_count=1, amount=110000),
            ],
        )
        res = validate_report(ext, self.policy)
        self.assertEqual(res.total_people, 2)
        self.assertEqual(res.unique_names, ["도현록", "배정원"])
        self.assertEqual(res.trip_days, 2)
        self.assertEqual(res.nights, 1)
        self.assertEqual(res.transport_scenario, "혼합 이동 (자차+대중교통)")
        self.assertEqual(res.overall_status, "보완·반려권고")

        by_title = {f.title: f for f in res.findings}
        self.assertEqual(by_title["출장 출발/도착시각"].status, "WARN")
        self.assertEqual(by_title["본문 거리 vs 지도 거리 대조"].status, "FAIL")
        self.assertIn("204km", by_title["본문 거리 vs 지도 거리 대조"].short_label)
        self.assertIn("208km", by_title["본문 거리 vs 지도 거리 대조"].short_label)
        self.assertEqual(by_title["유류비 단가·금액 계산"].status, "FAIL")
        self.assertEqual(by_title["유류비 단가·금액 계산"].verified_amount, 39520)
        self.assertEqual(by_title["통행료 영수증 합산 대조"].status, "PASS")
        self.assertIn("13,900원", by_title["통행료 영수증 합산 대조"].short_label)
        self.assertEqual(len(by_title["통행료 영수증 합산 대조"].linked_annotations), 4)
        self.assertEqual(by_title["식비 한도 및 영수증 대조"].status, "PASS")
        self.assertEqual(by_title["숙박료 한도 및 영수증 대조"].status, "PASS")
        self.assertEqual(by_title["출장지 vs 승차권 구간 대조"].status, "WARN")
        self.assertIn("김천구미", by_title["출장지 vs 승차권 구간 대조"].short_label)
        self.assertEqual(by_title["식비 영수증 판독 확인"].status, "WARN")

    def test_taxi_and_under_60km_and_arithmetic_fail(self):
        ext = ExtractedReport(
            page_count=2,
            basic_info=BasicInfo(
                department="영업팀",
                position="대리",
                applicant_name="박영수",
                trip_start_date="2026-04-16",
                trip_end_date="2026-04-16",
                trip_start_time="09:00",
                trip_end_time="18:00",
                transport_modes_raw="자차, 택시",
                trip_purpose="미팅",
                trip_result="완료",
            ),
            expense_items=[
                ExpenseLineItem(page=1, category="fuel", distance_km=50, distance_type="round_trip", amount=9500),
                ExpenseLineItem(page=1, category="taxi", description="시내 택시", amount=12000),
                ExpenseLineItem(page=1, category="lodging", amount=60000),
            ],
            summary_totals=SummaryTotals(page=1, grand_total_stated=90000),
            evidence_items=[
                EvidenceItem(page=2, evidence_type="naver_map", distance_km=25, trip_type="one_way", is_recommended_route=True),
                EvidenceItem(page=2, evidence_type="taxi", usage_date="2026-04-16", amount=12000),
            ],
        )
        res = validate_report(ext, self.policy)
        self.assertEqual(res.overall_status, "보완·반려권고")
        statuses = {f.title: f.status for f in res.findings}
        self.assertEqual(statuses["택시비 지원 불가 위반"], "FAIL")
        self.assertEqual(statuses["유류비 최소 왕복거리(60km) 기준"], "FAIL")
        self.assertEqual(statuses["숙박료 출장일수 적정성"], "FAIL")
        self.assertEqual(statuses["본문 총합계 산술 검증"], "FAIL")

    def test_carpool_duplicate_fuel_and_meal_over_limit(self):
        ext = ExtractedReport(
            page_count=2,
            basic_info=BasicInfo(
                department="기획팀",
                position="과장",
                applicant_name="최민수",
                companions_raw="사원 정하나",
                trip_start_date="2026-04-14",
                trip_end_date="2026-04-14",
                trip_start_time="08:30",
                trip_end_time="19:00",
                transport_modes_raw="자차 동승",
                trip_purpose="현장점검",
                trip_result="점검완료",
            ),
            expense_items=[
                ExpenseLineItem(page=1, category="fuel", distance_km=100, distance_type="round_trip", amount=19000, vehicle_or_person="최민수"),
                ExpenseLineItem(page=1, category="fuel", distance_km=100, distance_type="round_trip", amount=19000, vehicle_or_person="정하나"),
                ExpenseLineItem(page=1, category="meal", amount=25000),
            ],
            evidence_items=[
                EvidenceItem(page=2, evidence_type="naver_map", distance_km=100, trip_type="round_trip", is_recommended_route=True),
                EvidenceItem(page=2, evidence_type="meal", usage_date="2026-04-14", amount=25000),
            ],
        )
        res = validate_report(ext, self.policy)
        titles = {f.title: f.status for f in res.findings}
        self.assertEqual(titles["자차 유류비 중복 청구 의심"], "FAIL")
        self.assertEqual(titles["식비 한도 검증"], "FAIL")
        self.assertEqual(res.calculation_breakdown["meal"]["limit"], 18000)

    def test_ktx_first_class_and_out_of_period_receipt(self):
        ext = ExtractedReport(
            page_count=2,
            basic_info=BasicInfo(
                department="개발팀",
                position="선임",
                applicant_name="김철수",
                trip_start_date="2026-04-14",
                trip_end_date="2026-04-15",
                trip_start_time="09:00",
                trip_end_time="18:00",
                origin="서울",
                destination="부산",
                transport_modes_raw="KTX",
                trip_purpose="세미나",
                trip_result="수료",
            ),
            expense_items=[
                ExpenseLineItem(page=1, category="ktx_rail", origin="서울", destination="부산", seat_class="특실", amount=83700),
                ExpenseLineItem(page=1, category="meal", amount=12000),
            ],
            evidence_items=[
                EvidenceItem(page=2, evidence_type="ktx_rail", usage_date="2026-04-14", origin="서울", destination="부산", seat_class="특실", ticket_count=1, amount=83700),
                EvidenceItem(page=2, evidence_type="meal", usage_date="2026-04-20", amount=12000),
            ],
        )
        res = validate_report(ext, self.policy)
        titles = {f.title: f.status for f in res.findings}
        self.assertEqual(titles["철도 좌석등급(특실) 확인"], "WARN")
        self.assertEqual(titles["식비 사용일자 기간 외"], "FAIL")

    def test_woobang_real_example_merged_column_split(self):
        """실제 2번 파일(안전보건팀-2026-211) 양식: 교통비(유류비) 한 칸에 16,700+16,700+39,520=72,920이 합쳐 추출된 경우."""
        ext = ExtractedReport(
            page_count=4,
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
                origin="대구",
                destination="울산역",
                transport_modes_raw="KTX,자차",
                trip_purpose="건설안전협의회 참석(CSMA)",
                trip_result="출장결과보고서 및 별도 결과보고",
            ),
            expense_items=[
                ExpenseLineItem(page=1, category="fuel", distance_km=204, distance_type="round_trip", amount=72920),
                ExpenseLineItem(page=1, category="hipass_toll", amount=13900),
            ],
            summary_totals=SummaryTotals(page=1, grand_total_stated=86820),
            evidence_items=[
                EvidenceItem(page=2, evidence_type="naver_map", distance_km=104, trip_type="one_way", is_recommended_route=True),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", amount=6800),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", amount=2500),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", amount=2900),
                EvidenceItem(page=3, evidence_type="hipass_toll", usage_date="2026-12-04", amount=1700),
                EvidenceItem(page=4, evidence_type="ktx_rail", usage_date="2026-12-04", origin="김천구미", destination="울산", seat_class="일반실", ticket_count=1, amount=16700),
                EvidenceItem(page=4, evidence_type="ktx_rail", usage_date="2026-12-04", origin="울산", destination="김천구미", seat_class="일반실", ticket_count=1, amount=16700),
            ],
        )
        res = validate_report(ext, self.policy)
        self.assertEqual(res.total_people, 2)
        self.assertEqual(res.unique_names, ["도현록", "배정원"])
        self.assertEqual(res.transport_scenario, "혼합 이동 (자차+대중교통)")
        self.assertEqual(res.total_claimed, 86820)
        self.assertEqual(res.total_verified, 86820)
        self.assertIn("template_column_split", res.calculation_breakdown)
        by_title = {f.title: f.status for f in res.findings}
        self.assertEqual(by_title["본문 거리 vs 지도 거리 대조"], "FAIL")
        self.assertEqual(by_title["유류비 단가·금액 계산"], "PASS")
        self.assertEqual(by_title["통행료 영수증 합산 대조"], "PASS")
        self.assertEqual(by_title["철도 승차권 합계 대조"], "PASS")
        self.assertEqual(by_title["출장 출발/도착시각"], "WARN")
        self.assertEqual(by_title["출장지 vs 승차권 구간 대조"], "WARN")
        self.assertEqual(by_title["본문 총합계 산술 검증"], "PASS")

    def test_policy_save_load_and_dynamic_revalidation(self):
        import tempfile
        from config import load_saved_policy, reset_saved_policy, save_policy

        with tempfile.TemporaryDirectory() as tmp:
            p_path = Path(tmp) / "policy_settings.json"
            custom = PolicyConfig(
                fuel_rate_per_km=210,
                fuel_min_roundtrip_km=50.0,
                meal_per_person_per_day=12000,
                lodging_per_person_per_night=80000,
                effective_date_note="2027.01.01 기준",
            )
            save_policy(custom, p_path)
            loaded = load_saved_policy(p_path)
            self.assertEqual(loaded.fuel_rate_per_km, 210)
            self.assertEqual(loaded.meal_per_person_per_day, 12000)
            self.assertEqual(loaded.lodging_per_person_per_night, 80000)
            self.assertEqual(loaded.effective_date_note, "2027.01.01 기준")

            # 변경된 식비(12,000원) 기준으로 2인 1일 20,000원은 한도(24,000원) 이내 PASS
            ext = ExtractedReport(
                page_count=2,
                basic_info=BasicInfo(
                    department="영업팀",
                    position="대리",
                    applicant_name="김민지",
                    companions_raw="박준호",
                    trip_start_date="2027-01-05",
                    trip_end_date="2027-01-05",
                    trip_start_time="09:00",
                    trip_end_time="18:00",
                    transport_modes_raw="KTX",
                    trip_purpose="미팅",
                    trip_result="완료",
                ),
                expense_items=[ExpenseLineItem(page=1, category="meal", amount=20000)],
                evidence_items=[EvidenceItem(page=2, evidence_type="meal", usage_date="2027-01-05", amount=20000)],
            )
            r_default = validate_report(ext, PolicyConfig())
            r_custom = validate_report(ext, loaded)
            self.assertEqual({f.title: f.status for f in r_default.findings}["식비 한도 검증"], "FAIL")
            self.assertEqual({f.title: f.status for f in r_custom.findings}["식비 한도 및 영수증 대조"], "PASS")

            reset_p = reset_saved_policy(p_path)
            self.assertEqual(reset_p.fuel_rate_per_km, 190)
            self.assertFalse(p_path.exists())

    def test_font_discovery(self):
        fp = find_korean_font(prefer_ttf_only=True)
        self.assertIsNotNone(fp.regular)


if __name__ == "__main__":
    unittest.main()
