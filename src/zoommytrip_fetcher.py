import logging
from typing import Any, Dict, List, Optional, Tuple
import requests

logger = logging.getLogger("zoommytrip_fetcher")

INDEX_URL = "https://zoommytrip.kr/data/index.json"
AWARD_CHART_URL = "https://zoommytrip.kr/data/award_chart.json"
USER_AGENT = "checkMileageSeat/1.0 (+https://github.com/aumiel000/checkMileageSeat)"

# 공항코드 -> zoommytrip 대륙 키 매핑
AIRPORT_TO_CONTINENT: Dict[str, str] = {
    # 일본
    "NRT": "japan", "HND": "japan", "KIX": "japan", "FUK": "japan", "CTS": "japan", "OKA": "japan",
    # 아시아 / 괌
    "BKK": "asia", "DAD": "asia", "SIN": "asia", "DPS": "asia", "GUM": "asia",
    "TPE": "asia", "HKG": "asia", "CEB": "asia", "HAN": "asia", "SGN": "asia",
    # 북미 / 하와이
    "ATL": "north_america", "BOS": "north_america", "DFW": "north_america", "EWR": "north_america",
    "HNL": "north_america", "IAD": "north_america", "JFK": "north_america", "LAS": "north_america",
    "LAX": "north_america", "ORD": "north_america", "SEA": "north_america", "SFO": "north_america",
    "YVR": "north_america", "YYZ": "north_america",
    # 유럽 / 이스탄불
    "AMS": "europe", "BCN": "europe", "BUD": "europe", "CDG": "europe", "FCO": "europe",
    "FRA": "europe", "IST": "europe", "LHR": "europe", "LIS": "europe", "MAD": "europe",
    "MXP": "europe", "PRG": "europe", "VIE": "europe", "ZRH": "europe",
    # 대양주
    "AKL": "oceania", "BNE": "oceania", "MEL": "oceania", "SYD": "oceania",
}


def _is_seat_available(val: Any) -> bool:
    """zoommytrip 좌석 값('O' 또는 양수)이 예약 가능 상태인지 판별합니다."""
    if val is None or val is False:
        return False
    if isinstance(val, str):
        v = val.strip().upper()
        if v == "O":
            return True
        try:
            return int(v) > 0
        except ValueError:
            return False
    if isinstance(val, (int, float)):
        return val > 0
    return False


def _format_iso_kst(ts: Optional[str]) -> str:
    """ISO 시각 문자열을 읽기 좋은 KST 문자열로 포맷합니다."""
    if not ts:
        return ""
    # 예: 2027-01-01T04:48:53+09:00 -> 2027-01-01 04:48 (KST)
    clean = ts.replace("T", " ")
    if "+" in clean:
        clean = clean.split("+", 1)[0]
    if len(clean) >= 16:
        clean = clean[:16]
    return f"{clean} (KST)"


