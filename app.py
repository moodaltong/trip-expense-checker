from __future__ import annotations

import html
import json
import time
from dataclasses import dataclass
from typing import Dict, List

import streamlit as st

from config import (
    AVAILABLE_GEMINI_MODELS,
    DEFAULT_GEMINI_MODEL,
    OVERALL_STATUS_COLORS,
    POLICY_FILE_PATH,
    STATUS_BG_COLORS,
    STATUS_COLORS,
    PolicyConfig,
    find_korean_font,
    get_app_password,
    get_default_api_key,
    load_saved_policy,
    reset_saved_policy,
    save_policy,
)
from extractor import extract_with_gemini, render_pdf_pages
from models import ExtractedReport, ValidationResult
from pdf_annotator import (
    ANNOTATOR_VERSION,
    annotate_pdf,
    inspect_pdf_snap_debug,
    render_pdf_preview_images,
)
from report_generator import generate_summary_report_pdf, merge_report_into_pdf
from validator import validate_report

st.set_page_config(
    page_title="출장복명서 자동 점검기",
    page_icon="🧾",
    layout="wide",
    initial_sidebar_state="expanded",
)

# 커스텀 CSS (재무/경영지원 대시보드 톤)
st.markdown(
    """
    <style>
    .block-container { padding-top: 1.5rem; padding-bottom: 2rem; }
    .verdict-banner {
        border-radius: 10px;
        padding: 14px 18px;
        color: #FFFFFF;
        display: flex;
        align-items: center;
        justify-content: space-between;
        margin-bottom: 14px;
    }
    .verdict-title { font-size: 1.15rem; font-weight: 700; margin: 0; }
    .verdict-sub { font-size: 0.88rem; opacity: 0.94; margin-top: 3px; }
    .verdict-pill {
        background: rgba(255,255,255,0.22);
        border: 1px solid rgba(255,255,255,0.55);
        border-radius: 999px;
        padding: 6px 16px;
        font-size: 1.05rem;
        font-weight: 800;
        letter-spacing: 0.02em;
    }
    .stat-card {
        border-radius: 10px;
        padding: 12px 14px;
        border: 1px solid #E2E8F0;
        text-align: center;
        margin-bottom: 8px;
        color: #0F172A;
    }
    .stat-label { font-size: 0.78rem; color: #334155; font-weight: 700; }
    .stat-value { font-size: 1.5rem; font-weight: 800; margin-top: 2px; }
    .finding-table-wrap {
        width: 100%;
        overflow-x: auto;
        border-radius: 10px;
        border: 1px solid #CBD5E1;
        background-color: #FFFFFF;
    }
    .finding-table {
        width: 100%;
        min-width: 780px;
        table-layout: fixed;
        border-collapse: collapse;
        font-size: 0.85rem;
        background-color: #FFFFFF;
        color: #0F172A;
    }
    .finding-table th {
        background-color: #1E293B;
        color: #FFFFFF !important;
        padding: 10px 9px;
        text-align: left;
        border-bottom: 1px solid #CBD5E1;
        border-right: 1px solid #334155;
        font-weight: 700;
        white-space: nowrap;
    }
    .finding-table th:last-child { border-right: none; }
    .finding-table td {
        padding: 9px 9px;
        border-bottom: 1px solid #E2E8F0;
        border-right: 1px solid #E2E8F0;
        vertical-align: middle;
        line-height: 1.48;
        word-break: keep-all;
        overflow-wrap: break-word;
        background-color: #FFFFFF;
        color: #0F172A !important;
    }
    .finding-table td:last-child { border-right: none; }
    .finding-table tr:last-child td { border-bottom: none; }
    .finding-table tbody tr:nth-child(even) td {
        background-color: #F8FAFC;
        color: #0F172A !important;
    }
    .finding-table tbody tr:hover td {
        background-color: #EFF6FF;
    }
    .status-chip {
        display: inline-block;
        padding: 3px 10px;
        border-radius: 999px;
        font-size: 0.76rem;
        font-weight: 800;
        white-space: nowrap;
    }
    .cc-box {
        border-radius: 8px;
        padding: 13px 16px;
        font-size: 0.88rem;
        line-height: 1.65;
        margin-bottom: 14px;
        color: #0F172A !important;
    }
    .cc-box b { color: #0F172A !important; }
    </style>
    """,
    unsafe_allow_html=True,
)


