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


def _rect_iou(a: fitz.Rect, b: fitz.Rect) -> float:
    inter = a & b
    if inter.is_empty:
        return 0.0
    i_area = inter.width * inter.height
    u_area = (a.width * a.height) + (b.width * b.height) - i_area
    return (i_area / u_area) if u_area > 0 else 0.0


def _collect_visual_box_candidates(page: fitz.Page) -> List[fitz.Rect]:
    """
    페이지 내 실제 임베디드 이미지 영역(네이버 지도·스캔 영수증)과
    외곽 테두리 사각형(하이패스/KTX 영수증 박스)을 수집한다.
    """
    pr = page.rect
    cands: List[fitz.Rect] = []

    # 1) 임베디드 이미지 Rect (예: 네이버 지도 캡처, 하이패스 스캔 이미지)
    try:
        for img_info in page.get_images(full=True):
            xref = img_info[0]
            for r in page.get_image_rects(xref):
                if r.width >= 60 and r.height >= 50 and r.width <= pr.width * 0.98 and r.height <= pr.height * 0.98:
                    cands.append(fitz.Rect(r))
    except Exception:
        pass

    # 2) 벡터 사각형 테두리 (예: KORAIL 영수증 테두리, 하이패스 격자 셀)
    try:
        for dr in page.get_drawings():
            r = dr.get("rect")
            if r is None:
                continue
            fr = fitz.Rect(r)
            # 페이지 전체 배경 박스나 너무 얇은 선 제외
            if 70 <= fr.width <= pr.width * 0.94 and 60 <= fr.height <= pr.height * 0.88:
                cands.append(fr)
    except Exception:
        pass

    # 중복 거의 동일한 Rect 제거
    dedup: List[fitz.Rect] = []
    for c in cands:
        if not any(_rect_iou(c, existing) > 0.92 for existing in dedup):
            dedup.append(c)
    return dedup


def _snap_rect_to_visual_box(
    approx_rect: Optional[fitz.Rect],
    candidates: List[fitz.Rect],
    min_iou: float = 0.30,
) -> Optional[fitz.Rect]:
    """
    AI가 뽑은 영수증/지도 bbox가 약간 밀리거나 크기가 어긋날 때,
    페이지 내 실제 이미지/테두리 Rect 중 IoU가 가장 높은 박스에 정확히 스냅한다.
    """
    if approx_rect is None or not candidates:
        return approx_rect

    best_r: Optional[fitz.Rect] = None
    best_score = min_iou
    approx_area = max(1.0, approx_rect.width * approx_rect.height)

    for c in candidates:
        iou = _rect_iou(approx_rect, c)
        if iou <= min_iou:
            continue
        # 크기가 지나치게 다른 외곽 컨테이너(예: 4칸 전체를 묶은 큰 테두리)는 패널티
        ratio = (c.width * c.height) / approx_area
        if ratio > 2.6 or ratio < 0.38:
            continue
        if iou > best_score:
            best_score = iou
            best_r = c

    return best_r if best_r is not None else approx_rect


