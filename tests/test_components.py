import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from tracker import SeatTracker
from notifier import TelegramNotifier
from config import load_config, save_config
from build_static_data import merge_dataset_update

class TestComponents(unittest.TestCase):

    def setUp(self):
        self.test_cache = os.path.join(os.path.dirname(__file__), "test_cache.json")
        if os.path.exists(self.test_cache):
            os.remove(self.test_cache)
        self.tracker = SeatTracker(cache_file=self.test_cache)

    def tearDown(self):
        if os.path.exists(self.test_cache):
            os.remove(self.test_cache)

    def test_tracker_first_run_and_new_seats(self):
        # 1. First run with notify_first_time=False -> should return 0 new seats
        sample_seats = [
            {"departure": "ICN", "arrival": "NRT", "date": "20261001", "flight_number": "KE713", "booking_class": "X", "available": True},
            {"departure": "ICN", "arrival": "NRT", "date": "20261001", "flight_number": "KE705", "booking_class": "O", "available": True}
        ]
        new_seats = self.tracker.update_and_get_new_seats(sample_seats, notify_first_time=False)
        self.assertEqual(len(new_seats), 0)

        # 2. Second run without change -> should still return 0 new seats
        new_seats2 = self.tracker.update_and_get_new_seats(sample_seats, notify_first_time=False)
        self.assertEqual(len(new_seats2), 0)

        # 3. New seat appears (e.g. newly opened or canceled ticket)
        sample_seats.append({
            "departure": "ICN", "arrival": "NRT", "date": "20261002", "flight_number": "KE703", "booking_class": "A", "available": True
        })
        new_seats3 = self.tracker.update_and_get_new_seats(sample_seats, notify_first_time=False)
        self.assertEqual(len(new_seats3), 1)
        self.assertEqual(new_seats3[0]["booking_class"], "A")

    def test_notifier_validation(self):
        # Unconfigured notifier
        n = TelegramNotifier(bot_token="", chat_id="")
        self.assertFalse(n.is_configured())
        self.assertFalse(n.send_message("test"))

        res = n.test_connection()
        self.assertFalse(res["success"])

    def test_merge_dataset_replaces_same_month_and_keeps_other_months(self):
        # 1. 202703 ICN->NRT 최초 수집
        ds1 = merge_dataset_update(
            existing={},
            scanned_routes={
                "ICN_NRT": {
                    "direction": "OUTBOUND", "departure": "ICN", "departure_name": "서울/인천",
                    "arrival": "NRT", "arrival_name": "도쿄/나리타",
                    "flights": [
                        {"date": "20270301", "flight_number": "KE703", "departure_time": "10:10", "booking_class": "X"},
                        {"date": "20270301", "flight_number": "KE703", "departure_time": "10:10", "booking_class": "O"},
                    ],
                }
            },
            scanned_summaries=[{"direction": "OUTBOUND", "departure": "ICN", "destination": "NRT", "month": "202703", "total_seats": 2, "classes": ["O", "X"], "dates": ["20270301"]}],
            clean_month="202703", target_cities=["NRT"], clean_dep="ICN", clean_dir="OUTBOUND",
            updated_at="2027-01-01 19:00:00 (KST)", today_str="20270101", max_date_str="20271228",
        )
        self.assertEqual(len(ds1["routes_data"]["ICN_NRT"]["flights"]), 2)

        # 2. 다른 월(202704) 추가 수집 -> 202703 + 202704 모두 유지
        ds2 = merge_dataset_update(
            existing=ds1,
            scanned_routes={
                "ICN_NRT": {
                    "direction": "OUTBOUND", "departure": "ICN", "departure_name": "서울/인천",
                    "arrival": "NRT", "arrival_name": "도쿄/나리타",
                    "flights": [
                        {"date": "20270405", "flight_number": "KE711", "departure_time": "13:25", "booking_class": "X"},
                    ],
                }
            },
            scanned_summaries=[{"direction": "OUTBOUND", "departure": "ICN", "destination": "NRT", "month": "202704", "total_seats": 1, "classes": ["X"], "dates": ["20270405"]}],
            clean_month="202704", target_cities=["NRT"], clean_dep="ICN", clean_dir="OUTBOUND",
            updated_at="2027-01-01 19:10:00 (KST)", today_str="20270101", max_date_str="20271228",
        )
        self.assertEqual(len(ds2["routes_data"]["ICN_NRT"]["flights"]), 3)

        # 3. 동일한 월(202703) 재수집 -> 기존 202703(KE703) 삭제되고 새 202703(KE705)만 남음, 202704는 유지
        ds3 = merge_dataset_update(
            existing=ds2,
            scanned_routes={
                "ICN_NRT": {
                    "direction": "OUTBOUND", "departure": "ICN", "departure_name": "서울/인천",
                    "arrival": "NRT", "arrival_name": "도쿄/나리타",
                    "flights": [
                        {"date": "20270310", "flight_number": "KE705", "departure_time": "15:00", "booking_class": "A"},
                    ],
                }
            },
            scanned_summaries=[{"direction": "OUTBOUND", "departure": "ICN", "destination": "NRT", "month": "202703", "total_seats": 1, "classes": ["A"], "dates": ["20270310"]}],
            clean_month="202703", target_cities=["NRT"], clean_dep="ICN", clean_dir="OUTBOUND",
            updated_at="2027-01-01 19:20:00 (KST)", today_str="20270101", max_date_str="20271228",
        )
        flights3 = ds3["routes_data"]["ICN_NRT"]["flights"]
        self.assertEqual(len(flights3), 2)
        flight_nums = sorted([f["flight_number"] for f in flights3])
        self.assertEqual(flight_nums, ["KE705", "KE711"])
        self.assertEqual(ds3["fetched_records"]["ICN_NRT_202703"], "2027-01-01 19:20:00 (KST)")

if __name__ == "__main__":
    unittest.main()