@dataclass
class ProcessedFileResult:
    filename: str
    raw_pdf_bytes: bytes
    extracted: ExtractedReport
    validation: ValidationResult
    final_pdf_bytes: bytes
    preview_images: List[bytes]


def _run_validation_and_pdf(
    filename: str,
    raw_pdf_bytes: bytes,
    extracted: ExtractedReport,
    policy: PolicyConfig,
) -> ProcessedFileResult:
    """이미 추출된 데이터(extracted)로 규칙 검증 -> 마킹 PDF -> 요약 리포트 병합 수행."""
    validation = validate_report(extracted, policy)
    annotated_bytes = annotate_pdf(raw_pdf_bytes, validation.findings)
    report_bytes = generate_summary_report_pdf(validation, source_filename=filename)
    final_bytes = merge_report_into_pdf(annotated_bytes, report_bytes)
    previews = render_pdf_preview_images(final_bytes, dpi=140)
    return ProcessedFileResult(
        filename=filename,
        raw_pdf_bytes=raw_pdf_bytes,
        extracted=extracted,
        validation=validation,
        final_pdf_bytes=final_bytes,
        preview_images=previews,
    )


def _render_findings_table(validation: ValidationResult) -> None:
    rows_html: List[str] = []
    for f in validation.findings:
        color = STATUS_COLORS.get(f.status, "#334155")
        bg = STATUS_BG_COLORS.get(f.status, "#F1F5F9")
        page_txt = f"p.{f.page}"
        if f.linked_annotations:
            lpages = sorted({la.page for la in f.linked_annotations if la.page != f.page})
            if lpages:
                page_txt += f"<br><span style='font-size:0.74rem;color:#64748B;'>+{','.join(f'p.{p}' for p in lpages)}</span>"
        rows_html.append(
            f"<tr>"
            f"<td style='text-align:center;font-weight:800;color:{color} !important;white-space:nowrap;'>{html.escape(f.tag_id)}</td>"
            f"<td style='text-align:center;white-space:nowrap;color:#0F172A !important;'>{page_txt}</td>"
            f"<td><b style='color:#0F172A;'>{html.escape(f.category)}</b><br><span style='color:#475569;font-size:0.81rem;'>{html.escape(f.title)}</span></td>"
            f"<td style='color:#0F172A;'>{html.escape(f.claimed_text)}</td>"
            f"<td style='color:#334155;'>{html.escape(f.rule_text)}</td>"
            f"<td style='color:#0F172A;'>{html.escape(f.evidence_text)}</td>"
            f"<td style='text-align:center;white-space:nowrap;'>"
            f"<span class='status-chip' style='color:{color};background:{bg};border:1px solid {color};'>{html.escape(f.status)}</span>"
            f"</td>"
            f"</tr>"
        )
    table_html = (
        "<div class='finding-table-wrap'>"
        "<table class='finding-table'>"
        "<thead><tr>"
        "<th style='width:54px;text-align:center;'>태그</th>"
        "<th style='width:62px;text-align:center;'>페이지</th>"
        "<th style='width:16%;'>점검 항목</th>"
        "<th style='width:17%;'>청구/기재 내용</th>"
        "<th style='width:20%;'>적용 기준</th>"
        "<th style='width:31%;'>백데이터 대조 결과</th>"
        "<th style='width:76px;text-align:center;'>판정</th>"
        "</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        "</table>"
        "</div>"
    )
    st.markdown(table_html, unsafe_allow_html=True)


