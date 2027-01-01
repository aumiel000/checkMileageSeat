import html as html_lib
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple
import requests

logger = logging.getLogger("roamile_fetcher")

BASE_URL = "https://www.roamile.com/"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

CABIN_MAP = {
    "business": "O",
    "prestige": "O",
    "first": "A",
    "economy": "X",
    "upgrade": "Z",
}


def parse_korean_time(text: str) -> str:
    """'오전 09:55' / '오후 06:00' / '14:30' 문자열을 24시간 HH:MM 형식으로 변환합니다."""
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = " ".join(clean.split())

    m = re.search(r"(오전|오후)\s*(\d{1,2}):(\d{2})", clean)
    if m:
        ampm, h_str, m_str = m.group(1), m.group(2), m.group(3)
        h = int(h_str)
        if ampm == "오후" and h < 12:
            h += 12
        elif ampm == "오전" and h == 12:
            h = 0
        return f"{h:02d}:{m_str}"

    m2 = re.search(r"\b(\d{2}):(\d{2})\b", clean)
    if m2:
        return f"{m2.group(1)}:{m2.group(2)}"

    return ""


class RoamileFetcher:
    """로마일(roamile.com) 공개 검색 페이지에서 대한항공 보너스 좌석을 정중하게 조회합니다."""

    def __init__(self, timeout: int = 15, page_delay_sec: float = 2.5, max_pages: int = 8):
        self.timeout = timeout
        self.page_delay_sec = page_delay_sec
        self.max_pages = max_pages
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9"})
        self._rate_limited = False

    def _parse_page_rows(
        self,
        body: str,
        expected_dep: str,
        expected_arr: str,
        clean_ym: str,
    ) -> Tuple[List[Dict[str, Any]], str, bool]:
        """HTML 내 <article class="inventory-row"> 항목을 파싱합니다."""
        rows = re.findall(r'<article class="inventory-row">(.*?)</article>', body, re.S)
        parsed: List[Dict[str, Any]] = []
        last_checked = ""

        for row_html in rows:
            # 대한항공(koreanair) 항목만 추출
            if 'data-analytics-param-provider="koreanair"' not in row_html and "대한항공" not in row_html:
                continue

            sel_match = re.search(
                r'selected=([A-Z]{3})\.([A-Z]{3})\.(\d{4}-\d{2}-\d{2})\.([^.&"\'\\]+)\.([a-zA-Z]+)',
                row_html,
            )
            if not sel_match:
                continue

            dep, arr, date_hyphen, flight_no, cabin_raw = sel_match.groups()
            dep = dep.upper()
            arr = arr.upper()
            if dep != expected_dep or arr != expected_arr:
                continue

            date_str = date_hyphen.replace("-", "")
            if not date_str.startswith(clean_ym):
                continue

            booking_class = CABIN_MAP.get(cabin_raw.lower(), "")
            if not booking_class:
                continue

            # 출발 시각 파싱 (data-label="날짜" 셀)
            date_cell_match = re.search(r'data-label="날짜"[^>]*>(.*?)</span>', row_html, re.S)
            dep_time = parse_korean_time(date_cell_match.group(1) if date_cell_match else row_html)

            # 확인 시각 (title="2027. 01. 01. 14:01 KST")
            if not last_checked:
                ts_match = re.search(r'title="(\d{4}\.\s*\d{2}\.\s*\d{2}\.\s*\d{2}:\d{2}\s*KST)"', row_html)
                if ts_match:
                    raw_ts = ts_match.group(1)
                    nums = re.findall(r"\d+", raw_ts)
                    if len(nums) >= 5:
                        last_checked = f"{nums[0]}-{nums[1]}-{nums[2]} {nums[3]}:{nums[4]} (KST)"

            parsed.append(
                {
                    "date": date_str,
                    "departure": dep,
                    "arrival": arr,
                    "flight_number": html_lib.unescape(flight_no).strip() or "-",
                    "departure_time": dep_time,
                    "booking_class": booking_class,
                    "available": True,
                    "source": "roamile",
                }
            )

        has_next = bool(re.search(r'aria-label="다음|>다음<|page=\d+"[^>]*>다음', body))
        return parsed, last_checked, has_next

    def fetch_month_seats(
        self,
        dep: str,
        arr: str,
        year_month: str,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        특정 노선(dep -> arr) 및 월(YYYYMM)의 보너스 좌석을 roamile.com 공개 검색에서 조회합니다.
        HTTP 429/403 응답 시 재시도/우회 없이 즉시 중단합니다.
        """
        clean_dep = dep.strip().upper()
        clean_arr = arr.strip().upper()
        clean_ym = year_month.replace("-", "").strip()
        ym_hyphen = f"{clean_ym[:4]}-{clean_ym[4:6]}"

        meta: Dict[str, Any] = {
            "source": "roamile",
            "source_name": "로마일 (roamile.com)",
            "source_url": f"{BASE_URL}?mileageScope=koreanair&origin={clean_dep}&destination={clean_arr}&month={ym_hyphen}&cabin=all&minSeats=1",
            "collected_at": "",
            "ok": False,
        }

        if self._rate_limited:
            logger.warning("roamile.com 속도 제한(429)이 감지되어 추가 요청을 건너뜁니다.")
            return [], meta

        all_items: List[Dict[str, Any]] = []
        seen_keys = set()

        for page_num in range(1, self.max_pages + 1):
            params = {
                "mileageScope": "koreanair",
                "origin": clean_dep,
                "destination": clean_arr,
                "month": ym_hyphen,
                "cabin": "all",
                "minSeats": "1",
                "page": str(page_num),
            }
            try:
                resp = self.session.get(BASE_URL, params=params, timeout=self.timeout)
            except Exception as e:
                logger.warning(f"roamile.com 요청 오류 ({clean_dep}->{clean_arr} p{page_num}): {e}")
                break

            if resp.status_code in (403, 429):
                self._rate_limited = True
                logger.warning(f"roamile.com HTTP {resp.status_code} 감지됨 - 안전을 위해 즉시 중단합니다.")
                break

            if resp.status_code != 200:
                logger.warning(f"roamile.com HTTP {resp.status_code} ({clean_dep}->{clean_arr} p{page_num})")
                break

            meta["ok"] = True
            page_items, checked_ts, has_next = self._parse_page_rows(resp.text, clean_dep, clean_arr, clean_ym)
            if checked_ts and not meta["collected_at"]:
                meta["collected_at"] = checked_ts

            new_on_page = 0
            for item in page_items:
                k = (item["date"], item["flight_number"], item["departure_time"], item["booking_class"])
                if k not in seen_keys:
                    seen_keys.add(k)
                    all_items.append(item)
                    new_on_page += 1

            # 현재 페이지에 다음 페이지 링크가 없거나 새 항목이 없으면 종료
            if not has_next or new_on_page == 0:
                break

            # 다음 페이지 존재 여부 확인 (page={page_num + 1} 링크 확인)
            if f"page={page_num + 1}" not in resp.text:
                break

            time.sleep(self.page_delay_sec)

        return all_items, meta
