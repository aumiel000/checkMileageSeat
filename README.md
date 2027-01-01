# ✈️ 대한항공 마일리지 빈좌석 조회 대시보드

대한항공(Korean Air SKYPASS) 마일리지 보너스 좌석(프레스티지 `O`, 일등석 `A`, 프레스티지 승급 `Z`) 현황을 **원하는 월(MM)과 도시 중심으로 간편하게 검색**할 수 있는 GitHub Pages 웹 대시보드입니다.

---

## 🌟 주요 기능

1. **원하는 월(MM) · 출발 공항 · 도시 집중 조회**
   - `01월`~`12월` 빠른 월 선택 바 + 북미(14)·유럽(14)·대양주(4) 취항지 칩으로 원하는 조건만 즉시 필터링
   - **출국편 / 귀국편**을 한 화면에 나란히 표시하며, 같은 탑승일자·편명·출발시각의 좌석 등급을 한 행으로 묶어 표시 (`프레스티지 (O) / 프레스티지 승급 (Z)`)
   - 구간별 **1인 편도 공제 마일리지(평수기/성수기)** 자동 안내 및 대한항공 공식 예매 페이지 딥링크 연결
2. **매일 오전 07:30 (KST) 자동 전체 동기화 (클라우드 실행)**
   - [daily_zoommytrip_sync.yml](.github/workflows/daily_zoommytrip_sync.yml)이 매일 오전 07:30(KST)에 GitHub 클라우드(`ubuntu-latest`)에서 자동으로 전체 노선·12개월 데이터와 공제표를 동기화합니다(PC를 켜둘 필요 없음).
3. **웹페이지 [필터 즉시 적용] 원클릭 갱신**
   - 브라우저에 GitHub PAT(`Actions: Read and write`)를 1회 저장해 두면, 원하는 월·도시를 골라 **[필터 즉시 적용]** 클릭 즉시 [seat_monitor.yml](.github/workflows/seat_monitor.yml)이 실행되어 해당 조건 데이터만 최신화하고 화면에 자동 반영합니다.

---

## 🌐 웹 대시보드 주소

- **GitHub Pages**: https://aumiel000.github.io/checkMileageSeat/

---

## 📋 좌석 등급 코드 안내

- **O** : 프레스티지석 보너스 (Prestige / Business Award)
- **A** : 일등석 보너스 (First Class Award)
- **Z** : 프레스티지석 좌석승급 (Upgrade to Prestige)
- **X** : 일반석 보너스 (Economy Award)

---

## ⚙️ 수동 CLI 실행 방법

```bash
# 전체 대륙·12개월 일괄 동기화 (공제표 포함)
python src/build_static_data.py --sync-zoommytrip-all

# 특정 월(MM 또는 YYYYMM)과 특정 도시만 조회 및 덮어쓰기 병합
python src/build_static_data.py --month 03 --cities LAX --departure ICN --direction BOTH
```
