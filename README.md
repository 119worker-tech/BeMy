# where-to-report-mcp

"어디로 신고하지?" 에이전트용 MCP 서버 (Streamable HTTP, 포트 8000, 경로 /mcp)

| 도구 | 설명 | 데이터 |
|---|---|---|
| find_local_office | 위치 → 관할 시·군·구청, 가까운 소방서·경찰서 연락처 | 카카오 로컬 API |
| find_nearby_place | 위치 + 키워드 → 근처 업체 3곳 | 카카오 로컬 API |
| get_weather_warnings | 현재 기상특보 발효 현황 | 기상청 기상특보 조회서비스(공공데이터포털) |

필요한 시크릿: `KAKAO_REST_API_KEY`, `DATA_GO_KR_SERVICE_KEY`