class ZoomMyTripFetcher:
    """내여행찾아줌(zoommytrip.kr) 공식 공개 JSON 데이터 조회기"""

    def __init__(self, timeout: int = 15):
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self._index_cache: Optional[Dict[str, Any]] = None
        self._award_chart_cache: Optional[Dict[str, Any]] = None
        self._continent_meta_cache: Dict[str, Dict[str, Any]] = {}
        self._part_cache: Dict[str, Dict[str, Any]] = {}

    def _get_json(self, url: str) -> Dict[str, Any]:
        resp = self.session.get(url, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def get_index(self) -> Dict[str, Any]:
        if self._index_cache is None:
            logger.info(f"zoommytrip.kr 공개 인덱스 조회 중: {INDEX_URL}")
            self._index_cache = self._get_json(INDEX_URL)
        return self._index_cache

    def get_award_chart(self) -> Dict[str, Any]:
        """내여행찾아줌 대한항공(KE) 마일리지 공제표(평수기/성수기)를 반환합니다."""
        if self._award_chart_cache is None:
            try:
                raw = self._get_json(AWARD_CHART_URL)
                ke = raw.get("airlines", {}).get("KE", {})
                self._award_chart_cache = {
                    "updated_at": _format_iso_kst(raw.get("updated_at")),
                    "description": raw.get("description", ""),
                    "notes": raw.get("notes", []),
                    "regions": ke.get("regions", []),
                }
            except Exception as e:
                logger.warning(f"공제표(award_chart.json) 조회 실패: {e}")
                self._award_chart_cache = {}
        return self._award_chart_cache

    def _get_oneway_continent_url(self, continent: str) -> Optional[str]:
        idx = self.get_index()
        for f in idx.get("files", []):
            if f.get("airline") == "KE" and f.get("type") == "oneway" and f.get("continent") == continent:
                if f.get("rows", 0) == 0:
                    return None
                return f.get("url")
        return None

    def _get_continent_month_data(self, continent: str, year_month: str) -> Optional[Dict[str, Any]]:
        """대륙 JSON에서 요청한 월(YYYYMM -> YYYY-MM) 데이터만 가져옵니다."""
        target_ym_hyphen = f"{year_month[:4]}-{year_month[4:6]}"
        cache_key = f"{continent}_{target_ym_hyphen}"
        if cache_key in self._part_cache:
            return self._part_cache[cache_key]

        cont_url = self._get_oneway_continent_url(continent)
        if not cont_url:
            return None

        if continent not in self._continent_meta_cache:
            self._continent_meta_cache[continent] = self._get_json(cont_url)
        cont_meta = self._continent_meta_cache[continent]

        parts = cont_meta.get("parts")
        if isinstance(parts, list) and parts:
            part_url = None
            for p in parts:
                if p.get("month") == target_ym_hyphen:
                    part_url = p.get("url")
                    break
            if not part_url:
                return None
            part_data = self._get_json(part_url)
            self._part_cache[cache_key] = part_data
            return part_data

        # 월별 분할이 없는 작은 파일은 rows 직접 사용
        if isinstance(cont_meta.get("rows"), list):
            self._part_cache[cache_key] = cont_meta
            return cont_meta

        return None

    def fetch_month_seats(
        self,
        dep: str,
        arr: str,
        year_month: str,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        특정 노선(dep -> arr) 및 월(YYYYMM)의 보너스 좌석을 zoommytrip.kr 공개 JSON에서 가져옵니다.
        :return: (항공편 좌석 목록, 메타정보 dict)
        """
        clean_dep = dep.strip().upper()
        clean_arr = arr.strip().upper()
        clean_ym = year_month.replace("-", "").strip()
        target_route = f"{clean_dep}-{clean_arr}"

        # 해외 공항 기준 대륙 추정
        korean_codes = {"ICN", "GMP", "PUS", "CJU"}
        foreign_code = clean_arr if clean_dep in korean_codes else clean_dep
        candidate_continents: List[str] = []
        if foreign_code in AIRPORT_TO_CONTINENT:
            candidate_continents.append(AIRPORT_TO_CONTINENT[foreign_code])
        else:
            candidate_continents = ["north_america", "europe", "oceania", "japan", "asia"]

        idx = self.get_index()
        route_collected_map = idx.get("route_collected", {})
        route_collected_at = route_collected_map.get(target_route)

        results: List[Dict[str, Any]] = []
        meta: Dict[str, Any] = {
            "source": "zoommytrip",
            "source_name": "내여행찾아줌 (zoommytrip.kr)",
            "source_url": "",
            "collected_at": _format_iso_kst(route_collected_at),
            "continent_available": False,
        }

        for continent in candidate_continents:
            try:
                part_data = self._get_continent_month_data(continent, clean_ym)
            except Exception as e:
                logger.warning(f"zoommytrip {continent} ({clean_ym}) 조회 오류: {e}")
                continue

            if not part_data:
                continue

            meta["continent_available"] = True
            meta["source_url"] = part_data.get("html_page") or "https://zoommytrip.kr/"
            if not meta["collected_at"]:
                meta["collected_at"] = _format_iso_kst(part_data.get("collected_at") or part_data.get("updated_at"))

            columns = part_data.get("columns", [])
            rows = part_data.get("rows", [])
            if not columns or not isinstance(rows, list):
                continue

            col_idx = {name: i for i, name in enumerate(columns)}
            i_date = col_idx.get("date")
            i_route = col_idx.get("route")
            i_time = col_idx.get("dep_time")
            i_first = col_idx.get("first")
            i_biz = col_idx.get("business")
            i_upg = col_idx.get("upgrade")
            i_fn = col_idx.get("flight_no")
            i_new = col_idx.get("is_new")
            i_region = col_idx.get("award_region")

            if i_date is None or i_route is None:
                continue

            for row in rows:
                if row[i_route] != target_route:
                    continue
                raw_date = str(row[i_date]).replace("-", "")
                if not raw_date.startswith(clean_ym):
                    continue

                if i_region is not None and row[i_region] and not meta.get("award_region"):
                    meta["award_region"] = str(row[i_region])

                dep_time = str(row[i_time]) if i_time is not None and row[i_time] else ""
                flight_no = str(row[i_fn]).strip() if i_fn is not None and row[i_fn] else "-"
                is_new = bool(row[i_new]) if i_new is not None else False

                class_checks = [
                    ("O", i_biz),
                    ("A", i_first),
                    ("Z", i_upg),
                ]
                for cls_code, c_idx in class_checks:
                    if c_idx is not None and _is_seat_available(row[c_idx]):
                        results.append(
                            {
                                "date": raw_date,
                                "departure": clean_dep,
                                "arrival": clean_arr,
                                "flight_number": flight_no or "-",
                                "departure_time": dep_time,
                                "booking_class": cls_code,
                                "available": True,
                                "source": "zoommytrip",
                                "is_new": is_new,
                            }
                        )

            # 해당 대륙 데이터를 찾았으면 중단
            break

        return results, meta

    def fetch_all_available(self) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], str]:
        """
        zoommytrip.kr/data/index.json 에 공개된 모든 KE 편도(oneway) 대륙/월 데이터를 일괄 조회합니다.
        :return: (전체 좌석 리스트, 노선별 메타 dict, 인덱스 updated_at KST 문자열)
        """
        idx = self.get_index()
        route_collected_map = idx.get("route_collected", {})
        index_updated_at = _format_iso_kst(idx.get("updated_at"))

        all_results: List[Dict[str, Any]] = []
        route_meta_map: Dict[str, Dict[str, Any]] = {}

        for f in idx.get("files", []):
            if f.get("airline") != "KE" or f.get("type") != "oneway":
                continue
            if f.get("rows", 0) == 0:
                continue

            continent = f.get("continent", "")
            cont_url = f.get("url")
            if not cont_url:
                continue

            try:
                cont_meta = self._get_json(cont_url)
            except Exception as e:
                logger.warning(f"zoommytrip 대륙 메타 조회 실패 ({continent}): {e}")
                continue

            part_datas: List[Dict[str, Any]] = []
            parts = cont_meta.get("parts")
            if isinstance(parts, list) and parts:
                for p in parts:
                    p_url = p.get("url")
                    if not p_url:
                        continue
                    try:
                        part_datas.append(self._get_json(p_url))
                    except Exception as e:
                        logger.warning(f"zoommytrip 월별 파일 조회 실패 ({p_url}): {e}")
            elif isinstance(cont_meta.get("rows"), list):
                part_datas.append(cont_meta)

            for part_data in part_datas:
                columns = part_data.get("columns", [])
                rows = part_data.get("rows", [])
                if not columns or not isinstance(rows, list):
                    continue

                col_idx = {name: i for i, name in enumerate(columns)}
                i_date = col_idx.get("date")
                i_route = col_idx.get("route")
                i_time = col_idx.get("dep_time")
                i_first = col_idx.get("first")
                i_biz = col_idx.get("business")
                i_upg = col_idx.get("upgrade")
                i_fn = col_idx.get("flight_no")
                i_new = col_idx.get("is_new")
                i_region = col_idx.get("award_region")

                if i_date is None or i_route is None:
                    continue

                part_collected = _format_iso_kst(part_data.get("collected_at") or part_data.get("updated_at"))
                part_html = part_data.get("html_page") or "https://zoommytrip.kr/"

                for row in rows:
                    route_str = str(row[i_route] or "")
                    if "-" not in route_str:
                        continue
                    dep_code, arr_code = route_str.split("-", 1)
                    dep_code = dep_code.strip().upper()
                    arr_code = arr_code.strip().upper()
                    raw_date = str(row[i_date]).replace("-", "")
                    if len(raw_date) != 8:
                        continue

                    dep_time = str(row[i_time]) if i_time is not None and row[i_time] else ""
                    flight_no = str(row[i_fn]).strip() if i_fn is not None and row[i_fn] else "-"
                    is_new = bool(row[i_new]) if i_new is not None else False
                    award_region = str(row[i_region]) if i_region is not None and row[i_region] else ""

                    rec_key = f"{dep_code}_{arr_code}_{raw_date[:6]}"
                    if rec_key not in route_meta_map:
                        r_ts = _format_iso_kst(route_collected_map.get(route_str)) or part_collected or index_updated_at
                        route_meta_map[rec_key] = {
                            "sources": ["zoommytrip"],
                            "zoommytrip_collected_at": r_ts,
                            "zoommytrip_url": part_html,
                            "award_region": award_region,
                            "koreanair_status": "미실행",
                        }
                    elif award_region and not route_meta_map[rec_key].get("award_region"):
                        route_meta_map[rec_key]["award_region"] = award_region

                    for cls_code, c_idx in (("O", i_biz), ("A", i_first), ("Z", i_upg)):
                        if c_idx is not None and _is_seat_available(row[c_idx]):
                            all_results.append(
                                {
                                    "date": raw_date,
                                    "departure": dep_code,
                                    "arrival": arr_code,
                                    "flight_number": flight_no or "-",
                                    "departure_time": dep_time,
                                    "booking_class": cls_code,
                                    "available": True,
                                    "source": "zoommytrip",
                                    "is_new": is_new,
                                }
                            )

        return all_results, route_meta_map, index_updated_at
