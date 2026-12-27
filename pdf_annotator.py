from __future__ import annotations

import io
from typing import Dict, List, Optional, Tuple

import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont

from config import (
    STATUS_COLORS,
    find_korean_font,
    hex_to_rgb_float,
    hex_to_rgb_int,
)
from models import BoundingBox, CheckFinding


def _load_pil_font(size_px: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    fonts = find_korean_font(prefer_ttf_only=False)
    path = fonts.bold if bold else fonts.regular
    idx = fonts.bold_subfont if bold else fonts.regular_subfont
    if path:
        try:
            return ImageFont.truetype(path, size=size_px, index=idx)
        except Exception:
            try:
                return ImageFont.truetype(path, size=size_px)
            except Exception:
                pass
    return ImageFont.load_default()


def _bbox_to_pdf_rect(bbox: BoundingBox, page_rect: fitz.Rect) -> fitz.Rect:
    """정규화 [ymin, xmin, ymax, xmax] (0~1000) -> PyMuPDF Rect"""
    cb = bbox.clamped()
    x0 = page_rect.x0 + (cb.xmin / 1000.0) * page_rect.width
    y0 = page_rect.y0 + (cb.ymin / 1000.0) * page_rect.height
    x1 = page_rect.x0 + (cb.xmax / 1000.0) * page_rect.width
    y1 = page_rect.y0 + (cb.ymax / 1000.0) * page_rect.height
    # 최소 크기 보장
    if x1 - x0 < 12:
        x1 = min(page_rect.x1, x0 + 18)
    if y1 - y0 < 10:
        y1 = min(page_rect.y1, y0 + 14)
    return fitz.Rect(x0, y0, x1, y1)


def _rects_distance(a: fitz.Rect, b: fitz.Rect) -> float:
    ax = (a.x0 + a.x1) / 2.0
    ay = (a.y0 + a.y1) / 2.0
    bx = (b.x0 + b.x1) / 2.0
    by = (b.y0 + b.y1) / 2.0
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5


def _snap_rect_to_text(
    page: fitz.Page,
    approx_rect: Optional[fitz.Rect],
    search_terms: List[str],
    padding: float = 2.5,
) -> Optional[fitz.Rect]:
    """
    텍스트 레이어가 있는 PDF 페이지의 경우 search_terms를 검색해
    approx_rect(AI 추출 좌표) 근처의 실제 인쇄 텍스트 영역으로 스냅 보정한다.
    """
    if not search_terms:
        return approx_rect

    best_rect: Optional[fitz.Rect] = None
    best_dist = float("inf")

    for raw_term in search_terms:
        term = (raw_term or "").strip()
        if len(term) < 2:
            continue
        try:
            hits = page.search_for(term, quads=False)
        except Exception:
            continue
        if not hits:
            continue
        for hit in hits:
            if approx_rect is None:
                best_rect = hit
                best_dist = 0.0
                break
            # approx_rect와 겹치거나 반경 110pt 이내면 후보
            padded_approx = fitz.Rect(
                approx_rect.x0 - 25,
                approx_rect.y0 - 25,
                approx_rect.x1 + 25,
                approx_rect.y1 + 25,
            )
            if hit.intersects(padded_approx):
                d = _rects_distance(hit, approx_rect)
                if d < best_dist:
                    best_dist = d
                    best_rect = hit
            else:
                d = _rects_distance(hit, approx_rect)
                if d < 110.0 and d < best_dist:
                    best_dist = d
                    best_rect = hit
        if best_rect is not None and best_dist <= 30.0:
            break

    if best_rect is not None:
        # 만약 approx_rect가 훨씬 넓은 영역(예: 전체 표 행/영수증 박스)이면
        # 원래 박스를 유지하되 텍스트만 있을 때는 스냅된 rect를 살짝 확장해 리턴
        if approx_rect is not None and (approx_rect.width > best_rect.width * 3.8 or approx_rect.height > best_rect.height * 4.5):
            return approx_rect
        return fitz.Rect(
            best_rect.x0 - padding - 1.0,
            best_rect.y0 - padding,
            best_rect.x1 + padding + 4.0,
            best_rect.y1 + padding,
        )

    return approx_rect


def _truncate_label(text: str, max_chars: int = 28) -> str:
    s = (text or "").replace("\n", " ").strip()
    if len(s) <= max_chars:
        return s
    return s[: max_chars - 1] + "…"


def _render_label_pill_png(
    tag_text: str,
    label_text: str,
    color_hex: str,
    scale: int = 3,
    font_size_pt: float = 7.2,
    is_secondary: bool = False,
    max_chars: Optional[int] = None,
) -> Tuple[bytes, float, float]:
    """
    배지([#2 FAIL]) + 짧은 한글 라벨을 3배 슈퍼샘플링 PNG로 렌더링하여
    (png_bytes, width_pt, height_pt)를 반환.
    """
    rgb = hex_to_rgb_int(color_hex)
    px_size = int(round(font_size_pt * scale))
    font_bold = _load_pil_font(px_size, bold=True)
    font_reg = _load_pil_font(px_size, bold=False)

    tag_str = tag_text.strip()
    limit = max_chars if max_chars is not None else (24 if is_secondary else 28)
    lbl_str = _truncate_label(label_text, max_chars=limit)

    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)

    t_box = draw.textbbox((0, 0), tag_str, font=font_bold)
    t_w = t_box[2] - t_box[0]
    t_h = t_box[3] - t_box[1]

    pad_x = 5 * scale
    pad_y = 3 * scale
    gap = 4 * scale if lbl_str else 0

    l_w = 0
    l_h = 0
    if lbl_str:
        l_box = draw.textbbox((0, 0), lbl_str, font=font_reg)
        l_w = l_box[2] - l_box[0]
        l_h = l_box[3] - l_box[1]

    pill_h = max(t_h, l_h) + pad_y * 2 + 2 * scale
    badge_w = t_w + pad_x * 2
    pill_w = badge_w + (gap + l_w + pad_x if lbl_str else 0) + 2 * scale

    img = Image.new("RGBA", (int(pill_w), int(pill_h)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    radius = int(3.5 * scale)
    border_w = max(1, int(0.9 * scale))

    # 전체 화이트 불투명 배경 + 컬러 테두리
    bg_alpha = 242 if not is_secondary else 230
    d.rounded_rectangle(
        [0, 0, pill_w - 1, pill_h - 1],
        radius=radius,
        fill=(255, 255, 255, bg_alpha),
        outline=(*rgb, 255),
        width=border_w,
    )

    # 좌측 컬러 배지 영역
    badge_alpha = 255 if not is_secondary else 225
    d.rounded_rectangle(
        [0, 0, badge_w, pill_h - 1],
        radius=radius,
        fill=(*rgb, badge_alpha),
    )
    if lbl_str:
        # 우측 모서리를 직각처럼 메워 깔끔하게 연결
        d.rectangle([badge_w - radius, 0, badge_w, pill_h - 1], fill=(*rgb, badge_alpha))

    # 텍스트 수직 중앙 정렬
    t_y = (pill_h - t_h) / 2.0 - t_box[1]
    d.text((pad_x, t_y), tag_str, font=font_bold, fill=(255, 255, 255, 255))

    if lbl_str:
        l_box = d.textbbox((0, 0), lbl_str, font=font_reg)
        l_y = (pill_h - (l_box[3] - l_box[1])) / 2.0 - l_box[1]
        d.text(
            (badge_w + gap, l_y),
            lbl_str,
            font=font_reg,
            fill=(max(0, rgb[0] - 35), max(0, rgb[1] - 35), max(0, rgb[2] - 35), 255),
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), pill_w / float(scale), pill_h / float(scale)


def _find_non_overlapping_pos(
    anchor_rect: fitz.Rect,
    pill_w: float,
    pill_h: float,
    page_rect: fitz.Rect,
    placed_labels: List[fitz.Rect],
    fallback_index: int,
    prefer_right_edge: bool = False,
) -> fitz.Rect:
    """라벨 겹침을 피하는 충돌 회피 오프셋 배치."""
    margin = 4.0

    def _clamp(x: float, y: float) -> fitz.Rect:
        x = max(page_rect.x0 + margin, min(page_rect.x1 - pill_w - margin, x))
        y = max(page_rect.y0 + margin, min(page_rect.y1 - pill_h - margin, y))
        return fitz.Rect(x, y, x + pill_w, y + pill_h)

    if prefer_right_edge:
        # 촘촘한 표의 행: 본문 좌측 텍스트를 가리지 않도록 행 우측 여백/끝선에 우선 배치
        candidates = [
            (anchor_rect.x1 - pill_w - 2.0, anchor_rect.y0 + (anchor_rect.height - pill_h) / 2.0),
            (anchor_rect.x1 + 3.0, anchor_rect.y0 + (anchor_rect.height - pill_h) / 2.0),
            (anchor_rect.x0, anchor_rect.y0 - pill_h - 1.5),
            (anchor_rect.x1 - pill_w, anchor_rect.y0 - pill_h - 1.5),
            (anchor_rect.x0, anchor_rect.y1 + 1.5),
        ]
    else:
        candidates = [
            (anchor_rect.x0, anchor_rect.y0 - pill_h - 1.5),  # 박스 좌상단 위
            (anchor_rect.x1 - pill_w, anchor_rect.y0 - pill_h - 1.5),  # 박스 우상단 위
            (anchor_rect.x0, anchor_rect.y1 + 1.5),  # 박스 좌하단 아래
            (anchor_rect.x1 + 3.0, anchor_rect.y0),  # 박스 우측
            (anchor_rect.x0 - pill_w - 3.0, anchor_rect.y0),  # 박스 좌측
        ]

    for cx, cy in candidates:
        cand = _clamp(cx, cy)
        if not any(cand.intersects(p) for p in placed_labels):
            return cand

    # 수직 오프셋 탐색
    base_x = (anchor_rect.x1 - pill_w - 2.0) if prefer_right_edge else anchor_rect.x0
    base_y = anchor_rect.y0 - pill_h - 2.0
    for step in range(1, 16):
        for direction in (-1, 1):
            cand = _clamp(base_x, base_y + direction * step * (pill_h + 2.0))
            if not any(cand.intersects(p) for p in placed_labels):
                return cand

    # 최후: 우측 여백 하단 적층
    return _clamp(page_rect.x1 - pill_w - margin, page_rect.y0 + margin + fallback_index * (pill_h + 2.5))


def annotate_pdf(pdf_bytes: bytes, findings: List[CheckFinding]) -> bytes:
    """
    원본 PDF 각 페이지 위에 PASS(초록)/WARN(주황)/FAIL(빨강) 반투명 박스 +
    번호 배지(#1, #2...) + 짧은 한글 라벨을 직접 마킹하여 바이트로 반환.
    """
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        # 페이지별 작업 수집 (primary + linked)
        by_page_primary: Dict[int, List[CheckFinding]] = {}
        by_page_linked: Dict[int, List[Tuple[CheckFinding, object, int]]] = {}

        for f in findings:
            p_num = max(1, min(len(doc), f.page))
            by_page_primary.setdefault(p_num, []).append(f)
            for idx_l, la in enumerate(f.linked_annotations, start=1):
                lp = max(1, min(len(doc), la.page))
                # 동일 페이지에 primary bbox가 이미 크면 중복 방지를 위해 위치가 다른 경우만 추가
                by_page_linked.setdefault(lp, []).append((f, la, idx_l))

        for page_idx in range(len(doc)):
            page_num = page_idx + 1
            page = doc[page_idx]
            page_rect = page.rect
            placed_labels: List[fitz.Rect] = []
            fallback_slot = 0

            # 1) 연결된 보조 증빙 마킹 먼저 (얇은 점선/반투명)
            linked_items = by_page_linked.get(page_num, [])
            for finding, la, sub_idx in linked_items:
                color_hex = STATUS_COLORS.get(finding.status, "#2563EB")
                rgb = hex_to_rgb_float(color_hex)

                approx_rect = _bbox_to_pdf_rect(la.bbox, page_rect) if la.bbox else None
                target_rect = _snap_rect_to_text(page, approx_rect, la.search_terms)

                if target_rect is not None:
                    page.draw_rect(
                        target_rect,
                        color=rgb,
                        fill=rgb,
                        fill_opacity=0.10,
                        stroke_opacity=0.85,
                        width=1.2,
                        dashes="[4 2] 0",
                        overlay=True,
                    )
                    tag_str = f"{finding.tag_id}-{sub_idx}"
                    lbl_str = la.sub_label or finding.category
                    png_bytes, pw, ph = _render_label_pill_png(
                        tag_str, lbl_str, color_hex, is_secondary=True, font_size_pt=6.6
                    )
                    pill_rect = _find_non_overlapping_pos(
                        target_rect, pw, ph, page_rect, placed_labels, fallback_slot
                    )
                    fallback_slot += 1
                    placed_labels.append(pill_rect)
                    page.insert_image(pill_rect, stream=png_bytes, overlay=True)

            # 2) 주요 점검 항목 마킹 (선명한 테두리 + 투명도 0.14)
            primary_items = by_page_primary.get(page_num, [])
            # FAIL -> WARN -> PASS 순서로 강조되도록 그리기 순서 정렬 (마지막에 그린 게 위)
            draw_order = sorted(
                primary_items,
                key=lambda x: {"PASS": 0, "WARN": 1, "FAIL": 2}.get(x.status, 0),
            )
            unanchored_idx = 0
            for finding in draw_order:
                color_hex = STATUS_COLORS.get(finding.status, "#2563EB")
                rgb = hex_to_rgb_float(color_hex)

                approx_rect = _bbox_to_pdf_rect(finding.bbox, page_rect) if finding.bbox else None
                target_rect = _snap_rect_to_text(page, approx_rect, finding.search_terms)

                tag_str = f"{finding.tag_id} {finding.status}"
                lbl_str = finding.short_label

                # 넓고 얇은 표 행(높이 <= 42pt, 너비 >= 300pt)은 표 내부 텍스트/금액을 절대 가리지 않도록
                # 좌측 여백에 컴팩트 배지([#1 FAIL])를 배치한다 (전체 라벨은 마지막 장 점검표에서 1:1 매칭).
                is_table_row = (
                    target_rect is not None
                    and target_rect.width >= 300
                    and target_rect.height <= 42
                )
                if is_table_row and target_rect.x0 >= 38:
                    png_bytes, pw, ph = _render_label_pill_png(
                        tag_str, "", color_hex, is_secondary=False, font_size_pt=5.8
                    )
                else:
                    png_bytes, pw, ph = _render_label_pill_png(
                        tag_str, lbl_str, color_hex, is_secondary=False, font_size_pt=7.0
                    )

                if target_rect is not None:
                    page.draw_rect(
                        target_rect,
                        color=rgb,
                        fill=rgb,
                        fill_opacity=0.14,
                        stroke_opacity=0.95,
                        width=1.6,
                        overlay=True,
                    )
                    if is_table_row and target_rect.x0 >= 38:
                        # 행 좌측 여백 중앙에 배치 (다른 행 배지와 겹치면 수직 오프셋)
                        cand = fitz.Rect(
                            max(3.0, target_rect.x0 - pw - 3.0),
                            target_rect.y0 + (target_rect.height - ph) / 2.0,
                            max(3.0, target_rect.x0 - pw - 3.0) + pw,
                            target_rect.y0 + (target_rect.height - ph) / 2.0 + ph,
                        )
                        if any(cand.intersects(p) for p in placed_labels):
                            pill_rect = _find_non_overlapping_pos(
                                target_rect,
                                pw,
                                ph,
                                page_rect,
                                placed_labels,
                                fallback_slot,
                                prefer_right_edge=True,
                            )
                        else:
                            pill_rect = cand
                    else:
                        pill_rect = _find_non_overlapping_pos(
                            target_rect,
                            pw,
                            ph,
                            page_rect,
                            placed_labels,
                            fallback_slot,
                            prefer_right_edge=is_table_row,
                        )
                else:
                    # 좌표가 없는 항목은 페이지 상단/우측 여백에 겹치지 않게 배지 적층
                    x = max(page_rect.x0 + 6, page_rect.x1 - pw - 6)
                    y = page_rect.y0 + 6 + unanchored_idx * (ph + 2.5)
                    unanchored_idx += 1
                    pill_rect = fitz.Rect(x, y, x + pw, y + ph)
                    pill_rect = _find_non_overlapping_pos(
                        pill_rect, pw, ph, page_rect, placed_labels, fallback_slot
                    )

                fallback_slot += 1
                placed_labels.append(pill_rect)
                page.insert_image(pill_rect, stream=png_bytes, overlay=True)

            # 페이지 우하단에 작은 점검 배너 표시
            if primary_items or linked_items:
                f_cnt = sum(1 for x in primary_items if x.status == "FAIL")
                w_cnt = sum(1 for x in primary_items if x.status == "WARN")
                p_cnt = sum(1 for x in primary_items if x.status == "PASS")
                footer_text = f"자동점검 p.{page_num} | PASS {p_cnt} · WARN {w_cnt} · FAIL {f_cnt}"
                f_hex = "#DC2626" if f_cnt else ("#D97706" if w_cnt else "#16A34A")
                f_png, fw, fh = _render_label_pill_png(
                    "점검", footer_text, f_hex, is_secondary=True, font_size_pt=6.0, max_chars=48
                )
                f_rect = fitz.Rect(
                    page_rect.x1 - fw - 8,
                    page_rect.y1 - fh - 6,
                    page_rect.x1 - 8,
                    page_rect.y1 - 6,
                )
                page.insert_image(f_rect, stream=f_png, overlay=True)

        out = io.BytesIO()
        doc.save(out, garbage=3, deflate=True)
        return out.getvalue()
    finally:
        doc.close()


def render_pdf_preview_images(pdf_bytes: bytes, dpi: int = 140) -> List[bytes]:
    """Streamlit 웹 미리보기용으로 최종 PDF의 모든 페이지를 PNG 바이트 리스트로 렌더링."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    images: List[bytes] = []
    try:
        for page in doc:
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            images.append(pix.tobytes("png"))
    finally:
        doc.close()
    return images
