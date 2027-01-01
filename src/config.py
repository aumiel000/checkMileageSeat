import json
import os
from typing import Dict, Any

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")

# 좌석 클래스 매핑 (내여행찾아줌 기본 추적: O/A/Z)
SEAT_CLASS_NAMES = {
    "O": "프레스티지석 보너스 (Prestige)",
    "A": "일등석 보너스 (First)",
    "Z": "프레스티지석 좌석승급 (Upgrade)",
    "X": "일반석 보너스 (Economy)",
    "W": "프리미엄석 보너스",
    "G": "프리미엄석 좌석승급",
    "U": "프레스티지석 좌석승급",
}

# 기본 공항 코드 및 이름 사전 (내여행찾아줌 공개 노선 기준 정렬)
MAJOR_AIRPORTS = {
    # 한국 출발 기준 공항
    "ICN": "서울/인천",
    "GMP": "서울/김포",
    "PUS": "부산/김해",
    "CJU": "제주",
    # 북미 / 하와이 / 캐나다 (14)
    "LAX": "로스앤젤레스",
    "JFK": "뉴욕(JFK)",
    "EWR": "뉴욕(EWR)",
    "SFO": "샌프란시스코",
    "HNL": "호놀룰루",
    "SEA": "시애틀",
    "ORD": "시카고(오헤어)",
    "LAS": "라스베이거스",
    "ATL": "애틀랜타",
    "BOS": "보스턴",
    "DFW": "댈러스",
    "IAD": "워싱턴",
    "YVR": "밴쿠버",
    "YYZ": "토론토",
    # 유럽 / 이스탄불 (14)
    "CDG": "파리",
    "LHR": "런던",
    "FCO": "로마",
    "FRA": "프랑크푸르트",
    "AMS": "암스테르담",
    "BUD": "부다페스트",
    "IST": "이스탄불",
    "LIS": "리스본",
    "MAD": "마드리드",
    "MXP": "밀라노",
    "PRG": "프라하",
    "VIE": "비엔나",
    "BCN": "바르셀로나",
    "ZRH": "취리히",
    # 대양주 (4)
    "SYD": "시드니",
    "BNE": "브리즈번",
    "MEL": "멜버른",
    "AKL": "오클랜드",
    # 일본 / 아시아 (추후 확장)
    "NRT": "도쿄(나리타)",
    "HND": "도쿄(하네다)",
    "KIX": "오사카",
    "FUK": "후쿠오카",
    "CTS": "삿포로",
    "OKA": "오키나와",
    "BKK": "방콕",
    "DAD": "다낭",
    "SIN": "싱가포르",
    "DPS": "발리",
    "CGK": "자카르타",
    "GUM": "괌",
    "TPE": "타이베이",
    "HKG": "홍콩",
    "MNL": "마닐라",
    "CEB": "세부",
    "KUL": "쿠알라룸푸르",
    "HAN": "하노이",
    "SGN": "호치민",
    "CXR": "나트랑",
    "PQC": "푸꾸옥",
    "HKT": "푸켓",
    "CNX": "치앙마이",
}

# 지역별 목적지 분류 (내여행찾아줌 + 로마일 통합 기준)
DESTINATIONS_BY_REGION = {
    "AMERICA": {
        "name": "🇺🇸 북미/하와이/캐나다",
        "airports": ["LAX", "JFK", "EWR", "SFO", "HNL", "SEA", "ORD", "LAS", "ATL", "BOS", "DFW", "IAD", "YVR", "YYZ"],
    },
    "EUROPE": {
        "name": "🇪🇺 유럽/이스탄불",
        "airports": ["CDG", "LHR", "FCO", "FRA", "AMS", "BUD", "IST", "LIS", "MAD", "MXP", "PRG", "VIE", "BCN", "ZRH"],
    },
    "OCEANIA": {
        "name": "🌊 대양주(호주/뉴질랜드)",
        "airports": ["SYD", "BNE", "MEL", "AKL"],
    },
    "JAPAN": {
        "name": "🇯🇵 일본",
        "airports": ["NRT", "HND", "KIX", "FUK", "CTS", "OKA"],
    },
    "SOUTHEAST_ASIA": {
        "name": "🌴 동남아/아시아/괌",
        "airports": ["BKK", "SIN", "DAD", "DPS", "CGK", "SGN", "HAN", "MNL", "CEB", "KUL", "CXR", "PQC", "HKT", "CNX", "GUM", "TPE", "HKG"],
    },
}


def load_config(config_path: str = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    """설정 파일을 로드하고 환경변수(ENV)가 있는 경우 우선 적용합니다."""
    example_path = os.path.join(os.path.dirname(config_path), "config.example.json")

    if not os.path.exists(config_path):
        if os.path.exists(example_path):
            try:
                with open(example_path, "r", encoding="utf-8") as ef:
                    save_config(json.load(ef), config_path)
            except Exception:
                save_config(get_default_config(), config_path)
        else:
            save_config(get_default_config(), config_path)

    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    env_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    env_chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    env_interval = os.environ.get("CHECK_INTERVAL_MINUTES")

    if "telegram" not in cfg:
        cfg["telegram"] = {}

    if env_token:
        cfg["telegram"]["bot_token"] = env_token.strip()
        cfg["telegram"]["enabled"] = True

    if env_chat_id:
        cfg["telegram"]["chat_id"] = str(env_chat_id).strip()
        cfg["telegram"]["enabled"] = True

    if env_interval:
        try:
            if "monitoring" not in cfg:
                cfg["monitoring"] = {}
            cfg["monitoring"]["check_interval_minutes"] = int(env_interval)
        except ValueError:
            pass

    return cfg


def save_config(config: Dict[str, Any], config_path: str = DEFAULT_CONFIG_PATH) -> None:
    """설정 파일에 저장합니다."""
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def get_default_config() -> Dict[str, Any]:
    """기본 설정값을 반환합니다."""
    return {
        "monitoring": {
            "check_interval_minutes": 1440,
            "notify_on_all_available_on_start": False,
        },
        "routes": [
            {
                "departure": "ICN",
                "departure_name": "서울/인천",
                "arrival": "LAX",
                "arrival_name": "로스앤젤레스",
                "months": ["202701", "202702"],
                "seat_classes": ["O", "A", "Z"],
            },
            {
                "departure": "ICN",
                "departure_name": "서울/인천",
                "arrival": "CDG",
                "arrival_name": "파리",
                "months": ["202701", "202702"],
                "seat_classes": ["O", "A", "Z"],
            },
        ],
    }
