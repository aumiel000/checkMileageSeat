import argparse
import asyncio
import datetime
import json
import logging
import os
import random
import re
import sys
from typing import Any, Dict, List, Optional

# Ensure utf-8 stdout on Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import MAJOR_AIRPORTS, DESTINATIONS_BY_REGION
from kal_seat_finder import KALAwardFinder

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("build_static_data")

OUTPUT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "docs",
    "data",
    "latest_seats.json",
)

KST = datetime.timezone(datetime.timedelta(hours=9))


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
    """쉼표로 구분된 도시 공항코드 목록을 파싱하고 검증합니다."""
    if not raw_cities or not str(raw_cities).strip():
        return ["NRT"]

    tokens = [t.strip().upper() for t in re.split(r"[,\s]+", str(raw_cities).strip()) if t.strip()]
    cities: List[str] = []
    for code in tokens:
        if code == departure or not re.fullmatch(r"[A-Z]{3}", code):
            continue
        if code not in cities:
            cities.append(code)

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


async def build_targeted_dataset(
    target_month: str,
    target_cities: List[str],
    target_departure: str = "ICN",
    direction: str = "BOTH",
    merge_existing: bool = True,
):
    """
    사용자가 지정한 특정 월(YYYYMM)과 특정 도시(공항코드)만 우선 조회하여
    docs/data/latest_seats.json 을 생성/병합 갱신합니다.
    (향후 데이터 수집기 교체 시 finder 호출부만 대체할 수 있도록 분리)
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

    routes_to_scan: List[Dict[str, str]] = []
    if clean_dir in ("BOTH", "OUTBOUND"):
        for city in target_cities:
            routes_to_scan.append({"direction": "OUTBOUND", "dep": clean_dep, "arr": city})
    if clean_dir in ("BOTH", "INBOUND"):
        for city in target_cities:
            routes_to_scan.append({"direction": "INBOUND", "dep": city, "arr": clean_dep})

    finder = KALAwardFinder()
    scanned_routes: Dict[str, Dict[str, Any]] = {}
    scanned_summaries: List[Dict[str, Any]] = []
    total_seats_found = 0

    try:
        logger.info(
            f"선택 조건 데이터 빌드 시작: 월={clean_month}, 기준공항={clean_dep}, "
            f"도시={target_cities}, 방향={clean_dir} (총 {len(routes_to_scan)}개 노선)"
        )

        for idx, r in enumerate(routes_to_scan):
            d_dir = r["direction"]
            dep = r["dep"]
            arr = r["arr"]
            dep_name = MAJOR_AIRPORTS.get(dep, dep)
            arr_name = MAJOR_AIRPORTS.get(arr, arr)
            route_key = f"{dep}_{arr}"

            logger.info(f"[{idx + 1}/{len(routes_to_scan)}] [{d_dir}] {dep_name}({dep}) -> {arr_name}({arr}) ({clean_month})")

            try:
                month_seats = await finder.fetch_month_seats(dep, arr, clean_month)

                for s in month_seats:
                    f_date = s.get("date", "")
                    f_time = s.get("departure_time", "")
                    if f_date < today_str or f_date > max_date_str:
                        s["available"] = False
                    elif f_date == today_str and f_time and f_time <= now_time_str:
                        s["available"] = False

                avail = [s for s in month_seats if s.get("available")]
                compact_avail = [
                    {
                        "date": s["date"],
                        "flight_number": s["flight_number"],
                        "departure_time": s.get("departure_time", ""),
                        "booking_class": s["booking_class"],
                    }
                    for s in avail
                ]

                scanned_routes[route_key] = {
                    "direction": d_dir,
                    "departure": dep,
                    "departure_name": dep_name,
                    "arrival": arr,
                    "arrival_name": arr_name,
                    "flights": compact_avail,
                }
                total_seats_found += len(compact_avail)

                if avail:
                    scanned_summaries.append(
                        {
                            "direction": d_dir,
                            "departure": dep,
                            "departure_name": dep_name,
                            "destination": arr,
                            "destination_name": arr_name,
                            "month": clean_month,
                            "total_seats": len(avail),
                            "classes": sorted(list(set(s["booking_class"] for s in avail))),
                            "dates": sorted(list(set(s["date"] for s in avail))),
                        }
                    )

                if idx + 1 < len(routes_to_scan):
                    await asyncio.sleep(random.uniform(1.0, 2.0))
            except Exception as e:
                logger.error(f"  [{d_dir}] {dep}->{arr} {clean_month} 조회 실패: {e}")

        if total_seats_found == 0:
            logger.error(
                f"오류: 선택한 조건(월={clean_month}, 도시={target_cities})에서 수집된 유효 좌석 데이터가 0건입니다. "
                f"기존 {OUTPUT_PATH} 파일을 보존하고 종료합니다."
            )
            sys.exit(1)

        existing = load_existing_dataset(OUTPUT_PATH) if merge_existing else {}
        merged_routes = dict(existing.get("routes_data", {}))
        merged_summaries = list(existing.get("destinations_summary", []))
        merged_months = set(existing.get("months", []))
        merged_months.add(clean_month)

        # 이번 스캔 대상 (route_key, clean_month) 항목만 교체 병합
        scanned_route_keys = set(scanned_routes.keys())
        for rk, new_route in scanned_routes.items():
            prev_route = merged_routes.get(rk)
            if prev_route and merge_existing:
                kept_flights = [
                    f for f in prev_route.get("flights", [])
                    if not (f.get("date") or f.get("d") or "").startswith(clean_month)
                ]
                new_route["flights"] = kept_flights + new_route["flights"]
            merged_routes[rk] = new_route

        merged_summaries = [
            item for item in merged_summaries
            if not (
                item.get("month") == clean_month
                and f"{item.get('departure')}_{item.get('destination')}" in scanned_route_keys
            )
        ]
        merged_summaries.extend(scanned_summaries)

        dataset = {
            "updated_at": datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S (KST)"),
            "departure": clean_dep,
            "departure_name": MAJOR_AIRPORTS.get(clean_dep, clean_dep),
            "last_query": {
                "month": clean_month,
                "cities": target_cities,
                "departure": clean_dep,
                "direction": clean_dir,
            },
            "booking_window_days": 361,
            "start_date": today_str,
            "end_date": max_date_str,
            "months": sorted(list(merged_months)),
            "airports": MAJOR_AIRPORTS,
            "regions": DESTINATIONS_BY_REGION,
            "destinations_summary": merged_summaries,
            "routes_data": merged_routes,
        }

        with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
            json.dump(dataset, f, ensure_ascii=False, separators=(",", ":"))

        logger.info(
            f"성공! 월={clean_month}, 도시={target_cities} 기준 총 {total_seats_found}건의 좌석 데이터가 저장되었습니다: {OUTPUT_PATH}"
        )
    finally:
        await finder.close()


def parse_args():
    parser = argparse.ArgumentParser(
        description="선택한 월(MM/YYYYMM)과 도시(공항코드)만 우선 조회해 정적 데이터셋을 갱신합니다."
    )
    parser.add_argument(
        "-m", "--month",
        default=None,
        help="조회할 월 (예: 03 또는 202703). 미지정 시 이번 달",
    )
    parser.add_argument(
        "-c", "--cities",
        default="NRT",
        help="조회할 해외 도시 공항코드(쉼표 구분, 예: NRT 또는 NRT,KIX). 기본값: NRT",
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
        "--replace",
        action="store_true",
        help="기존 데이터와 병합하지 않고 이번에 조회한 조건만 단독 저장",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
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
        )
    )
