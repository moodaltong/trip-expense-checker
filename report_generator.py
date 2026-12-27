from __future__ import annotations

import datetime
import io
from typing import List, Optional, Tuple
from xml.sax.saxutils import escape

import fitz  # PyMuPDF
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from config import (
    OVERALL_STATUS_COLORS,
    STATUS_BG_COLORS,
    STATUS_COLORS,
    find_korean_font,
)
from models import ValidationResult

_REGISTERED_FONT_PAIR: Optional[Tuple[str, str]] = None


def _ensure_korean_fonts() -> Tuple[str, str]:
    """ReportLab에 한글 폰트를 1회 등록하고 (regular_name, bold_name) 반환."""
    global _REGISTERED_FONT_PAIR
    if _REGISTERED_FONT_PAIR is not None:
        return _REGISTERED_FONT_PAIR

    font_paths = find_korean_font(prefer_ttf_only=True)
    reg_name = "KRRegular"
    bold_name = "KRBold"

    if font_paths.regular:
        try:
            if font_paths.regular.lower().endswith(".ttc"):
                pdfmetrics.registerFont(
                    TTFont(reg_name, font_paths.regular, subfontIndex=font_paths.regular_subfont)
                )
            else:
                pdfmetrics.registerFont(TTFont(reg_name, font_paths.regular))
        except Exception:
            reg_name = "Helvetica"
    else:
        reg_name = "Helvetica"

    if font_paths.bold and reg_name != "Helvetica":
        try:
            if font_paths.bold.lower().endswith(".ttc"):
                pdfmetrics.registerFont(
                    TTFont(bold_name, font_paths.bold, subfontIndex=font_paths.bold_subfont)
                )
            else:
                pdfmetrics.registerFont(TTFont(bold_name, font_paths.bold))
        except Exception:
            bold_name = reg_name
    else:
        bold_name = reg_name

    _REGISTERED_FONT_PAIR = (reg_name, bold_name)
    return _REGISTERED_FONT_PAIR


def _safe_text(val: Optional[str], fallback: str = "-") -> str:
    s = (val or "").strip()
    return escape(s) if s else fallback


def _fmt_krw(amount: int) -> str:
    return f"{int(amount):,}원"


def _make_distribution_bar(
    pass_cnt: int,
    warn_cnt: int,
    fail_cnt: int,
    width: float,
    height: float,
    font_bold: str,
) -> Drawing:
    """PASS / WARN / FAIL 비율을 한눈에 보여주는 벡터 가로 누적 바 차트."""
    total = max(1, pass_cnt + warn_cnt + fail_cnt)
    d = Drawing(width, height + 14)

    bar_y = 12
    bar_h = height
    # 배경 바
    d.add(
        Rect(
            0,
            bar_y,
            width,
            bar_h,
            fillColor=colors.HexColor("#E2E8F0"),
            strokeColor=None,
            rx=3,
            ry=3,
        )
    )

    x_cursor = 0.0
    segments = [
        ("PASS", pass_cnt, STATUS_COLORS["PASS"]),
        ("WARN", warn_cnt, STATUS_COLORS["WARN"]),
        ("FAIL", fail_cnt, STATUS_COLORS["FAIL"]),
    ]
    for label, count, hex_col in segments:
        if count <= 0:
            continue
        seg_w = (count / float(total)) * width
        d.add(
            Rect(
                x_cursor,
                bar_y,
                seg_w,
                bar_h,
                fillColor=colors.HexColor(hex_col),
                strokeColor=colors.white,
                strokeWidth=0.6,
            )
        )
        pct = int(round((count / float(total)) * 100))
        if seg_w >= 46:
            d.add(
                String(
                    x_cursor + seg_w / 2.0,
                    bar_y + bar_h / 2.0 - 3,
                    f"{label} {count} ({pct}%)",
                    fontName=font_bold,
                    fontSize=7.2,
                    fillColor=colors.white,
                    textAnchor="middle",
                )
            )
        x_cursor += seg_w

    # 하단 범례
    leg_x = 0.0
    for label, ko, count, hex_col in [
        ("PASS", "적합", pass_cnt, STATUS_COLORS["PASS"]),
        ("WARN", "확인필요", warn_cnt, STATUS_COLORS["WARN"]),
        ("FAIL", "오류·위반", fail_cnt, STATUS_COLORS["FAIL"]),
    ]:
        pct = int(round((count / float(total)) * 100))
        d.add(Rect(leg_x, 2, 7, 7, fillColor=colors.HexColor(hex_col), strokeColor=None, rx=1, ry=1))
        txt = f"{label}({ko}) {count}건 · {pct}%"
        d.add(
            String(
                leg_x + 10,
                2.5,
                txt,
                fontName=font_bold,
                fontSize=7.0,
                fillColor=colors.HexColor("#334155"),
            )
        )
        leg_x += 118

    return d