def _snap_rect_to_text(
    page: fitz.Page,
    approx_rect: Optional[fitz.Rect],
    search_terms: List[str],
    padding: float = 2.2,
) -> Optional[fitz.Rect]:
    """
    텍스트 레이어가 있는 PDF 페이지의 경우 search_terms를 검색해
    실제 인쇄 텍스트 좌표로 정확히 스냅 보정한다.
    (search_for() 외에 공백/쉼표를 정규화한 words 매칭 폴백도 함께 수행)
    """
    if not search_terms:
        return approx_rect

    # 페이지 words 캐시용 (search_for 실패 시 폴백)
    words_cache: Optional[List[Tuple[float, float, float, float, str]]] = None

    def _norm(s: str) -> str:
        return "".join(ch for ch in (s or "") if ch.isalnum() or "가" <= ch <= "힣").lower()

    best_rect: Optional[fitz.Rect] = None
    for raw_term in search_terms:
        term = (raw_term or "").strip()
        if len(term) < 2:
            continue
        hits: List[fitz.Rect] = []
        try:
            hits = list(page.search_for(term, quads=False) or [])
        except Exception:
            hits = []

        # search_for 실패 시 words 기반 정규화 매칭 (예: "13,900" vs "13, 900" / 특수 공백)
        if not hits:
            nt = _norm(term)
            if len(nt) >= 2:
                if words_cache is None:
                    try:
                        words_cache = [(w[0], w[1], w[2], w[3], w[4]) for w in (page.get_text("words") or []) if len(w) >= 5]
                    except Exception:
                        words_cache = []
                for x0, y0, x1, y1, wtxt in words_cache:
                    nw = _norm(wtxt)
                    # 숫자 검색어("204")는 정확 일치(또는 "204km") 우선, 일반 문자열은 부분 포함 허용
                    if nt.isdigit():
                        digits = "".join(ch for ch in nw if ch.isdigit())
                        if digits == nt:
                            hits.append(fitz.Rect(x0, y0, x1, y1))
                    elif nt in nw:
                        hits.append(fitz.Rect(x0, y0, x1, y1))

        if not hits:
            continue

        term_best: Optional[fitz.Rect] = None
        term_best_dist = float("inf")
        for hit in hits:
            if approx_rect is None:
                term_best = hit
                term_best_dist = 0.0
                break
            d = _rects_distance(hit, approx_rect)
            if d < term_best_dist and (len(hits) == 1 or d < 450.0):
                term_best_dist = d
                term_best = hit

        if term_best is not None:
            best_rect = term_best
            break

    if best_rect is not None:
        return fitz.Rect(
            best_rect.x0 - padding - 0.5,
            best_rect.y0 - padding,
            best_rect.x1 + padding + 2.0,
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
    other_boxes: Optional[List[fitz.Rect]] = None,
    fallback_index: int = 0,
    prefer_right_edge: bool = False,
) -> Tuple[Optional[fitz.Rect], bool]:
    """
    라벨 겹침뿐 아니라 인접 하이라이트 박스(other_boxes) 가림까지 피하는 배치.
    반환: (rect, is_clean_spot). 주변에 깔끔한 빈 공간이 없으면 (None, False) 반환.
    """
    margin = 4.0
    avoid_boxes = list(other_boxes or [])

    def _clamp(x: float, y: float) -> fitz.Rect:
        x = max(page_rect.x0 + margin, min(page_rect.x1 - pill_w - margin, x))
        y = max(page_rect.y0 + margin, min(page_rect.y1 - pill_h - margin, y))
        return fitz.Rect(x, y, x + pill_w, y + pill_h)

    def _is_clear(cand: fitz.Rect, check_boxes: bool) -> bool:
        if any(cand.intersects(p) for p in placed_labels):
            return False
        if check_boxes and any(cand.intersects(b) for b in avoid_boxes):
            return False
        return True

    if prefer_right_edge:
        candidates = [
            (anchor_rect.x1 + 3.0, anchor_rect.y0 + (anchor_rect.height - pill_h) / 2.0),
            (anchor_rect.x0 - pill_w - 3.0, anchor_rect.y0 + (anchor_rect.height - pill_h) / 2.0),
            (anchor_rect.x0, anchor_rect.y0 - pill_h - 1.5),
            (anchor_rect.x1 - pill_w, anchor_rect.y0 - pill_h - 1.5),
            (anchor_rect.x0, anchor_rect.y1 + 1.5),
        ]
    else:
        candidates = [
            (anchor_rect.x0, anchor_rect.y0 - pill_h - 1.8),  # 박스 좌상단 위
            (anchor_rect.x1 - pill_w, anchor_rect.y0 - pill_h - 1.8),  # 박스 우상단 위
            (anchor_rect.x0, anchor_rect.y1 + 1.8),  # 박스 좌하단 아래
            (anchor_rect.x1 - pill_w, anchor_rect.y1 + 1.8),  # 박스 우하단 아래
            (anchor_rect.x1 + 3.0, anchor_rect.y0),  # 박스 우측
            (anchor_rect.x0 - pill_w - 3.0, anchor_rect.y0),  # 박스 좌측
        ]

    # 1순위: 다른 라벨도, 다른 하이라이트 박스도 전혀 가리지 않는 위치
    for cx, cy in candidates:
        cand = _clamp(cx, cy)
        if _is_clear(cand, check_boxes=True):
            return cand, True

    return None, False


ANNOTATOR_VERSION = "v2.5 (distance_bbox split)"


