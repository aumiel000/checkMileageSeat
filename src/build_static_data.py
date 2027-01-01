import argparse
import asyncio
import datetime
import json
import logging
import os
import random
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

# Ensure utf-8 stdout on Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import MAJOR_AIRPORTS, DESTINATIONS_BY_REGION
from zoommytrip_fetcher import ZoomMyTripFetcher
from roamile_fetcher import RoamileFetcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("build_static_data")

OUTPUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "docs",
    "data",
    "latest_seats.json",
)

KST = datetime.timezone(datetime.timedelta(hours=9))

REGION_ALIASES = {
    "NORTH_AMERICA": "AMERICA",
    "NA": "AMERICA",
    "AMERICA": "AMERICA",
    "US": "AMERICA",
    "EUROPE": "EUROPE",
    "EU": "EUROPE",
    "OCEANIA": "OCEANIA",
    "JAPAN": "JAPAN",
    "JP": "JAPAN",
    "SOUTHEAST_ASIA": "SOUTHEAST_ASIA",
    "ASIA": "SOUTHEAST_ASIA",
}


def normalize_month(raw_month: Optional[str], today: datetime.date) -> str:
    """
    월 입력값(MM, YYYYMM, YYYY-MM 등)을 YYYYMM 형식으로 정규화합니다.
    MM만 입력된 경우 현재 월 기준 가장 가까운 미래/당월 연도를 자동 매핑합니다.
    """
    if not raw_month or not str(raw_month).strip():
        return today.strftime("%Y%m")

    digits = re.sub(r"[^0-9]", "", str(raw_month).strip())
    if len(digits) == 6:
        year = int(digits[:4])
        month = int(digits[4:6])
        if 1 <= month <= 12:
            return f"{year:04d}{month:02d}"
        raise ValueError(f"유효하지 않은 월입니다: {raw_month}")

    if len(digits) in (1, 2):
        month = int(digits)
        if not (1 <= month <= 12):
            raise ValueError(f"월은 01~12 사이여야 합니다: {raw_month}")
        year = today.year if month >= today.month else today.year + 1
        return f"{year:04d}{month:02d}"

    raise ValueError(f"월 형식을 인식할 수 없습니다 (예: 03 또는 202703): {raw_month}")


def parse_cities(raw_cities: Optional[str], departure: str) -> List[str]:
    """쉼표로 구분된 도시 공항코드 또는 지역 별칭(NORTH_AMERICA 등)을 파싱합니다."""
    if not raw_cities or not str(raw_cities).strip():
        return ["LAX"]

    tokens = [t.strip().upper() for t in re.split(r"[,\s]+", str(raw_cities).strip()) if t.strip()]
    cities: List[str] = []
    for tok in tokens:
        if tok in REGION_ALIASES:
            region_key = REGION_ALIASES[tok]
            for code in DESTINATIONS_BY_REGION.get(region_key, {}).get("airports", []):
                if code != departure and code not in cities:
                    cities.append(code)
            continue
        if tok == departure or not re.fullmatch(r"[A-Z]{3}", tok):
            continue
        if tok not in cities:
            cities.append(tok)

    if not cities:
        raise ValueError(f"유효한 도착 도시 공항코드(3자리 영문)가 없습니다: {raw_cities}")
    return cities


def load_existing_dataset(path: str) -> Dict[str, Any]:
    """기존 정적 데이터셋이 존재하면 불러와 병합 기반으로 사용합니다."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as e:
        logger.warning(f"기존 데이터셋 로드 실패(새로 생성합니다): {e}")
        return {}


def deduplicate_flights(flights: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    동일한 (date, flight_number, departure_time, booking_class) 항공편 중복을 제거하고
    출처(sources) 정보를 통합합니다.
    """
    merged: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for f in flights:
        key = (
            f.get("date", ""),
            f.get("flight_number", "-") or "-",
            f.get("departure_time", "") or "",
            f.get("booking_class", ""),
        )
        src = f.get("source")
        if key not in merged:
            entry = {
                "date": key[0],
                "flight_number": key[1],
                "departure_time": key[2],
                "booking_class": key[3],
            }
            if src:
                entry["sources"] = [src]
            if f.get("is_new"):
                entry["is_new"] = True
            merged[key] = entry
        else:
            existing_entry = merged[key]
            if src:
                srcs = existing_entry.setdefault("sources", [])
                if src not in srcs:
                    srcs.append(src)
            if f.get("is_new"):
                existing_entry["is_new"] = True

    return sorted(
        merged.values(),
        key=lambda x: (x["date"], x["departure_time"], x["flight_number"], x["booking_class"]),
    )