def generate_summary_report_pdf(
    result: ValidationResult,
    source_filename: str = "출장복명서.pdf",
) -> bytes:
    """마지막 장(N+1 페이지)으로 병합할 A4 세로 점검 결과 요약 리포트 PDF 생성."""
    font_reg, font_bold = _ensure_korean_fonts()
    buf = io.BytesIO()

    page_w, page_h = A4
    margin_x = 11 * mm
    margin_top = 9 * mm
    margin_bottom = 9 * mm
    content_w = page_w - margin_x * 2

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=margin_x,
        rightMargin=margin_x,
        topMargin=margin_top,
        bottomMargin=margin_bottom,
        title=f"출장복명서 점검 리포트 - {source_filename}",
    )

    # 스타일 정의 (14~18개 항목이 A4 1장에 깔끔하게 들어가도록 컴팩트 비율)
    s_title = ParagraphStyle(
        "TitleKR", fontName=font_bold, fontSize=13.5, leading=16.5, textColor=colors.HexColor("#0F172A")
    )
    s_subtitle = ParagraphStyle(
        "SubKR", fontName=font_reg, fontSize=7.0, leading=9.5, textColor=colors.HexColor("#475569")
    )
    s_section = ParagraphStyle(
        "SecKR", fontName=font_bold, fontSize=8.6, leading=11, textColor=colors.HexColor("#1E293B"), spaceBefore=2, spaceAfter=2
    )
    s_body = ParagraphStyle(
        "BodyKR", fontName=font_reg, fontSize=6.4, leading=9.0, textColor=colors.HexColor("#1E293B")
    )
    s_small = ParagraphStyle(
        "SmallKR", fontName=font_reg, fontSize=6.1, leading=8.0, textColor=colors.HexColor("#334155")
    )
    s_small_bold = ParagraphStyle(
        "SmallBoldKR", fontName=font_bold, fontSize=6.2, leading=8.0, textColor=colors.HexColor("#0F172A")
    )
    s_tbl_hdr = ParagraphStyle(
        "TblHdrKR", fontName=font_bold, fontSize=6.3, leading=8.0, textColor=colors.white, alignment=1
    )

    story = []
    bi = result.basic_info
    verdict_color = OVERALL_STATUS_COLORS.get(result.overall_status, "#334155")
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # =========================================================================
    # 1) 헤더 & 종합 판정 배지
    # =========================================================================
    verdict_para = Paragraph(
        f"<b>{escape(result.overall_status)}</b>",
        ParagraphStyle(
            "VerdictBadge",
            fontName=font_bold,
            fontSize=11.5,
            leading=14,
            textColor=colors.white,
            alignment=1,
        ),
    )
    ps = result.policy_snapshot or {}
    eff_note = str(ps.get("effective_date_note") or "사내 기준")
    fuel_unit = ps.get("fuel_rate_per_km", 190)
    min_km = ps.get("fuel_min_roundtrip_km", 60)
    meal_unit = ps.get("meal_per_person_per_day", 9000)
    lodg_unit = ps.get("lodging_per_person_per_night", 60000)
    policy_line = (
        f"적용 기준 ({_safe_text(eff_note)}): 유류비 {int(fuel_unit):,}원/km (왕복 {float(min_km):g}km↑) · "
        f"식비 {int(meal_unit):,}원/인·일 · 숙박 {int(lodg_unit):,}원/인·박 · "
        f"택시비 {'허용' if ps.get('allow_taxi') else '불가'}"
    )
    header_tbl = Table(
        [
            [
                [
                    Paragraph("출장복명서 자동 점검 요약 리포트", s_title),
                    Spacer(1, 2),
                    Paragraph(
                        f"대상 파일: {_safe_text(source_filename)}  |  점검일시: {now_str}  |  기준: Python 결정론적 규칙 엔진",
                        s_subtitle,
                    ),
                    Paragraph(
                        policy_line,
                        ParagraphStyle(
                            "PolKR",
                            fontName=font_reg,
                            fontSize=6.3,
                            leading=8.5,
                            textColor=colors.HexColor("#64748B"),
                        ),
                    ),
                ],
                verdict_para,
            ]
        ],
        colWidths=[content_w - 40 * mm, 40 * mm],
    )
    header_tbl.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BACKGROUND", (1, 0), (1, 0), colors.HexColor(verdict_color)),
                ("ALIGN", (1, 0), (1, 0), "CENTER"),
                ("TOPPADDING", (1, 0), (1, 0), 8),
                ("BOTTOMPADDING", (1, 0), (1, 0), 8),
                ("LEFTPADDING", (0, 0), (0, 0), 0),
                ("RIGHTPADDING", (0, 0), (0, 0), 6),
                ("LINEBELOW", (0, 0), (0, 0), 1.5, colors.HexColor("#1E293B")),
            ]
        )
    )
    story.append(header_tbl)
    story.append(Spacer(1, 6))

    # 기본정보 요약 그리드
    trip_dt_display = bi.trip_datetime_raw or (
        f"{bi.trip_start_date or '-'} {bi.trip_start_time or ''} ~ "
        f"{bi.trip_end_date or '-'} {bi.trip_end_time or ''}"
    ).strip()
    dur_label = f"{result.nights}박 {result.trip_days}일"
    already_has_dur = dur_label in trip_dt_display or (
        result.nights == 0 and f"({result.trip_days}일)" in trip_dt_display
    )
    trip_dt_with_dur = trip_dt_display if already_has_dur else f"{trip_dt_display} ({dur_label})"
    diff_amt = result.total_claimed - result.total_verified
    diff_color = "#DC2626" if diff_amt != 0 else "#16A34A"
    roster_text = f"<b>총 {result.total_people}명</b> ({_safe_text(', '.join(result.unique_names))})"

    def _lbl(t: str) -> Paragraph:
        return Paragraph(f"<font color='#475569'><b>{t}</b></font>", s_small)

    def _val(t: str) -> Paragraph:
        return Paragraph(t, s_small)

    meta_rows = [
        [
            _lbl("문서번호"),
            _val(_safe_text(bi.doc_no)),
            _lbl("소속 / 직급 / 기안자"),
            _val(f"{_safe_text(bi.department)} / {_safe_text(bi.position)} {_safe_text(bi.applicant_name)}"),
        ],
        [
            _lbl("동행자"),
            _val(_safe_text(bi.companions_raw, "없음")),
            _lbl("총 출장인원 (중복제거)"),
            _val(roster_text),
        ],
        [
            _lbl("출장일시"),
            _val(_safe_text(trip_dt_with_dur)),
            _lbl("이동수단 조합"),
            _val(_safe_text(result.transport_scenario)),
        ],
        [
            _lbl("총 청구금액"),
            _val(f"<b>{_fmt_krw(result.total_claimed)}</b>"),
            _lbl("검증 적정금액 (차액)"),
            _val(
                f"<b>{_fmt_krw(result.total_verified)}</b> "
                f"<font color='{diff_color}'>(차액 {_fmt_krw(diff_amt)})</font>"
            ),
        ],
    ]
    meta_tbl = Table(
        meta_rows,
        colWidths=[28 * mm, content_w / 2 - 28 * mm, 33 * mm, content_w / 2 - 33 * mm],
    )
    meta_tbl.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F8FAFC")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#F8FAFC")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(meta_tbl)
    story.append(Spacer(1, 6))

    # =========================================================================
    # 2) 시각적 요약 카드 & 분포 바
    # =========================================================================
    total_checks = len(result.findings)

    def _card(title: str, count_str: str, accent_hex: str, bg_hex: str) -> List:
        return [
            Paragraph(
                f"<font color='#475569' size='6.8'>{title}</font><br/>"
                f"<font color='{accent_hex}' size='13'><b>{count_str}</b></font>",
                ParagraphStyle("Card", fontName=font_bold, fontSize=11, leading=14, alignment=1),
            )
        ]

    card_tbl = Table(
        [
            [
                _card("전체 점검 항목", f"{total_checks}건", "#0F172A", "#F1F5F9"),
                _card("PASS (적합)", f"{result.pass_count}건", STATUS_COLORS["PASS"], STATUS_BG_COLORS["PASS"]),
                _card("WARN (확인필요)", f"{result.warn_count}건", STATUS_COLORS["WARN"], STATUS_BG_COLORS["WARN"]),
                _card("FAIL (오류·위반)", f"{result.fail_count}건", STATUS_COLORS["FAIL"], STATUS_BG_COLORS["FAIL"]),
            ]
        ],
        colWidths=[content_w / 4.0] * 4,
    )
    card_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#F1F5F9")),
                ("BACKGROUND", (1, 0), (1, 0), colors.HexColor(STATUS_BG_COLORS["PASS"])),
                ("BACKGROUND", (2, 0), (2, 0), colors.HexColor(STATUS_BG_COLORS["WARN"])),
                ("BACKGROUND", (3, 0), (3, 0), colors.HexColor(STATUS_BG_COLORS["FAIL"])),
                ("BOX", (0, 0), (0, 0), 0.7, colors.HexColor("#CBD5E1")),
                ("BOX", (1, 0), (1, 0), 0.7, colors.HexColor(STATUS_COLORS["PASS"])),
                ("BOX", (2, 0), (2, 0), 0.7, colors.HexColor(STATUS_COLORS["WARN"])),
                ("BOX", (3, 0), (3, 0), 0.7, colors.HexColor(STATUS_COLORS["FAIL"])),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(card_tbl)
    story.append(Spacer(1, 4))
    story.append(
        _make_distribution_bar(
            result.pass_count,
            result.warn_count,
            result.fail_count,
            width=content_w,
            height=13,
            font_bold=font_bold,
        )
    )
    story.append(Spacer(1, 5))

    # =========================================================================
    # 3) 항목별 상세 점검표 (테이블) - 앞 페이지 #1, #2... 와 1:1 매칭
    # =========================================================================
    story.append(Paragraph("1. 항목별 상세 점검 결과 (앞 페이지 색깔 박스 번호와 1:1 매칭)", s_section))

    col_widths = [
        11 * mm,  # 태그
        11 * mm,  # 페이지
        25 * mm,  # 점검 항목
        30 * mm,  # 청구/기재 내용
        34 * mm,  # 적용 기준
        content_w - (11 + 11 + 25 + 30 + 34 + 16) * mm,  # 백데이터 대조 결과
        16 * mm,  # 판정
    ]

    table_data = [
        [
            Paragraph("태그", s_tbl_hdr),
            Paragraph("페이지", s_tbl_hdr),
            Paragraph("점검 항목", s_tbl_hdr),
            Paragraph("청구/기재 내용", s_tbl_hdr),
            Paragraph("적용 기준", s_tbl_hdr),
            Paragraph("백데이터 대조 결과", s_tbl_hdr),
            Paragraph("판정", s_tbl_hdr),
        ]
    ]

    row_styles = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
        ("TOPPADDING", (0, 0), (-1, 0), 3.0),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 3.0),
        ("TOPPADDING", (0, 1), (-1, -1), 1.9),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 1.9),
        ("LEFTPADDING", (0, 0), (-1, -1), 2.8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2.8),
    ]

    for row_idx, f in enumerate(result.findings, start=1):
        st_color = STATUS_COLORS.get(f.status, "#334155")
        st_bg = STATUS_BG_COLORS.get(f.status, "#F1F5F9")

        if row_idx % 2 == 0:
            row_styles.append(("BACKGROUND", (0, row_idx), (5, row_idx), colors.HexColor("#F8FAFC")))
        row_styles.append(("BACKGROUND", (6, row_idx), (6, row_idx), colors.HexColor(st_bg)))

        page_label = f"p.{f.page}"
        if f.linked_annotations:
            linked_pages = sorted({la.page for la in f.linked_annotations if la.page != f.page})
            if linked_pages:
                page_label += f"<br/><font size='5.6' color='#64748B'>+{','.join(f'p.{p}' for p in linked_pages)}</font>"

        table_data.append(
            [
                Paragraph(
                    f"<font color='{st_color}'><b>{escape(f.tag_id)}</b></font>",
                    ParagraphStyle("TagC", fontName=font_bold, fontSize=6.8, leading=8.8, alignment=1),
                ),
                Paragraph(
                    page_label,
                    ParagraphStyle("PageC", fontName=font_reg, fontSize=6.4, leading=8.2, alignment=1),
                ),
                Paragraph(
                    f"<b>{escape(f.category)}</b><br/>{escape(f.title)}",
                    s_small,
                ),
                Paragraph(escape(f.claimed_text), s_small),
                Paragraph(escape(f.rule_text), s_small),
                Paragraph(escape(f.evidence_text), s_small),
                Paragraph(
                    f"<font color='{st_color}'><b>{escape(f.status)}</b></font>",
                    ParagraphStyle("StC", fontName=font_bold, fontSize=6.8, leading=8.8, alignment=1),
                ),
            ]
        )

    detail_tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
    detail_tbl.setStyle(TableStyle(row_styles))
    story.append(detail_tbl)
    story.append(Spacer(1, 5))

    # =========================================================================
    # 4) 담당자 크로스체크 포인트 & 계산 근거 요약 + 5) 하단 검수 확인란
    # =========================================================================
    tail_block = [Paragraph("2. 담당자 크로스체크 포인트 (FAIL / WARN 우선순위)", s_section)]

    cc_lines = []
    for pt in result.cross_check_points:
        if pt.startswith("[필수 보완]"):
            color_h = STATUS_COLORS["FAIL"]
        elif pt.startswith("[육안 확인]"):
            color_h = STATUS_COLORS["WARN"]
        else:
            color_h = STATUS_COLORS["PASS"]
        cc_lines.append(f"<font color='{color_h}'><b>•</b></font> {escape(pt)}")

    # 한도 계산 근거 추가
    bd = result.calculation_breakdown or {}
    basis_parts = []
    meal_bd = bd.get("meal")
    if meal_bd:
        basis_parts.append(
            f"식비 한도: {meal_bd['formula']} = {_fmt_krw(meal_bd['limit'])} (청구 {_fmt_krw(meal_bd['claimed'])})"
        )
    lodg_bd = bd.get("lodging")
    if lodg_bd:
        basis_parts.append(
            f"숙박료 한도: {lodg_bd['formula']} = {_fmt_krw(lodg_bd['limit'])} (청구 {_fmt_krw(lodg_bd['claimed'])})"
        )
    fuel_bd = bd.get("fuel")
    if fuel_bd and fuel_bd.get("map_roundtrip_km") is not None:
        basis_parts.append(
            f"유류비 기준: 왕복 {fuel_bd['map_roundtrip_km']:g}km × {fuel_bd['rate_per_km']:,}원 "
            f"= {_fmt_krw(fuel_bd['map_expected_amount'])} (청구 {_fmt_krw(fuel_bd['claimed_amount'])})"
        )
    if basis_parts:
        cc_lines.append(
            "<br/><font color='#1E293B'><b>[산정 근거]</b></font> " + escape("  |  ".join(basis_parts))
        )

    cc_box = Table(
        [[Paragraph("<br/>".join(cc_lines), s_body)]],
        colWidths=[content_w],
    )
    cc_box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFFBEB" if result.warn_count or result.fail_count else "#F0FDF4")),
                ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor(STATUS_COLORS["FAIL"] if result.fail_count else (STATUS_COLORS["WARN"] if result.warn_count else STATUS_COLORS["PASS"]))),
                ("TOPPADDING", (0, 0), (-1, -1), 4.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    tail_block.append(cc_box)
    tail_block.append(Spacer(1, 6))
    tail_block.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#CBD5E1")))
    tail_block.append(Spacer(1, 3))

    sign_tbl = Table(
        [
            [
                Paragraph("<b>검수 확인란</b>", s_small_bold),
                Paragraph("검토일:  20____년 ____월 ____일", s_small),
                Paragraph("담당자: _________________ (서명/인)", s_small),
                Paragraph("확인(팀장): _________________ (서명/인)", s_small),
            ]
        ],
        colWidths=[22 * mm, 48 * mm, 56 * mm, content_w - 126 * mm],
    )
    sign_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#F1F5F9")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#94A3B8")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    tail_block.append(sign_tbl)
    tail_block.append(Spacer(1, 2.5))
    tail_block.append(
        Paragraph(
            "※ 본 리포트는 AI 추출 데이터와 Python 결정론적 규칙 엔진을 기반으로 자동 생성되었으며, "
            "최종 지급 승인은 재무/경영지원 담당자의 원본 증빙 대조 확인 후 확정합니다.",
            ParagraphStyle("FootKR", fontName=font_reg, fontSize=5.8, leading=7.5, textColor=colors.HexColor("#64748B")),
        )
    )
    story.append(KeepTogether(tail_block))

    doc.build(story)
    return buf.getvalue()


def merge_report_into_pdf(annotated_pdf_bytes: bytes, report_pdf_bytes: bytes) -> bytes:
    """마킹된 원본 PDF 뒤에 요약 리포트 PDF를 병합하여 최종 바이트 반환."""
    main_doc = fitz.open(stream=annotated_pdf_bytes, filetype="pdf")
    report_doc = fitz.open(stream=report_pdf_bytes, filetype="pdf")
    try:
        main_doc.insert_pdf(report_doc)
        out = io.BytesIO()
        main_doc.save(out, garbage=3, deflate=True)
        return out.getvalue()
    finally:
        report_doc.close()
        main_doc.close()
