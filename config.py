from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
POLICY_FILE_PATH = BASE_DIR / "policy_settings.json"
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR.parent / ".env")

AVAILABLE_GEMINI_MODELS: Tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-carbon",
)
DEFAULT_GEMINI_MODEL: str = "gemini-3.8-flash"
STATUS_COLORS: Dict[str, str] = {
    "PASS": "#16A34A",  # 초록
    "WARN": "#D97706",  # 주황
    "FAIL": "#DC2626",  # 빨강
    "INFO": "#2563EB",  # 파랑
}

STATUS_BG_COLORS: Dict[str, str] = {
    "PASS": "#DCFCE7",
    "WARN": "#FEF3C7",
    "FAIL": "#FEE2E2",
    "INFO": "#DBEAFE",
}

STATUS_LABELS_KO: Dict[str, str] = {
    "PASS": "적합",
    "WARN": "확인필요",
    "FAIL": "오류·위반",
    "INFO": "참고",
}

OVERALL_STATUS_COLORS: Dict[str, str] = {
    "적합": "#16A34A",
    "확인필요": "#D97706",
    "보완·반려권고": "#DC2626",
}

# 한글 직급/호칭 패턴 (이름 중복 제거 시 제거 대상)
KOREAN_TITLES: Tuple[str, ...] = (
    "대표이사",
    "부사장",
    "전무이사",
    "상무이사",
    "본부장",
    "팀장님",
    "실장님",
    "부장님",
    "차장님",
    "과장님",
    "대리님",
    "주임님",
    "사원님",
    "매니저님",
    "책임연구원",
    "선임연구원",
    "수석연구원",
    "주임연구원",
    "연구원",
    "주무관",
    "사무관",
    "팀장",
    "실장",
    "파트장",
    "센터장",
    "소장",
    "국장",
    "원장",
    "이사",
    "상무",
    "전무",
    "사장",
    "회장",
    "부장",
    "차장",
    "과장",
    "대리",
    "주임",
    "사원",
    "선임",
    "책임",
    "수석",
    "프로",
    "매니저",
    "리더",
    "교수",
    "박사",
    "선생",
    "님",
    "씨",
)


