# 버리기 도우미 MCP 서버 (오지랖 연구소)

Streamable HTTP, 포트 8000, 경로 /mcp

| 도구 | 설명 | 데이터 |
|---|---|---|
| get_bulky_waste_fee | 동네 + 물건 → 우리 시·군·구 대형폐기물 수수료(규격별) | 전국대형폐기물수거수수료정보 표준데이터 (bulky_fee.csv) |
| get_disposal_schedule | 동네 → 생활쓰레기·음식물·재활용 배출 요일·시간, 대형폐기물 배출 방법, 담당 부서 | 행정안전부 생활쓰레기배출정보 표준데이터 (household_waste.csv) |
| find_local_office | 위치 → 관할 시·군·구청, 가까운 소방서·경찰서 | 카카오 로컬 API |
| find_nearby_place | 위치 + 키워드 → 근처 업체 3곳 | 카카오 로컬 API |
| get_weather_warnings | 현재 기상특보 | 기상청 기상특보 조회서비스 |

필요한 시크릿: KAKAO_REST_API_KEY, DATA_GO_KR_SERVICE_KEY
데이터 기준일: 내려받은 날 2026-12-07 (행별 데이터기준일자 포함)