def _place_mini_tag(
    target_rect: fitz.Rect,
    tag_w: float,
    tag_h: float,
    page_rect: fitz.Rect,
    placed_labels: List[fitz.Rect],
    other_boxes: Optional[List[fitz.Rect]] = None,
) -> fitz.Rect:
    """밀집 표 셀의 모서리에 숫자/텍스트를 최소화해 붙이는 초소형 번호 배지(#1, #4...)."""
    margin = 2.0
    avoid_boxes = list(other_boxes or [])

    def _clamp(x: float, y: float) -> fitz.Rect:
        x = max(page_rect.x0 + margin, min(page_rect.x1 - tag_w - margin, x))
        y = max(page_rect.y0 + margin, min(page_rect.y1 - tag_h - margin, y))
        return fitz.Rect(x, y, x + tag_w, y + tag_h)

    candidates = [
        (target_rect.x0 - tag_w - 3.0, target_rect.y0 + (target_rect.height - tag_h) / 2.0),  # 좌측 바깥 중앙 (세로 적층 표 최적)
        (target_rect.x1 + 3.0, target_rect.y0 + (target_rect.height - tag_h) / 2.0),  # 우측 바깥 중앙
        (target_rect.x0, target_rect.y0 - tag_h - 3.0),  # 좌상단 바로 위
        (target_rect.x1 - tag_w, target_rect.y0 - tag_h - 3.0),  # 우상단 바로 위
        (target_rect.x0, target_rect.y1 + 3.0),  # 좌하단 바로 아래
        (target_rect.x1 - tag_w, target_rect.y1 + 3.0),  # 우하단 바로 아래
        (target_rect.x0 - tag_w - 3.0, target_rect.y0 - tag_h - 3.0),  # 좌상단 대각
        (target_rect.x1 + 3.0, target_rect.y0 - tag_h - 3.0),  # 우상단 대각
    ]

    def _clear(c: fitz.Rect, check_boxes: bool) -> bool:
        pad = fitz.Rect(c.x0 - 1.8, c.y0 - 1.8, c.x1 + 1.8, c.y1 + 1.8)
        if any(pad.intersects(p) for p in placed_labels):
            return False
        if check_boxes and any(c.intersects(b) for b in avoid_boxes):
            return False
        return True

    # 1순위: 다른 라벨 + 다른 박스 모두 안 겹침
    for cx, cy in candidates:
        cand = _clamp(cx, cy)
        if _clear(cand, check_boxes=True):
            return cand

    # 2순위: 다른 라벨만이라도 절대 안 겹침
    for cx, cy in candidates:
        cand = _clamp(cx, cy)
        if _clear(cand, check_boxes=False):
            return cand

    # 3순위: 위/아래/좌/우 단계적 오프셋 탐색 (라벨 간 겹침 0% 보장)
    base_x = target_rect.x0
    base_y = target_rect.y0 - tag_h - 3.0
    for step in range(1, 14):
        for dx, dy in (
            (0, -step * (tag_h + 3.0)),
            (0, step * (tag_h + 3.0)),
            (step * (tag_w + 3.0), 0),
            (-step * (tag_w + 3.0), 0),
        ):
            cand = _clamp(base_x + dx, base_y + dy)
            if _clear(cand, check_boxes=False):
                return cand
    return _clamp(target_rect.x0, target_rect.y0 - tag_h - 3.0)