@dataclass
class PolicyConfig:
    """사내 출장비 지급기준 설정 (UI 사이드바에서 동적 수정 가능)"""

    fuel_rate_per_km: int = 190
    fuel_min_roundtrip_km: float = 60.0
    meal_per_person_per_day: int = 9000
    lodging_per_person_per_night: int = 60000
    distance_tolerance_km: float = 0.0
    amount_tolerance_krw: int = 0
    allow_taxi: bool = False
    require_departure_arrival_time: bool = True
    require_naver_map_capture: bool = True
    require_parking_receipt: bool = True
    gemini_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
    )
    render_dpi: int = 200
    effective_date_note: str = "2026.04.13 기준"

    def to_dict(self) -> Dict[str, object]:
        return {
            "fuel_rate_per_km": self.fuel_rate_per_km,
            "fuel_min_roundtrip_km": self.fuel_min_roundtrip_km,
            "meal_per_person_per_day": self.meal_per_person_per_day,
            "lodging_per_person_per_night": self.lodging_per_person_per_night,
            "distance_tolerance_km": self.distance_tolerance_km,
            "amount_tolerance_krw": self.amount_tolerance_krw,
            "allow_taxi": self.allow_taxi,
            "require_departure_arrival_time": self.require_departure_arrival_time,
            "require_naver_map_capture": self.require_naver_map_capture,
            "require_parking_receipt": self.require_parking_receipt,
            "gemini_model": self.gemini_model,
            "render_dpi": self.render_dpi,
            "effective_date_note": self.effective_date_note,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "PolicyConfig":
        defaults = cls()
        return cls(
            fuel_rate_per_km=int(data.get("fuel_rate_per_km", defaults.fuel_rate_per_km)),
            fuel_min_roundtrip_km=float(data.get("fuel_min_roundtrip_km", defaults.fuel_min_roundtrip_km)),
            meal_per_person_per_day=int(data.get("meal_per_person_per_day", defaults.meal_per_person_per_day)),
            lodging_per_person_per_night=int(data.get("lodging_per_person_per_night", defaults.lodging_per_person_per_night)),
            distance_tolerance_km=float(data.get("distance_tolerance_km", defaults.distance_tolerance_km)),
            amount_tolerance_krw=int(data.get("amount_tolerance_krw", defaults.amount_tolerance_krw)),
            allow_taxi=bool(data.get("allow_taxi", defaults.allow_taxi)),
            require_departure_arrival_time=bool(
                data.get("require_departure_arrival_time", defaults.require_departure_arrival_time)
            ),
            require_naver_map_capture=bool(
                data.get("require_naver_map_capture", defaults.require_naver_map_capture)
            ),
            require_parking_receipt=bool(
                data.get("require_parking_receipt", defaults.require_parking_receipt)
            ),
            gemini_model=str(data.get("gemini_model", defaults.gemini_model)),
            render_dpi=int(data.get("render_dpi", defaults.render_dpi)),
            effective_date_note=str(data.get("effective_date_note", defaults.effective_date_note)),
        )


def load_saved_policy(path: Optional[Path] = None) -> PolicyConfig:
    """저장된 기준 파일(policy_settings.json)이 있으면 불러오고, 없으면 기본값 반환."""
    target = path or POLICY_FILE_PATH
    if target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return PolicyConfig.from_dict(data)
        except Exception:
            pass
    return PolicyConfig()


def save_policy(policy: PolicyConfig, path: Optional[Path] = None) -> Path:
    """현재 출장비 지급기준을 JSON 파일로 영구 저장."""
    target = path or POLICY_FILE_PATH
    target.write_text(
        json.dumps(policy.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target


def reset_saved_policy(path: Optional[Path] = None) -> PolicyConfig:
    """저장된 기준 파일을 삭제하고 기본값(2026.04.13 기준)을 반환."""
    target = path or POLICY_FILE_PATH
    if target.is_file():
        try:
            target.unlink()
        except Exception:
            pass
    return PolicyConfig()


def get_default_api_key() -> str:
    """환경변수/.env 또는 Streamlit Cloud st.secrets에서 GEMINI_API_KEY를 안전하게 읽는다."""
    env_key = os.getenv("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    try:
        import streamlit as st

        val = st.secrets.get("GEMINI_API_KEY", "")
        if val:
            return str(val).strip()
    except Exception:
        pass
    return ""


def get_app_password() -> str:
    """웹 공개 배포 시 선택적으로 사용하는 접속 비밀번호 (APP_PASSWORD)."""
    env_pw = os.getenv("APP_PASSWORD", "").strip()
    if env_pw:
        return env_pw
    try:
        import streamlit as st

        val = st.secrets.get("APP_PASSWORD", "")
        if val:
            return str(val).strip()
    except Exception:
        pass
    return ""


def hex_to_rgb_float(hex_color: str) -> Tuple[float, float, float]:
    """#RRGGBB -> (r, g, b) in 0.0~1.0"""
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def hex_to_rgb_int(hex_color: str) -> Tuple[int, int, int]:
    """#RRGGBB -> (r, g, b) in 0~255"""
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


@dataclass
class FontPaths:
    regular: Optional[str] = None
    bold: Optional[str] = None
    regular_subfont: int = 0
    bold_subfont: int = 0
    source_name: str = "미발견 (기본 폰트)"


def _candidate_font_paths() -> List[Tuple[str, int]]:
    """OS별 한글 폰트 후보 목록 반환 (경로, ttc subfont index)."""
    local_fonts_dir = BASE_DIR / "fonts"
    candidates: List[Tuple[str, int]] = [
        # 프로젝트 내 번들 폰트 (최우선)
        (str(local_fonts_dir / "NotoSansKR-Regular.ttf"), 0),
        (str(local_fonts_dir / "NanumGothic-Regular.ttf"), 0),
        (str(local_fonts_dir / "NanumGothic.ttf"), 0),
        # macOS (.ttf 우선: ReportLab/PyMuPDF 호환성 최상)
        ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", 0),
        ("/Library/Fonts/NanumGothic.ttf", 0),
        ("/Library/Fonts/NotoSansKR-Regular.ttf", 0),
        (os.path.expanduser("~/Library/Fonts/NotoSansKR-Regular.ttf"), 0),
        (os.path.expanduser("~/Library/Fonts/NanumGothic.ttf"), 0),
        ("/Library/Fonts/Arial Unicode.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
        ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 0),
        # Windows
        ("C:/Windows/Fonts/malgun.ttf", 0),
        ("C:/Windows/Fonts/NanumGothic.ttf", 0),
        ("C:/Windows/Fonts/gulim.ttc", 0),
        ("C:/Windows/Fonts/batang.ttc", 0),
        # Linux
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
        ("/usr/share/fonts/truetype/noto/NotoSansKR-Regular.ttf", 0),
        ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", 0),
        ("/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf", 0),
        ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
    ]
    return candidates


def _candidate_bold_font_paths() -> List[Tuple[str, int]]:
    local_fonts_dir = BASE_DIR / "fonts"
    return [
        (str(local_fonts_dir / "NotoSansKR-Bold.ttf"), 0),
        (str(local_fonts_dir / "NanumGothic-Bold.ttf"), 0),
        (str(local_fonts_dir / "NanumGothicBold.ttf"), 0),
        # macOS
        ("/Library/Fonts/NanumGothicBold.ttf", 0),
        ("/Library/Fonts/NotoSansKR-Bold.ttf", 0),
        (os.path.expanduser("~/Library/Fonts/NotoSansKR-Bold.ttf"), 0),
        (os.path.expanduser("~/Library/Fonts/NanumGothicBold.ttf"), 0),
        ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 2),
        ("/System/Library/Fonts/Supplemental/AppleGothic.ttf", 0),
        # Windows
        ("C:/Windows/Fonts/malgunbd.ttf", 0),
        ("C:/Windows/Fonts/NanumGothicBold.ttf", 0),
        # Linux
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
        ("/usr/share/fonts/truetype/noto/NotoSansKR-Bold.ttf", 0),
        ("/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", 0),
        ("/usr/share/fonts/truetype/nanum/NanumBarunGothicBold.ttf", 0),
        ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 0),
    ]


def find_korean_font(prefer_ttf_only: bool = False) -> FontPaths:
    """
    시스템/번들 한글 폰트를 자동 탐색하여 FontPaths 반환.
    prefer_ttf_only=True 이면 ReportLab 안정성을 위해 .ttf/.otf를 우선 선택하고,
    없을 때만 .ttc를 사용한다.
    """
    reg_candidates = _candidate_font_paths()
    bold_candidates = _candidate_bold_font_paths()

    if prefer_ttf_only:
        reg_ttf = [c for c in reg_candidates if not c[0].lower().endswith(".ttc")]
        reg_ttc = [c for c in reg_candidates if c[0].lower().endswith(".ttc")]
        reg_candidates = reg_ttf + reg_ttc

        bold_ttf = [c for c in bold_candidates if not c[0].lower().endswith(".ttc")]
        bold_ttc = [c for c in bold_candidates if c[0].lower().endswith(".ttc")]
        bold_candidates = bold_ttf + bold_ttc

    regular_path: Optional[str] = None
    regular_idx = 0
    for path, idx in reg_candidates:
        if path and os.path.isfile(path):
            regular_path = path
            regular_idx = idx
            break

    bold_path: Optional[str] = None
    bold_idx = 0
    for path, idx in bold_candidates:
        if path and os.path.isfile(path):
            bold_path = path
            bold_idx = idx
            break

    if bold_path is None:
        bold_path = regular_path
        bold_idx = regular_idx

    source_name = os.path.basename(regular_path) if regular_path else "미발견 (기본 폰트)"
    return FontPaths(
        regular=regular_path,
        bold=bold_path,
        regular_subfont=regular_idx,
        bold_subfont=bold_idx,
        source_name=source_name,
    )


def normalize_person_name(raw: str) -> str:
    """
    직급·호칭·괄호 메모를 제거하여 순수 성명을 반환.
    예: '과장 도현록' -> '도현록', '배정원(팀장)' -> '배정원', '김총무 팀장' -> '김총무'
    """
    if not raw:
        return ""
    s = raw.strip()
    # 괄호 안 설명 제거 (예: 홍길동(경영지원팀) -> 홍길동)
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"\[[^\]]*\]", " ", s)
    # 불필요 특수문자 제거
    s = re.sub(r"[,;/·•|:\n\r\t]+", " ", s).strip()
    if not s:
        return ""

    # 의미 없는 표현 제외
    skip_words = {"없음", "없음.", "해당없음", "단독", "본인", "미기재", "-", "—", "n/a", "none", "null"}
    if s.lower() in skip_words:
        return ""

    tokens = [t.strip() for t in s.split() if t.strip()]
    cleaned_tokens: List[str] = []
    for tok in tokens:
        if tok.lower() in skip_words:
            continue
        if tok in KOREAN_TITLES:
            continue
        # 접미 호칭 제거 (예: '홍길동님', '김철수과장')
        t = tok
        for title in KOREAN_TITLES:
            if len(t) > len(title) and t.endswith(title) and len(t) - len(title) >= 2:
                t = t[: -len(title)]
                break
        # 접두 직급 제거 (예: '과장도현록')
        for title in KOREAN_TITLES:
            if len(t) > len(title) and t.startswith(title) and len(t) - len(title) >= 2:
                t = t[len(title) :]
                break
        # 순수 숫자나 영문 1글자 등 노이즈 제외
        if re.fullmatch(r"\d+(명|인)?", t):
            continue
        if t and t not in KOREAN_TITLES:
            cleaned_tokens.append(t)

    if not cleaned_tokens:
        return ""
    # 한글 이름 패턴(2~4자) 우선 반환
    for tok in cleaned_tokens:
        if re.fullmatch(r"[가-힣]{2,4}", tok):
            return tok
    return cleaned_tokens[-1]


def parse_people_names(
    applicant_name: Optional[str],
    companions_raw: Optional[str],
    companion_names: Optional[List[str]] = None,
) -> List[str]:
    """
    기안자 성명 + 동행자란 텍스트/리스트에서 중복을 제거한 고유 인원 목록 반환.
    예: applicant='도현록', companions_raw='팀장 배정원, 과장 도현록' -> ['도현록', '배정원']
    """
    result: List[str] = []
    seen = set()

    def _add(raw_item: str) -> None:
        name = normalize_person_name(raw_item)
        if name and name not in seen:
            seen.add(name)
            result.append(name)

    if applicant_name:
        _add(applicant_name)

    if companion_names:
        for nm in companion_names:
            if nm:
                _add(nm)

    if companions_raw:
        # "외 1명" 같은 모호한 표현은 이름 리스트에 넣지 않음
        cleaned_raw = re.sub(r"외\s*\d+\s*명", "", companions_raw)
        # 쉼표, 슬래시, 가운뎃점, 줄바꿈, '및' 등으로 분리
        parts = re.split(r"[,;/·•|\n\r]+|\s+및\s+|\s+와\s+|\s+과\s+", cleaned_raw)
        for part in parts:
            part = part.strip()
            if not part:
                continue
            # 공백으로 여러 '직급 이름'이 붙어있는 경우 처리 (예: '팀장 배정원 과장 도현록')
            words = part.split()
            if len(words) >= 4:
                # 2개씩 묶어서 시도
                for i in range(0, len(words), 2):
                    chunk = " ".join(words[i : i + 2])
                    _add(chunk)
            else:
                _add(part)

    return result