def _render_result_view(res: ProcessedFileResult, key_prefix: str) -> None:
    v = res.validation
    bi = v.basic_info
    verdict_color = OVERALL_STATUS_COLORS.get(v.overall_status, "#334155")
    diff_amt = v.total_claimed - v.total_verified

    # 종합 판정 배너
    st.markdown(
        f"""
        <div class="verdict-banner" style="background:{verdict_color};">
            <div>
                <p class="verdict-title">{html.escape(res.filename)} — {html.escape(bi.doc_no or '문서번호 미인식')}</p>
                <div class="verdict-sub">
                    기안자: {html.escape(bi.applicant_name or '-')} ({html.escape(bi.department or '-')}) &nbsp;|&nbsp;
                    동행자: {html.escape(bi.companions_raw or '없음')} &nbsp;|&nbsp;
                    <b>총 출장인원: {v.total_people}명 ({html.escape(', '.join(v.unique_names))})</b> &nbsp;|&nbsp;
                    {html.escape(v.transport_scenario)}
                </div>
            </div>
            <div class="verdict-pill">{html.escape(v.overall_status)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # 주요 금액/기간 지표
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("총 출장인원", f"{v.total_people}명", help=", ".join(v.unique_names))
    m2.metric("출장일수", f"{v.nights}박 {v.trip_days}일")
    m3.metric("총 청구금액", f"{v.total_claimed:,}원")
    m4.metric("검증 적정금액", f"{v.total_verified:,}원")
    m5.metric("차액 (청구-검증)", f"{diff_amt:,}원", delta=None if diff_amt == 0 else f"{-diff_amt:,}원 조정검토", delta_color="off" if diff_amt == 0 else "inverse")

    # 요약 카드 + 다운로드 버튼
    c_all, c_pass, c_warn, c_fail, c_dl = st.columns([1, 1, 1, 1, 1.8])
    with c_all:
        st.markdown(
            f"<div class='stat-card' style='background:#F8FAFC;'>"
            f"<div class='stat-label'>전체 점검 항목</div>"
            f"<div class='stat-value' style='color:#0F172A;'>{len(v.findings)}건</div></div>",
            unsafe_allow_html=True,
        )
    with c_pass:
        st.markdown(
            f"<div class='stat-card' style='background:{STATUS_BG_COLORS['PASS']};border-color:{STATUS_COLORS['PASS']};'>"
            f"<div class='stat-label'>PASS (적합)</div>"
            f"<div class='stat-value' style='color:{STATUS_COLORS['PASS']};'>{v.pass_count}건</div></div>",
            unsafe_allow_html=True,
        )
    with c_warn:
        st.markdown(
            f"<div class='stat-card' style='background:{STATUS_BG_COLORS['WARN']};border-color:{STATUS_COLORS['WARN']};'>"
            f"<div class='stat-label'>WARN (확인필요)</div>"
            f"<div class='stat-value' style='color:{STATUS_COLORS['WARN']};'>{v.warn_count}건</div></div>",
            unsafe_allow_html=True,
        )
    with c_fail:
        st.markdown(
            f"<div class='stat-card' style='background:{STATUS_BG_COLORS['FAIL']};border-color:{STATUS_COLORS['FAIL']};'>"
            f"<div class='stat-label'>FAIL (오류·위반)</div>"
            f"<div class='stat-value' style='color:{STATUS_COLORS['FAIL']};'>{v.fail_count}건</div></div>",
            unsafe_allow_html=True,
        )
    with c_dl:
        out_name = f"[점검완료]_{res.filename}"
        st.download_button(
            label="📥 마킹 완료 PDF 다운로드",
            data=res.final_pdf_bytes,
            file_name=out_name,
            mime="application/pdf",
            type="primary",
            use_container_width=True,
            key=f"dl_{key_prefix}",
        )
        st.caption(f"파일명: `{out_name}` (총 {len(res.preview_images)}p)")

    # 탭 구성: 점검표 / 마킹 PDF 미리보기 / 크로스체크 포인트
    sub_tab1, sub_tab2 = st.tabs(["📋 항목별 상세 점검표 & 체크 포인트", f"🖼️ 마킹된 PDF 미리보기 ({len(res.preview_images)}페이지)"])

    with sub_tab1:
        # 우선순위 크로스체크 포인트
        cc_border = STATUS_COLORS["FAIL"] if v.fail_count else (STATUS_COLORS["WARN"] if v.warn_count else STATUS_COLORS["PASS"])
        cc_bg = "#FEF2F2" if v.fail_count else ("#FFFBEB" if v.warn_count else "#F0FDF4")
        cc_items_html = "<br>".join(f"• {html.escape(pt)}" for pt in v.cross_check_points)
        st.markdown(
            f"<div class='cc-box' style='background:{cc_bg};border-left:5px solid {cc_border};'>"
            f"<b>담당자 크로스체크 포인트 (FAIL / WARN 우선순위)</b><br>{cc_items_html}</div>",
            unsafe_allow_html=True,
        )
        _render_findings_table(v)

    with sub_tab2:
        total_p = len(res.preview_images)
        if total_p == 0:
            st.warning("미리보기 이미지를 생성하지 못했습니다.")
        else:
            mode = st.radio(
                "보기 방식",
                options=["페이지 선택 보기", "전체 페이지 세로 보기"],
                horizontal=True,
                key=f"viewmode_{key_prefix}",
            )
            if mode == "페이지 선택 보기":
                labels = [
                    f"p.{i + 1} (점검 요약 리포트)" if i == total_p - 1 else f"p.{i + 1} (원본 마킹)"
                    for i in range(total_p)
                ]
                selected = st.selectbox(
                    "페이지 이동",
                    options=list(range(total_p)),
                    format_func=lambda idx: labels[idx],
                    index=0,
                    key=f"pagesel_{key_prefix}",
                )
                st.image(res.preview_images[selected], caption=labels[selected], use_container_width=True)
            else:
                for i, img_bytes in enumerate(res.preview_images):
                    cap = f"p.{i + 1} — 점검 결과 요약 리포트" if i == total_p - 1 else f"p.{i + 1} — 원본 마킹 페이지"
                    st.image(img_bytes, caption=cap, use_container_width=True)

    # 디버그(추출 데이터 보기) 토글
    with st.expander("🛠️ 디버그 (추출 데이터 보기)", expanded=False):
        font_info = find_korean_font(prefer_ttf_only=True)
        st.caption(
            f"엔진 버전: `{ANNOTATOR_VERSION}`  |  "
            f"한글 폰트(리포트): `{font_info.source_name}`  |  "
            f"추출 페이지 수: {res.extracted.page_count}  |  "
            f"영수증/지도 건수: {len(res.extracted.evidence_items)}"
        )
        dt1, dt2, dt3, dt4 = st.tabs(["AI 추출 JSON", "좌표 스냅 진단", "결정론적 계산 근거 JSON", "적용 기준 스냅샷"])
        with dt1:
            extracted_json = json.dumps(res.extracted.model_dump(), ensure_ascii=False, indent=2)
            st.download_button(
                "추출 JSON 다운로드",
                data=extracted_json.encode("utf-8"),
                file_name=f"{res.filename}_extracted.json",
                mime="application/json",
                key=f"json_dl_{key_prefix}",
            )
            st.code(extracted_json, language="json")
        with dt2:
            st.json(inspect_pdf_snap_debug(res.raw_pdf_bytes, v.findings))
        with dt3:
            st.json(v.calculation_breakdown)
        with dt4:
            st.json(v.policy_snapshot)


def _apply_policy_to_session(p: PolicyConfig) -> None:
    if p.gemini_model in AVAILABLE_GEMINI_MODELS:
        st.session_state["cfg_model_choice"] = p.gemini_model
        st.session_state["cfg_model_custom"] = p.gemini_model
    else:
        st.session_state["cfg_model_choice"] = "직접 입력"
        st.session_state["cfg_model_custom"] = p.gemini_model or DEFAULT_GEMINI_MODEL
    st.session_state["cfg_eff_note"] = p.effective_date_note
    st.session_state["cfg_fuel_rate"] = int(p.fuel_rate_per_km)
    st.session_state["cfg_fuel_min_km"] = float(p.fuel_min_roundtrip_km)
    st.session_state["cfg_meal_limit"] = int(p.meal_per_person_per_day)
    st.session_state["cfg_lodging_limit"] = int(p.lodging_per_person_per_night)
    st.session_state["cfg_dist_tol"] = float(p.distance_tolerance_km)
    st.session_state["cfg_amt_tol"] = int(p.amount_tolerance_krw)
    st.session_state["cfg_allow_taxi"] = bool(p.allow_taxi)
    st.session_state["cfg_req_time"] = bool(p.require_departure_arrival_time)
    st.session_state["cfg_req_map"] = bool(p.require_naver_map_capture)
    st.session_state["cfg_req_park"] = bool(p.require_parking_receipt)


def _check_password_gate() -> bool:
    """APP_PASSWORD가 설정된 경우에만 간단한 비밀번호 로그인 화면을 표시한다."""
    required_pw = get_app_password()
    if not required_pw:
        return True
    if st.session_state.get("auth_ok"):
        return True

    st.title("🔒 출장복명서 자동 점검기")
    st.caption("사내 공유용 웹 앱입니다. 담당자에게 안내받은 접속 비밀번호를 입력해 주세요.")
    entered = st.text_input("접속 비밀번호", type="password")
    if st.button("입장하기", type="primary"):
        if entered == required_pw:
            st.session_state["auth_ok"] = True
            st.rerun()
        else:
            st.error("비밀번호가 올바르지 않습니다.")
    return False


def main() -> None:
    if not _check_password_gate():
        st.stop()

    if "results" not in st.session_state:
        st.session_state["results"] = {}  # type: Dict[str, ProcessedFileResult]
    if "cfg_initialized" not in st.session_state:
        _apply_policy_to_session(load_saved_policy())
        st.session_state["cfg_initialized"] = True

    # ---------- 좌측 사이드바 ----------
    with st.sidebar:
        st.title("⚙️ 점검 설정")

        default_server_key = get_default_api_key()
        if default_server_key:
            st.success("🔑 서버 Gemini API Key 연결됨")
            user_override_key = st.text_input(
                "개인 API Key로 덮어쓰기 (선택)",
                value="",
                type="password",
                help="비워두면 서버에 설정된 공용 API Key를 사용합니다.",
            )
            api_key = user_override_key.strip() or default_server_key
        else:
            api_key = st.text_input(
                "Gemini API Key",
                value="",
                type="password",
                help="Google AI Studio(aistudio.google.com)에서 발급받은 키를 입력하거나 .env / Secrets에 설정하세요.",
            )

        model_options = list(AVAILABLE_GEMINI_MODELS) + ["직접 입력"]
        model_choice = st.selectbox(
            "Gemini 모델",
            options=model_options,
            key="cfg_model_choice",
            help="속도 권장: gemini-3.8-flash (약 10~25초) / 초고속: gemini-3.5-flash-lite  |  주의: gemini-4-hydrogen·carbon 등 추론 모델은 수 분 소요될 수 있습니다.",
        )
        if model_choice in ("gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"):
            st.caption("⏱️ 추론 모델 선택됨 — 2단계 추출이 2~5분 걸릴 수 있습니다. 빠른 점검은 `gemini-3.8-flash` 권장!")
        if model_choice == "직접 입력":
            model_name = st.text_input(
                "모델 ID 직접 입력",
                key="cfg_model_custom",
                help="예: gemini-3.8-flash, gemini-4-hydrogen",
            ).strip() or DEFAULT_GEMINI_MODEL
        else:
            model_name = model_choice

        st.divider()
        st.subheader("📏 사내 출장비 지급기준")
        if POLICY_FILE_PATH.is_file():
            st.caption("💾 저장된 사용자 기준(`policy_settings.json`) 적용 중")
        else:
            st.caption("기본 기준(`2026.04.13 기준`) 적용 중 — 자유롭게 수정·저장 가능")

        eff_note = st.text_input(
            "기준 시행일 메모",
            key="cfg_eff_note",
            help="요약 리포트 PDF 상단 및 유류비 기준 문구에 그대로 표기됩니다. 예: 2027.01.01 기준",
        )
        fuel_rate = st.number_input(
            "유류비 단가 (원/km)", min_value=50, max_value=2000, step=10, key="cfg_fuel_rate"
        )
        fuel_min_km = st.number_input(
            "유류비 최소 왕복거리 (km)", min_value=0.0, max_value=500.0, step=5.0, key="cfg_fuel_min_km"
        )
        meal_limit = st.number_input(
            "식비 한도 (원/인·일)", min_value=1000, max_value=200000, step=1000, key="cfg_meal_limit"
        )
        lodging_limit = st.number_input(
            "숙박료 한도 (원/인·박)", min_value=10000, max_value=1000000, step=5000, key="cfg_lodging_limit"
        )

        with st.expander("세부 허용 오차 및 체크 옵션"):
            dist_tol = st.number_input("거리 허용 오차 (km)", min_value=0.0, max_value=50.0, step=0.5, key="cfg_dist_tol")
            amt_tol = st.number_input("금액 허용 오차 (원)", min_value=0, max_value=10000, step=10, key="cfg_amt_tol")
            allow_taxi = st.checkbox("택시비 지원 허용 (기본: 불가)", key="cfg_allow_taxi")
            req_time = st.checkbox("출발/도착시각 필수 확인", key="cfg_req_time")
            req_map = st.checkbox("네이버 지도 캡처 필수 확인", key="cfg_req_map")
            req_park = st.checkbox("주차 영수증 필수 확인", key="cfg_req_park")

        policy = PolicyConfig(
            fuel_rate_per_km=int(fuel_rate),
            fuel_min_roundtrip_km=float(fuel_min_km),
            meal_per_person_per_day=int(meal_limit),
            lodging_per_person_per_night=int(lodging_limit),
            distance_tolerance_km=float(dist_tol),
            amount_tolerance_krw=int(amt_tol),
            allow_taxi=bool(allow_taxi),
            require_departure_arrival_time=bool(req_time),
            require_naver_map_capture=bool(req_map),
            require_parking_receipt=bool(req_park),
            gemini_model=model_name,
            effective_date_note=(eff_note or "사내 기준").strip(),
        )

        pcol1, pcol2 = st.columns(2)
        with pcol1:
            if st.button("💾 기준 저장", use_container_width=True, help="재실행 후에도 유지되도록 로컬 파일에 저장"):
                save_policy(policy)
                st.success("현재 기준 저장 완료!")
        with pcol2:
            if st.button("↩️ 기본값 복원", use_container_width=True, help="2026.04.13 기본 기준으로 되돌립니다"):
                defaults = reset_saved_policy()
                _apply_policy_to_session(defaults)
                st.rerun()

        with st.expander("기준 파일 내보내기 / 불러오기"):
            st.download_button(
                "📤 기준 JSON 다운로드",
                data=json.dumps(policy.to_dict(), ensure_ascii=False, indent=2).encode("utf-8"),
                file_name="trip_expense_policy.json",
                mime="application/json",
                use_container_width=True,
            )
            uploaded_policy = st.file_uploader(
                "기준 JSON 불러오기", type=["json"], key="policy_json_upload"
            )
            if uploaded_policy is not None:
                if st.button("적용 및 저장", use_container_width=True, key="apply_uploaded_policy"):
                    try:
                        loaded_dict = json.loads(uploaded_policy.getvalue().decode("utf-8"))
                        new_p = PolicyConfig.from_dict(loaded_dict)
                        save_policy(new_p)
                        _apply_policy_to_session(new_p)
                        st.success("기준 JSON 불러오기 완료!")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"기준 JSON 파싱 오류: {exc}")

        st.divider()
        if st.session_state["results"]:
            # 현재 사이드바 기준이 기존 결과 스냅샷과 다르면 안내
            sample_prev = next(iter(st.session_state["results"].values()))
            if sample_prev.validation.policy_snapshot != policy.to_dict():
                st.warning("지급기준이 변경되었습니다. 아래 버튼으로 즉시 재검증할 수 있습니다.")
            if st.button("🔄 현재 기준으로 즉시 재검증", use_container_width=True):
                with st.spinner("변경된 기준으로 재검증 및 PDF 재생성 중..."):
                    updated: Dict[str, ProcessedFileResult] = {}
                    for fname, prev in st.session_state["results"].items():
                        updated[fname] = _run_validation_and_pdf(
                            fname, prev.raw_pdf_bytes, prev.extracted, policy
                        )
                    st.session_state["results"] = updated
                st.success("변경된 기준으로 재검증 완료!")

        st.subheader("🧪 빠른 데모")
        st.caption("API 키 없이도 샘플 출장복명서(204 vs 208km, 시각 누락, KTX+자차 혼합, 하이패스 4건)로 점검/마킹 PDF를 테스트할 수 있습니다.")
        if st.button("샘플 데모 실행", use_container_width=True):
            from sample_generator import create_sample_trip_report

            with st.spinner("샘플 PDF 생성 및 점검 리포트 빌드 중..."):
                demo_pdf, demo_extracted = create_sample_trip_report()
                demo_res = _run_validation_and_pdf(
                    "샘플_출장복명서_도현록외1명.pdf", demo_pdf, demo_extracted, policy
                )
                st.session_state["results"] = {demo_res.filename: demo_res}
            st.success("샘플 데모 점검 완료!")

        font_status = find_korean_font(prefer_ttf_only=True)
        st.caption(f"한글 폰트: `{font_status.source_name}`")

    # ---------- 메인 화면 ----------
    st.title("🧾 출장복명서 자동 점검 & 마킹 PDF 생성기")
    st.caption(
        "출장복명서(백데이터 포함 통합 PDF)를 업로드하면 AI가 항목·금액·좌표를 추출하고, "
        "**Python 결정론적 규칙 엔진**이 사내 기준을 검증해 색깔 박스 마킹 및 요약 리포트가 병합된 PDF를 생성합니다."
    )

    uploaded_files = st.file_uploader(
        "출장복명서 통합 PDF 업로드 (단일 또는 다중 파일)",
        type=["pdf"],
        accept_multiple_files=True,
    )

    col_btn1, col_btn2 = st.columns([2, 6])
    with col_btn1:
        start_analysis = st.button(
            "🚀 분석 및 마킹 PDF 생성",
            type="primary",
            use_container_width=True,
            disabled=not uploaded_files,
        )
    with col_btn2:
        if st.session_state["results"] and st.button("🗑️ 결과 초기화"):
            st.session_state["results"] = {}
            st.rerun()

    if start_analysis and uploaded_files:
        if not api_key or not api_key.strip():
            st.error("좌측 사이드바에 Gemini API Key를 입력하거나 `.env` 파일에 `GEMINI_API_KEY`를 설정해 주세요. (키 없이 테스트하려면 좌측 `샘플 데모 실행` 버튼을 클릭하세요.)")
        else:
            new_results: Dict[str, ProcessedFileResult] = {}
            overall_prog = st.progress(0, text="분석 준비 중...")

            for f_idx, ufile in enumerate(uploaded_files):
                pdf_bytes = ufile.getvalue()
                fname = ufile.name
                with st.status(f"[{f_idx + 1}/{len(uploaded_files)}] {fname} 분석 중...", expanded=True) as status:
                    try:
                        # 1단계: PDF 페이지 렌더링
                        t0 = time.perf_counter()
                        st.write(f"1단계: PDF 페이지 렌더링 ({policy.render_dpi} DPI) 및 텍스트 좌표 추출...")
                        rendered_pages = render_pdf_pages(pdf_bytes, dpi=policy.render_dpi)
                        st.write(f"→ 총 {len(rendered_pages)}페이지 렌더링 완료 ({time.perf_counter() - t0:.1f}초)")

                        # 2단계: AI 항목/좌표 추출
                        t1 = time.perf_counter()
                        st.write(f"2단계: Gemini Vision ({policy.gemini_model}) 항목·금액·좌표 추출 중...")
                        extracted = extract_with_gemini(
                            rendered_pages, api_key=api_key, model_name=policy.gemini_model
                        )
                        st.write(
                            f"→ 여비행 {len(extracted.expense_items)}건 / 증빙 {len(extracted.evidence_items)}건 추출 완료 ({time.perf_counter() - t1:.1f}초)"
                        )
                        for note in extracted.extraction_notes:
                            if "자동 전환" in note:
                                st.info(f"ℹ️ {note}")

                        # 3단계: 규칙 엔진 검증
                        st.write("3단계: Python 결정론적 규칙 엔진 검증 및 한도 계산...")
                        validation = validate_report(extracted, policy)
                        st.write(
                            f"→ 총 인원 N={validation.total_people}명 / "
                            f"PASS {validation.pass_count} · WARN {validation.warn_count} · FAIL {validation.fail_count} "
                            f"(판정: {validation.overall_status})"
                        )

                        # 4단계: 마킹 PDF 생성
                        st.write("4단계: 원본 페이지 색깔 박스 마킹 및 요약 리포트 PDF 병합 중...")
                        annotated_bytes = annotate_pdf(pdf_bytes, validation.findings)
                        report_bytes = generate_summary_report_pdf(validation, source_filename=fname)
                        final_bytes = merge_report_into_pdf(annotated_bytes, report_bytes)
                        previews = render_pdf_preview_images(final_bytes, dpi=140)

                        new_results[fname] = ProcessedFileResult(
                            filename=fname,
                            raw_pdf_bytes=pdf_bytes,
                            extracted=extracted,
                            validation=validation,
                            final_pdf_bytes=final_bytes,
                            preview_images=previews,
                        )
                        status.update(label=f"✅ {fname} 점검 완료 ({validation.overall_status})", state="complete", expanded=False)
                    except Exception as exc:
                        status.update(label=f"❌ {fname} 분석 실패", state="error", expanded=True)
                        st.error(f"오류 상세: {exc}")

                overall_prog.progress((f_idx + 1) / len(uploaded_files), text=f"{f_idx + 1}/{len(uploaded_files)} 파일 처리 완료")

            if new_results:
                st.session_state["results"] = new_results

    # 결과 대시보드 렌더링
    results_map: Dict[str, ProcessedFileResult] = st.session_state["results"]
    if not results_map:
        st.info(
            "👆 상단에서 출장복명서 통합 PDF를 업로드하고 **[분석 및 마킹 PDF 생성]**을 클릭하세요.\n\n"
            "또는 좌측 사이드바의 **[샘플 데모 실행]** 버튼으로 전체 마킹 결과와 요약 리포트를 즉시 체험해 볼 수 있습니다."
        )
        return

    st.divider()
    result_items = list(results_map.items())
    if len(result_items) == 1:
        fname, res = result_items[0]
        _render_result_view(res, key_prefix="single")
    else:
        tabs = st.tabs([f"{fname} ({res.validation.overall_status})" for fname, res in result_items])
        for idx, (tab, (fname, res)) in enumerate(zip(tabs, result_items)):
            with tab:
                _render_result_view(res, key_prefix=f"tab_{idx}")


if __name__ == "__main__":
    main()