def _draw_callout_legend_panel(
    page: fitz.Page,
    legend_items: List[Tuple[str, str, str, str]],
    footer_y_top: float,
) -> None:
    """
    밀집된 표 내부라 라벨이 겹칠 수 있는 항목들을 페이지 하단 여백에
    깔끔한 다열(wrap) 배지 패널로 모아 출력한다.
    legend_items: [(tag_id, status, short_label, color_hex), ...]
    """
    if not legend_items:
        return
    page_rect = page.rect
    pad_x = 12.0
    gap_x = 6.0
    gap_y = 4.0
    max_w = page_rect.width - pad_x * 2

    # 태그 번호 순 정렬 (#1, #2, ...)
    def _sort_key(item: Tuple[str, str, str, str]) -> int:
        digits = "".join(ch for ch in item[0] if ch.isdigit())
        return int(digits) if digits else 999

    ordered = sorted(legend_items, key=_sort_key)

    rendered = []
    for tag_id, status, short_label, color_hex in ordered:
        png_b, pw, ph = _render_label_pill_png(
            f"{tag_id} {status}",
            short_label,
            color_hex,
            is_secondary=False,
            font_size_pt=6.2,
            max_chars=32,
        )
        rendered.append((png_b, pw, ph))

    # 행 단위 자동 줄바꿈 레이아웃 계산
    rows: List[List[Tuple[bytes, float, float]]] = []
    cur_row: List[Tuple[bytes, float, float]] = []
    cur_w = 0.0
    for item in rendered:
        iw = item[1]
        needed = iw if not cur_row else (cur_w + gap_x + iw)
        if cur_row and needed > max_w - 10.0:
            rows.append(cur_row)
            cur_row = [item]
            cur_w = iw
        else:
            cur_row.append(item)
            cur_w = needed
    if cur_row:
        rows.append(cur_row)

    row_heights = [max(it[2] for it in r) for r in rows]
    panel_inner_h = sum(row_heights) + gap_y * max(0, len(rows) - 1)
    header_h = 11.0
    panel_h = panel_inner_h + header_h + 10.0
    panel_y1 = footer_y_top - 5.0
    panel_y0 = max(page_rect.y0 + 10.0, panel_y1 - panel_h)
    panel_rect = fitz.Rect(page_rect.x0 + pad_x, panel_y0, page_rect.x1 - pad_x, panel_y1)

    # 연한 배경 카드 + 테두리
    page.draw_rect(
        panel_rect,
        color=hex_to_rgb_float("#CBD5E1"),
        fill=hex_to_rgb_float("#F8FAFC"),
        fill_opacity=0.94,
        stroke_opacity=0.95,
        width=0.9,
        overlay=True,
    )

    # 상단 작은 헤더 라벨
    hdr_png, hw, hh = _render_label_pill_png(
        "안내", "표 겹침 방지 자동 정리 (번호와 위 색깔 박스 1:1 매칭)", "#334155",
        is_secondary=True, font_size_pt=5.4, max_chars=44,
    )
    page.insert_image(
        fitz.Rect(panel_rect.x0 + 5, panel_rect.y0 + 3, panel_rect.x0 + 5 + hw, panel_rect.y0 + 3 + hh),
        stream=hdr_png,
        overlay=True,
    )

    y_cur = panel_rect.y0 + max(header_h, hh) + 6.0
    for row, rh in zip(rows, row_heights):
        x_cur = panel_rect.x0 + 5.0
        for png_b, pw, ph in row:
            r = fitz.Rect(x_cur, y_cur, x_cur + pw, y_cur + ph)
            page.insert_image(r, stream=png_b, overlay=True)
            x_cur += pw + gap_x
        y_cur += rh + gap_y