def merge_dataset_update(
    existing: Dict[str, Any],
    scanned_routes: Dict[str, Dict[str, Any]],
    scanned_summaries: List[Dict[str, Any]],
    clean_month: str,
    target_cities: List[str],
    clean_dep: str,
    clean_dir: str,
    updated_at: str,
    today_str: str,
    max_date_str: str,
    merge_existing: bool = True,
    source_records_update: Optional[Dict[str, Dict[str, Any]]] = None,
    award_chart: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    기존 데이터셋에 새로 조회한 (노선, 월) 데이터를 반영합니다.
    - 다른 월/다른 노선의 기존 데이터는 유지합니다.
    - 동일한 (노선, 월)의 기존 데이터는 모두 삭제하고 새로 받아온 데이터로 교체합니다.
    - 이번 조회에서 해당 월 항공편이 0건(매진)이 되어 노선에 남은 항공편이 없으면 노선 항목도 깔끔히 정리합니다.
    """
    base = existing if merge_existing and isinstance(existing, dict) else {}
    merged_routes: Dict[str, Dict[str, Any]] = {
        rk: dict(rv, flights=list(rv.get("flights", [])))
        for rk, rv in base.get("routes_data", {}).items()
    }
    merged_summaries: List[Dict[str, Any]] = list(base.get("destinations_summary", []))
    merged_fetched: Dict[str, str] = dict(base.get("fetched_records", {}))
    merged_sources: Dict[str, Dict[str, Any]] = dict(base.get("source_records", {}))

    scanned_route_keys = set(scanned_routes.keys())

    # 1. 동일한 (노선, 월)의 기존 항공편 삭제 후 새 데이터만 반영
    for rk, new_route in scanned_routes.items():
        prev_route = merged_routes.get(rk)
        kept_flights = []
        if prev_route and merge_existing:
            kept_flights = [
                f for f in prev_route.get("flights", [])
                if not (f.get("date") or f.get("d") or "").startswith(clean_month)
            ]

        combined_flights = kept_flights + list(new_route.get("flights", []))
        if combined_flights:
            merged_routes[rk] = {
                "direction": new_route["direction"],
                "departure": new_route["departure"],
                "departure_name": new_route["departure_name"],
                "arrival": new_route["arrival"],
                "arrival_name": new_route["arrival_name"],
                "flights": combined_flights,
            }
        else:
            merged_routes.pop(rk, None)

        rec_key = f"{rk}_{clean_month}"
        merged_fetched[rec_key] = updated_at
        if source_records_update and rec_key in source_records_update:
            merged_sources[rec_key] = source_records_update[rec_key]

    # 2. 동일한 (노선, 월)의 기존 요약 삭제 후 새 요약 반영
    merged_summaries = [
        item for item in merged_summaries
        if not (
            item.get("month") == clean_month
            and f"{item.get('departure')}_{item.get('destination')}" in scanned_route_keys
        )
    ]
    merged_summaries.extend(scanned_summaries)

    # 3. 실제 데이터가 남아 있는 월 목록 재산출
    active_months = set()
    for rv in merged_routes.values():
        for f in rv.get("flights", []):
            f_date = f.get("date") or f.get("d") or ""
            if len(f_date) >= 6:
                active_months.add(f_date[:6])
    active_months.add(clean_month)

    return {
        "updated_at": updated_at,
        "departure": clean_dep,
        "departure_name": MAJOR_AIRPORTS.get(clean_dep, clean_dep),
        "last_query": {
            "month": clean_month,
            "cities": target_cities,
            "departure": clean_dep,
            "direction": clean_dir,
        },
        "fetched_records": merged_fetched,
        "source_records": merged_sources,
        "award_chart": award_chart if award_chart is not None else base.get("award_chart", {}),
        "booking_window_days": 361,
        "start_date": today_str,
        "end_date": max_date_str,
        "months": sorted(list(active_months)),
        "airports": MAJOR_AIRPORTS,
        "regions": DESTINATIONS_BY_REGION,
        "destinations_summary": merged_summaries,
        "routes_data": merged_routes,
    }


async def build_targeted_dataset(
    target_month: str,
    target_cities: List[str],
    target_departure: str = "ICN",
    direction: str = "BOTH",
    merge_existing: bool = True,
    source_mode: str = "auto",
):
    """
    사용자가 지정한 특정 월(YYYYMM)과 특정 도시(공항코드)만 우선 조회하여
    docs/data/latest_seats.json 을 생성/병합 갱신합니다.
    - source_mode='auto': zoommytrip.kr 우선 조회 후 미지원 노선(일본·아시아·김해/김포 등)은 roamile.com 자동 조회
    - source_mode='zoommytrip': 내여행찾아줌 공개 JSON만 조회
    - source_mode='roamile': 로마일 공개 검색만 조회
    - source_mode='both': zoommytrip + roamile 통합 조회
    - source_mode='koreanair': 대한항공 공식 페이지만 조회
    동일한 (노선, 월)을 다시 조회하면 기존 데이터는 삭제되고 새 데이터로 교체됩니다.
    """
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)

    now = datetime.datetime.now(KST)
    today = now.date()
    max_date = today + datetime.timedelta(days=361)

    today_str = today.strftime("%Y%m%d")
    max_date_str = max_date.strftime("%Y%m%d")
    now_time_str = now.strftime("%H:%M")

    clean_month = normalize_month(target_month, today)
    clean_dep = (target_departure or "ICN").strip().upper()
    clean_dir = (direction or "BOTH").strip().upper()
    if clean_dir not in ("BOTH", "OUTBOUND", "INBOUND"):
        clean_dir = "BOTH"

    clean_source = (source_mode or "auto").strip().lower()
    if clean_source not in ("auto", "zoommytrip", "roamile", "both", "koreanair"):
        clean_source = "auto"

    routes_to_scan: List[Dict[str, str]] = []
    if clean_dir in ("BOTH", "OUTBOUND"):
        for city in target_cities:
            routes_to_scan.append({"direction": "OUTBOUND", "dep": clean_dep, "arr": city})
    if clean_dir in ("BOTH", "INBOUND"):
        for city in target_cities:
            routes_to_scan.append({"direction": "INBOUND", "dep": city, "arr": clean_dep})

    use_zoom = clean_source in ("auto", "both", "zoommytrip")
    use_roamile = clean_source in ("auto", "both", "roamile")
    use_kal = clean_source == "koreanair"

    zoom_fetcher = ZoomMyTripFetcher() if use_zoom else None
    roamile_fetcher = RoamileFetcher() if use_roamile else None
    kal_finder = None
    if use_kal:
        from kal_seat_finder import KALAwardFinder
        kal_finder = KALAwardFinder()

    scanned_routes: Dict[str, Dict[str, Any]] = {}
    scanned_summaries: List[Dict[str, Any]] = []
    source_records_update: Dict[str, Dict[str, Any]] = {}
    successful_route_checks = 0
    total_seats_found = 0
    kal_consecutive_failures = 0

    try:
        logger.info(
            f"선택 조건 데이터 빌드 시작: 월={clean_month}, 기준공항={clean_dep}, "
            f"도시={target_cities}, 방향={clean_dir}, 소스={clean_source} (총 {len(routes_to_scan)}개 노선)"
        )

        for idx, r in enumerate(routes_to_scan):
            d_dir = r["direction"]
            dep = r["dep"]
            arr = r["arr"]
            dep_name = MAJOR_AIRPORTS.get(dep, dep)
            arr_name = MAJOR_AIRPORTS.get(arr, arr)
            route_key = f"{dep}_{arr}"
            rec_key = f"{route_key}_{clean_month}"

            logger.info(f"[{idx + 1}/{len(routes_to_scan)}] [{d_dir}] {dep_name}({dep}) -> {arr_name}({arr}) ({clean_month})")

            combined_raw: List[Dict[str, Any]] = []
            route_sources: List[str] = []
            zoom_collected_at = ""
            zoom_source_url = ""
            zoom_award_region = ""
            zoom_had_continent = False
            kal_status = "미실행"
            route_answered = False

            # 1) zoommytrip.kr 공식 공개 JSON 조회
            if zoom_fetcher:
                try:
                    z_seats, z_meta = zoom_fetcher.fetch_month_seats(dep, arr, clean_month)
                    if z_meta.get("continent_available") and (dep == "ICN" or arr == "ICN"):
                        zoom_had_continent = True
                        route_answered = True
                        route_sources.append("zoommytrip")
                        zoom_collected_at = z_meta.get("collected_at", "")
                        zoom_source_url = z_meta.get("source_url", "https://zoommytrip.kr/")
                        zoom_award_region = z_meta.get("award_region", "")
                        combined_raw.extend(z_seats)
                        logger.info(f"  [zoommytrip] {len(z_seats)}건 확인 (수집시각: {zoom_collected_at or '미표기'})")
                    else:
                        logger.info("  [zoommytrip] 해당 노선/대륙 미지원 또는 0건")
                except Exception as e:
                    logger.warning(f"  [zoommytrip] 조회 오류: {e}")

            # 2) roamile.com 공개 검색 조회 (auto 모드에서는 zoommytrip 미지원/김해·김포·일본 등일 때 자동 실행)
            should_run_roamile = roamile_fetcher and (
                clean_source in ("roamile", "both") or (clean_source == "auto" and not zoom_had_continent)
            )
            if should_run_roamile:
                try:
                    r_seats, r_meta = roamile_fetcher.fetch_month_seats(dep, arr, clean_month)
                    if r_meta.get("ok"):
                        route_answered = True
                        route_sources.append("roamile")
                        if r_meta.get("collected_at") and not zoom_collected_at:
                            zoom_collected_at = r_meta["collected_at"]
                        combined_raw.extend(r_seats)
                        logger.info(f"  [roamile] {len(r_seats)}건 확인 (확인시각: {r_meta.get('collected_at') or '미표기'})")
                    else:
                        logger.warning("  [roamile] 응답 없음 또는 속도 제한")
                except Exception as e:
                    logger.warning(f"  [roamile] 조회 오류: {e}")
                if idx + 1 < len(routes_to_scan):
                    await asyncio.sleep(3.0)

            # 2) 대한항공 공식 홈페이지 조회 (연속 2회 실패 시 추가 지연 방지를 위해 나머지 노선 스킵)
            if kal_finder and kal_consecutive_failures < 2:
                try:
                    kal_seats = await kal_finder.fetch_month_seats(dep, arr, clean_month, max_retries=1)
                    if len(kal_seats) > 0:
                        kal_consecutive_failures = 0
                        route_answered = True
                        route_sources.append("koreanair")
                        kal_status = f"정상 ({len([s for s in kal_seats if s.get('available')])}건)"
                        for s in kal_seats:
                            if s.get("available"):
                                s["source"] = "koreanair"
                                combined_raw.append(s)
                        logger.info(f"  [koreanair] {len(kal_seats)}건 중 가능 {len([s for s in kal_seats if s.get('available')])}건")
                    else:
                        kal_consecutive_failures += 1
                        kal_status = "응답 없음 (API 보안/차단)"
                        logger.warning("  [koreanair] 빈 응답/차단 감지")
                except Exception as e:
                    kal_consecutive_failures += 1
                    kal_status = f"오류 ({e})"
                    logger.warning(f"  [koreanair] 조회 실패: {e}")
            elif kal_finder and kal_consecutive_failures >= 2:
                kal_status = "건너뜀 (연속 응답 없음)"

            # 과거 날짜 / 361일 초과 필터링 및 중복 제거
            valid_raw: List[Dict[str, Any]] = []
            for s in combined_raw:
                f_date = s.get("date", "")
                f_time = s.get("departure_time", "")
                if f_date < today_str or f_date > max_date_str:
                    continue
                if f_date == today_str and f_time and f_time <= now_time_str:
                    continue
                valid_raw.append(s)

            compact_avail = deduplicate_flights(valid_raw)

            if route_answered:
                successful_route_checks += 1
                scanned_routes[route_key] = {
                    "direction": d_dir,
                    "departure": dep,
                    "departure_name": dep_name,
                    "arrival": arr,
                    "arrival_name": arr_name,
                    "flights": compact_avail,
                }
                total_seats_found += len(compact_avail)

                source_records_update[rec_key] = {
                    "sources": route_sources,
                    "zoommytrip_collected_at": zoom_collected_at,
                    "zoommytrip_url": zoom_source_url,
                    "award_region": zoom_award_region,
                    "koreanair_status": kal_status,
                }

                if compact_avail:
                    scanned_summaries.append(
                        {
                            "direction": d_dir,
                            "departure": dep,
                            "departure_name": dep_name,
                            "destination": arr,
                            "destination_name": arr_name,
                            "month": clean_month,
                            "total_seats": len(compact_avail),
                            "classes": sorted(list(set(s["booking_class"] for s in compact_avail))),
                            "dates": sorted(list(set(s["date"] for s in compact_avail))),
                            "sources": route_sources,
                        }
                    )

            if kal_finder and kal_consecutive_failures < 2 and idx + 1 < len(routes_to_scan):
                await asyncio.sleep(random.uniform(0.6, 1.2))

        if successful_route_checks == 0:
            logger.error(
                f"오류: 선택한 조건(월={clean_month}, 도시={target_cities})에서 어느 소스에서도 유효한 응답을 받지 못했습니다. "
                f"기존 {OUTPUT_PATH} 파일을 보존하고 종료합니다."
            )
            sys.exit(1)

        existing = load_existing_dataset(OUTPUT_PATH) if merge_existing else {}
        updated_at = datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)")
        award_chart = zoom_fetcher.get_award_chart() if zoom_fetcher else None
        dataset = merge_dataset_update(
            existing=existing,
            scanned_routes=scanned_routes,
            scanned_summaries=scanned_summaries,
            clean_month=clean_month,
            target_cities=target_cities,
            clean_dep=clean_dep,
            clean_dir=clean_dir,
            updated_at=updated_at,
            today_str=today_str,
            max_date_str=max_date_str,
            merge_existing=merge_existing,
            source_records_update=source_records_update,
            award_chart=award_chart,
        )

        with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
            json.dump(dataset, f, ensure_ascii=False, separators=(",", ":"))

        logger.info(
            f"성공! 월={clean_month}, 도시={target_cities} 기준 총 {total_seats_found}건({successful_route_checks}개 노선 응답)이 반영되었습니다: {OUTPUT_PATH}"
        )
    finally:
        if kal_finder:
            await kal_finder.close()


def build_full_zoommytrip_dataset(
    include_roamile_gaps: bool = True,
    roamile_pages: int = 2,
    roamile_delay_sec: float = 11.0,
):
    """
    매일 1회(07:30 KST) 자동 동기화용 통합 빌더:
    1) 내여행찾아줌(zoommytrip.kr) 공개 JSON의 전체 대륙·월 데이터 + 공제표 동기화
    2) include_roamile_gaps=True 시 내여행찾아줌에 없는 도쿄(서울/김해) 및 동남아 전체 노선을
       로마일(roamile.com)에서 정중하게 함께 동기화하여 병합합니다.
    """
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)

    now = datetime.datetime.now(KST)
    today = now.date()
    max_date = today + datetime.timedelta(days=361)
    today_str = today.strftime("%Y%m%d")
    max_date_str = max_date.strftime("%Y%m%d")
    now_time_str = now.strftime("%H:%M")

    fetcher = ZoomMyTripFetcher()
    all_raw, source_records, index_updated_at = fetcher.fetch_all_available()
    award_chart = fetcher.get_award_chart()

    if not all_raw:
        logger.error("오류: zoommytrip.kr에서 수집된 좌석 데이터가 0건입니다. 기존 파일을 보존하고 종료합니다.")
        sys.exit(1)

    zoom_route_keys = {f"{s['departure']}_{s['arrival']}" for s in all_raw}

    # 내여행찾아줌에 없는 도쿄(서울/김해 출발) & 동남아 전체 보완 동기화
    if include_roamile_gaps:
        try:
            r_fetcher = RoamileFetcher(page_delay_sec=roamile_delay_sec, max_pages=roamile_pages)
            r_items, r_meta_map = r_fetcher.fetch_gap_routes(pages_per_query=roamile_pages)
            added_roamile = 0
            for item in r_items:
                rk = f"{item['departure']}_{item['arrival']}"
                if rk not in zoom_route_keys:
                    all_raw.append(item)
                    added_roamile += 1
            for rec_k, rec_v in r_meta_map.items():
                if rec_k not in source_records:
                    source_records[rec_k] = rec_v
            logger.info(f"로마일 누락 노선 보완 동기화: {added_roamile}건 추가 병합 완료")
        except Exception as e:
            logger.warning(f"로마일 보완 동기화 중 오류 발생(내여행찾아줌 데이터는 정상 유지): {e}")

    korean_codes = {"ICN", "GMP", "PUS", "CJU"}
    by_route: Dict[str, List[Dict[str, Any]]] = {}

    for s in all_raw:
        f_date = s.get("date", "")
        f_time = s.get("departure_time", "")
        if f_date < today_str or f_date > max_date_str:
            continue
        if f_date == today_str and f_time and f_time <= now_time_str:
            continue
        rk = f"{s['departure']}_{s['arrival']}"
        by_route.setdefault(rk, []).append(s)

    routes_data: Dict[str, Dict[str, Any]] = {}
    destinations_summary: List[Dict[str, Any]] = []
    active_months = set()
    fetched_records: Dict[str, str] = {}
    updated_at = datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)")

    for rk, flights in sorted(by_route.items()):
        dep, arr = rk.split("_", 1)
        d_dir = "OUTBOUND" if dep in korean_codes else "INBOUND"
        dep_name = MAJOR_AIRPORTS.get(dep, dep)
        arr_name = MAJOR_AIRPORTS.get(arr, arr)
        deduped = deduplicate_flights(flights)
        if not deduped:
            continue

        routes_data[rk] = {
            "direction": d_dir,
            "departure": dep,
            "departure_name": dep_name,
            "arrival": arr,
            "arrival_name": arr_name,
            "flights": deduped,
        }

        by_month: Dict[str, List[Dict[str, Any]]] = {}
        for f in deduped:
            ym = f["date"][:6]
            active_months.add(ym)
            by_month.setdefault(ym, []).append(f)

        for ym, m_flights in sorted(by_month.items()):
            rec_key = f"{rk}_{ym}"
            rec_sources = source_records.get(rec_key, {}).get("sources") or ["zoommytrip"]
            fetched_records[rec_key] = source_records.get(rec_key, {}).get("zoommytrip_collected_at") or index_updated_at or updated_at
            destinations_summary.append(
                {
                    "direction": d_dir,
                    "departure": dep,
                    "departure_name": dep_name,
                    "destination": arr,
                    "destination_name": arr_name,
                    "month": ym,
                    "total_seats": len(m_flights),
                    "classes": sorted(list(set(f["booking_class"] for f in m_flights))),
                    "dates": sorted(list(set(f["date"] for f in m_flights))),
                    "sources": rec_sources,
                }
            )

    total_seats = sum(len(r["flights"]) for r in routes_data.values())
    dataset = {
        "updated_at": index_updated_at or updated_at,
        "synced_at": updated_at,
        "departure": "ICN",
        "departure_name": MAJOR_AIRPORTS.get("ICN", "ICN"),
        "last_query": {
            "month": today.strftime("%Y%m"),
            "cities": ["LAX"],
            "departure": "ICN",
            "direction": "BOTH",
            "mode": "daily_zoommytrip_sync",
        },
        "fetched_records": fetched_records,
        "source_records": source_records,
        "award_chart": award_chart,
        "booking_window_days": 361,
        "start_date": today_str,
        "end_date": max_date_str,
        "months": sorted(list(active_months)),
        "airports": MAJOR_AIRPORTS,
        "regions": DESTINATIONS_BY_REGION,
        "destinations_summary": destinations_summary,
        "routes_data": routes_data,
    }

    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, separators=(",", ":"))

    logger.info(
        f"일일 전체 동기화 완료! 총 {len(routes_data)}개 노선 / {total_seats}건({len(active_months)}개월) 저장: {OUTPUT_PATH}"
    )


def parse_args():
    parser = argparse.ArgumentParser(
        description="선택한 월(MM/YYYYMM)과 도시(공항코드)만 조회해 정적 데이터셋을 갱신합니다."
    )
    parser.add_argument(
        "-m", "--month",
        default=None,
        help="조회할 월 (예: 03 또는 202703). 미지정 시 이번 달",
    )
    parser.add_argument(
        "-c", "--cities",
        default="LAX",
        help="조회할 해외 도시 공항코드 또는 지역명(쉼표 구분, 예: LAX 또는 LAX,JFK 또는 NORTH_AMERICA)",
    )
    parser.add_argument(
        "-d", "--departure",
        default="ICN",
        help="기준 한국 공항코드 (ICN, GMP, PUS). 기본값: ICN",
    )
    parser.add_argument(
        "--direction",
        default="BOTH",
        choices=["BOTH", "OUTBOUND", "INBOUND"],
        help="조회 방향 (BOTH: 출국+귀국, OUTBOUND: 출국만, INBOUND: 귀국만)",
    )
    parser.add_argument(
        "--source",
        default="auto",
        choices=["auto", "zoommytrip", "roamile", "both", "koreanair"],
        help="데이터 소스 (기본값: auto - 북미/유럽/대양주는 zoommytrip, 일본/김해·김포 등은 roamile 자동 조회)",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="기존 데이터와 병합하지 않고 이번에 조회한 조건만 단독 저장",
    )
    parser.add_argument(
        "--sync-zoommytrip-all",
        action="store_true",
        help="내여행찾아줌(북미/유럽/대양주) + 로마일 누락 노선(도쿄/김해/동남아) 일괄 동기화 (일일 07:30 자동 갱신용)",
    )
    parser.add_argument(
        "--skip-roamile-gaps",
        action="store_true",
        help="--sync-zoommytrip-all 실행 시 로마일 보완 동기화를 생략",
    )
    parser.add_argument(
        "--roamile-pages",
        type=int,
        default=2,
        help="로마일 일일 보완 동기화 시 방향/지역별 최대 페이지 수 (기본값: 2)",
    )
    parser.add_argument(
        "--roamile-delay",
        type=float,
        default=11.0,
        help="로마일 일일 보완 동기화 요청 간격(초, 기본값: 11.0)",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    if args.sync_zoommytrip_all:
        build_full_zoommytrip_dataset(
            include_roamile_gaps=not args.skip_roamile_gaps,
            roamile_pages=max(1, args.roamile_pages),
            roamile_delay_sec=max(1.0, args.roamile_delay),
        )
        sys.exit(0)

    today_kst = datetime.datetime.now(KST).date()
    dep_code = (args.departure or "ICN").strip().upper()
    month_ym = normalize_month(args.month, today_kst)
    city_list = parse_cities(args.cities, dep_code)

    asyncio.run(
        build_targeted_dataset(
            target_month=month_ym,
            target_cities=city_list,
            target_departure=dep_code,
            direction=args.direction,
            merge_existing=not args.replace,
            source_mode=args.source,
        )
    )