def annotate_pdf(pdf_bytes: bytes, findings: List[CheckFinding]) -> bytes:
    """
    원본 PDF 각 페이지 위에 PASS(초록)/WARN(주황)/FAIL(빨강) 반투명 박스 +
    번호 배지(#1, #2...) + 짧은 한글 라벨을 직접 마킹하여 바이트로 반환.
    밀집된 표 내부에서는 텍스트/숫자를 가리지 않도록 초소형 번호 배지(#1, #4...)만 붙이고,
    전체 라벨은 페이지 하단 여백 패널에 깔끔하게 정리한다.
    """
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        by_page_primary: Dict[int, List[CheckFinding]] = {}
        by_page_linked: Dict[int, List[Tuple[CheckFinding, object, int]]] = {}

        for f in findings:
            p_num = max(1, min(len(doc), f.page))
            by_page_primary.setdefault(p_num, []).append(f)
            for idx_l, la in enumerate(f.linked_annotations, start=1):
                lp = max(1, min(len(doc), la.page))
                by_page_linked.setdefault(lp, []).append((f, la, idx_l))

        for page_idx in range(len(doc)):
            page_num = page_idx + 1
            page = doc[page_idx]
            page_rect = page.rect
            placed_labels: List[fitz.Rect] = []
            fallback_slot = 0
            legend_items: List[Tuple[str, str, str, str]] = []

            # 페이지 하단 요약 배너 자리 미리 예약
            footer_top = page_rect.y1 - 24.0

            # 0) 페이지 내 모든 박스 좌표 먼저 계산 (서로 가리지 않게 충돌 검사용)
            # - 보조 증빙(linked_items: 지도 캡처/하이패스/KTX 영수증)은 페이지 내 실제 이미지/테두리 Rect에 스냅!
            # - 본문 항목(primary_items)은 텍스트 레이어 좌표에 정밀 스냅!
            visual_boxes = _collect_visual_box_candidates(page)

            linked_items = by_page_linked.get(page_num, [])
            resolved_linked: List[Tuple[CheckFinding, object, int, Optional[fitz.Rect]]] = []
            for finding, la, sub_idx in linked_items:
                approx_rect = _bbox_to_pdf_rect(la.bbox, page_rect) if la.bbox else None
                if approx_rect is not None:
                    target_rect = _snap_rect_to_visual_box(approx_rect, visual_boxes, min_iou=0.25)
                else:
                    target_rect = _snap_rect_to_text(page, None, la.search_terms)
                resolved_linked.append((finding, la, sub_idx, target_rect))

            primary_items = by_page_primary.get(page_num, [])
            draw_order = sorted(
                primary_items,
                key=lambda x: {"PASS": 0, "WARN": 1, "FAIL": 2}.get(x.status, 0),
            )
            resolved_primary: List[Tuple[CheckFinding, Optional[fitz.Rect]]] = []
            for finding in draw_order:
                approx_rect = _bbox_to_pdf_rect(finding.bbox, page_rect) if finding.bbox else None
                # 큰 영수증/카드 영역(>=120pt × >=100pt)은 내부 단어로 쪼개지 않고 실제 이미지/테두리 박스에 스냅
                if approx_rect is not None and approx_rect.width >= 120 and approx_rect.height >= 100:
                    target_rect = _snap_rect_to_visual_box(approx_rect, visual_boxes, min_iou=0.25)
                else:
                    target_rect = _snap_rect_to_text(page, approx_rect, finding.search_terms)
                resolved_primary.append((finding, target_rect))

            all_target_boxes = [r for _, _, _, r in resolved_linked if r is not None] + [
                r for _, r in resolved_primary if r is not None
            ]

            # 1) 연결된 보조 증빙 마킹 먼저 (얇은 점선/반투명)
            for finding, la, sub_idx, target_rect in resolved_linked:
                if target_rect is None:
                    continue
                color_hex = STATUS_COLORS.get(finding.status, "#2563EB")
                rgb = hex_to_rgb_float(color_hex)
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
                    tag_str, lbl_str, color_hex, is_secondary=True, font_size_pt=6.4
                )
                other_b = [b for b in all_target_boxes if b != target_rect]
                pill_rect, ok = _find_non_overlapping_pos(
                    target_rect, pw, ph, page_rect, placed_labels, other_b, fallback_slot
                )
                if not ok or pill_rect is None:
                    mini_b, mw, mh = _render_label_pill_png(
                        tag_str, "", color_hex, is_secondary=True, font_size_pt=5.6
                    )
                    pill_rect = _place_mini_tag(target_rect, mw, mh, page_rect, placed_labels)
                    page.insert_image(pill_rect, stream=mini_b, overlay=True)
                else:
                    page.insert_image(pill_rect, stream=png_bytes, overlay=True)
                placed_labels.append(pill_rect)
                fallback_slot += 1

            # 2) 주요 점검 항목 마킹 (선명한 테두리 + 투명도 0.14)
            # 동일 페이지에 서로 가까운 박스가 많으면(밀집 표) 긴 라벨은 하단 패널로 보내 가독성 극대화
            for finding, target_rect in resolved_primary:
                color_hex = STATUS_COLORS.get(finding.status, "#2563EB")
                rgb = hex_to_rgb_float(color_hex)
                tag_str = f"{finding.tag_id} {finding.status}"
                lbl_str = finding.short_label

                if target_rect is not None:
                    page.draw_rect(
                        target_rect,
                        color=rgb,
                        fill=rgb,
                        fill_opacity=0.13,
                        stroke_opacity=0.95,
                        width=1.6,
                        overlay=True,
                    )

                    # 밀집 여부 판단: 근처(32pt 이내)에 다른 박스가 1개 이상 있거나 아주 좁은 표 셀(<95pt × <55pt)인 경우
                    other_b = [b for b in all_target_boxes if b != target_rect]
                    near_zone = fitz.Rect(
                        target_rect.x0 - 30,
                        target_rect.y0 - 24,
                        target_rect.x1 + 30,
                        target_rect.y1 + 24,
                    )
                    has_neighbor = any(b.intersects(near_zone) for b in other_b)
                    is_tiny_cell = target_rect.width < 110 and target_rect.height < 55
                    is_table_row = target_rect.width >= 300 and target_rect.height <= 42

                    # 1차: 밀집되지 않은 독립 영역은 전체 배지를 바로 옆에 표시 시도
                    placed_clean = False
                    if not has_neighbor and not is_tiny_cell:
                        png_bytes, pw, ph = _render_label_pill_png(
                            tag_str, lbl_str, color_hex, is_secondary=False, font_size_pt=6.8
                        )
                        cand_rect, ok = _find_non_overlapping_pos(
                            target_rect,
                            pw,
                            ph,
                            page_rect,
                            placed_labels,
                            other_b,
                            fallback_slot,
                            prefer_right_edge=is_table_row,
                        )
                        if ok and cand_rect is not None:
                            page.insert_image(cand_rect, stream=png_bytes, overlay=True)
                            placed_labels.append(cand_rect)
                            placed_clean = True

                    # 2차: 밀집 표 셀 / 겹침 우려 영역 -> 초소형 '#N' 태그만 모서리에 붙이고 전체 문구는 하단 패널에 정리!
                    if not placed_clean:
                        mini_png, mw, mh = _render_label_pill_png(
                            finding.tag_id, "", color_hex, is_secondary=False, font_size_pt=5.6
                        )
                        mini_rect = _place_mini_tag(target_rect, mw, mh, page_rect, placed_labels, other_b)
                        page.insert_image(mini_rect, stream=mini_png, overlay=True)
                        placed_labels.append(mini_rect)
                        legend_items.append((finding.tag_id, finding.status, lbl_str, color_hex))
                else:
                    # 좌표가 없는 항목은 하단 패널에 깔끔하게 모아서 표시
                    legend_items.append((finding.tag_id, finding.status, lbl_str, color_hex))

                fallback_slot += 1

            # 3) 밀집 항목이 있으면 페이지 하단 여백에 겹침 없는 정리 패널 출력
            if legend_items:
                _draw_callout_legend_panel(page, legend_items, footer_top)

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


def inspect_pdf_snap_debug(pdf_bytes: bytes, findings: List[CheckFinding]) -> Dict[str, object]:
    """디버그용: 페이지별 텍스트/이미지/드로잉 수와 각 항목의 스냅 결과를 반환."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        pages_info = []
        for idx, page in enumerate(doc):
            pages_info.append(
                {
                    "page": idx + 1,
                    "rect": [round(page.rect.x0, 1), round(page.rect.y0, 1), round(page.rect.x1, 1), round(page.rect.y1, 1)],
                    "mediabox": [round(page.mediabox.x0, 1), round(page.mediabox.y0, 1), round(page.mediabox.x1, 1), round(page.mediabox.y1, 1)],
                    "cropbox": [round(page.cropbox.x0, 1), round(page.cropbox.y0, 1), round(page.cropbox.x1, 1), round(page.cropbox.y1, 1)],
                    "rotation": page.rotation,
                    "text_chars": len((page.get_text("text") or "").strip()),
                    "image_count": len(page.get_images(full=True)),
                    "visual_box_candidates": len(_collect_visual_box_candidates(page)),
                }
            )
        items_info = []
        for f in findings:
            p_num = max(1, min(len(doc), f.page))
            page = doc[p_num - 1]
            approx = _bbox_to_pdf_rect(f.bbox, page.rect) if f.bbox else None
            snapped = _snap_rect_to_text(page, approx, f.search_terms) if f.search_terms else approx
            items_info.append(
                {
                    "tag": f.tag_id,
                    "page": f.page,
                    "title": f.title,
                    "search_terms": f.search_terms,
                    "text_hit": bool(snapped != approx),
                    "approx_rect": [round(approx.x0, 1), round(approx.y0, 1), round(approx.x1, 1), round(approx.y1, 1)] if approx else None,
                    "final_rect": [round(snapped.x0, 1), round(snapped.y0, 1), round(snapped.x1, 1), round(snapped.y1, 1)] if snapped else None,
                }
            )
        return {"version": ANNOTATOR_VERSION, "pages": pages_info, "findings": items_info}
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
