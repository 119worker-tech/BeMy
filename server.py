"""어디로 신고하지? — 신고 창구 연결 MCP 서버.

도구
- find_local_office: 위치 → 관할 시·군·구청 + 가까운 소방서·경찰서 (카카오 로컬 API)
- find_nearby_place: 위치 + 키워드 → 근처 업체 거리순 (카카오 로컬 API)
- get_weather_warnings: 현재 기상특보 발효 현황 (기상청 기상특보 조회서비스, 공공데이터포털)

환경 변수(빌더 MCP Server 생성 화면의 '시크릿'에 입력)
- KAKAO_REST_API_KEY
- DATA_GO_KR_SERVICE_KEY  (일반 인증키 Decoding 값)
"""
import os

import httpx
from mcp.server.fastmcp import FastMCP

KAKAO_KEY = os.environ.get("KAKAO_REST_API_KEY", "")
DATA_KEY = os.environ.get("DATA_GO_KR_SERVICE_KEY", "")
KAKAO_BASE = "https://dapi.kakao.com/v2/local"
KMA_PWN_URL = "https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnStatus"
TIMEOUT = httpx.Timeout(8.0)

mcp = FastMCP(
    "where-to-report",
    instructions="생활 속 신고·민원 창구를 실제 기관·업체 연락처와 기상특보로 연결하는 도구 모음",
    host="0.0.0.0",
    port=int(os.environ.get("MCP_PORT", "8000")),
    stateless_http=True,
    json_response=True,
)


# ---------- 카카오 로컬 API ----------
async def _kakao(path: str, params: dict) -> dict:
    if not KAKAO_KEY:
        raise RuntimeError("KAKAO_REST_API_KEY가 설정되지 않았습니다.")
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        r = await client.get(
            f"{KAKAO_BASE}{path}",
            params=params,
            headers={"Authorization": f"KakaoAK {KAKAO_KEY}"},
        )
        r.raise_for_status()
        return r.json()


async def _locate(location: str) -> tuple[float, float, str] | None:
    """주소 또는 장소 이름 → (x 경도, y 위도, 표시용 주소)."""
    data = await _kakao("/search/address.json", {"query": location, "size": 1})
    if data.get("documents"):
        d = data["documents"][0]
        return float(d["x"]), float(d["y"]), d.get("address_name", location)
    data = await _kakao("/search/keyword.json", {"query": location, "size": 1})
    if data.get("documents"):
        d = data["documents"][0]
        addr = d.get("road_address_name") or d.get("address_name") or location
        return float(d["x"]), float(d["y"]), addr
    return None


async def _region(x: float, y: float) -> dict:
    data = await _kakao("/geo/coord2regioncode.json", {"x": x, "y": y})
    docs = data.get("documents", [])
    legal = next((d for d in docs if d.get("region_type") == "B"), docs[0] if docs else {})
    return legal


def _fmt_place(d: dict) -> str:
    name = d.get("place_name", "")
    phone = d.get("phone") or "전화번호 정보 없음"
    addr = d.get("road_address_name") or d.get("address_name", "")
    dist = d.get("distance")
    dist_txt = f", 약 {int(dist) / 1000:.1f}km" if dist not in (None, "") else ""
    return f"{name} | {phone} | {addr}{dist_txt}"


async def _nearest(query: str, x: float, y: float, category: str | None = None,
                   size: int = 1, radius: int = 20000) -> list[dict]:
    params = {"query": query, "x": x, "y": y, "radius": radius,
              "sort": "distance", "size": size}
    if category:
        params["category_group_code"] = category
    data = await _kakao("/search/keyword.json", params)
    return data.get("documents", [])


@mcp.tool()
async def find_local_office(location: str) -> str:
    """사용자가 말한 위치(동 이름, 주소, 건물·장소 이름)의 관할 시·군·구청과
    가장 가까운 소방서·경찰서의 이름, 전화번호, 주소를 찾습니다.
    예: location="서울 마포구 망원동", "수원시청", "부산 해운대구 우동"."""
    try:
        loc = await _locate(location)
        if not loc:
            return f"'{location}' 위치를 찾지 못했습니다. 시·군·구와 동 이름을 함께 알려 주세요."
        x, y, addr = loc
        region = await _region(x, y)
        sido = region.get("region_1depth_name", "")
        sigungu = region.get("region_2depth_name", "")
        lines = [f"기준 위치: {addr}", f"관할: {sido} {sigungu}".strip()]

        office_name = (sigungu.split()[0] if sigungu else sido)
        office_query = f"{sido} {office_name}청" if office_name else ""
        offices = await _nearest(office_query, x, y, category="PO3", size=1, radius=20000) if office_query else []
        if not offices and office_query:
            offices = await _nearest(f"{office_name}청", x, y, size=1, radius=20000)
        lines.append("관할 지자체: " + (_fmt_place(offices[0]) if offices else "찾지 못함(110 정부민원안내콜센터 이용)"))

        fire = await _nearest("소방서", x, y, size=1, radius=15000)
        lines.append("가까운 소방서: " + (_fmt_place(fire[0]) if fire else "찾지 못함"))
        police = await _nearest("경찰서", x, y, category="PO3", size=1, radius=15000)
        if not police:
            police = await _nearest("경찰서", x, y, size=1, radius=15000)
        lines.append("가까운 경찰서: " + (_fmt_place(police[0]) if police else "찾지 못함"))
        lines.append("출처: 카카오 로컬 API (긴급 신고는 위치와 상관없이 119·112)")
        return "\n".join(lines)
    except httpx.HTTPError as e:
        return f"지도 정보를 불러오지 못했습니다({type(e).__name__}). 110 정부민원안내콜센터로 안내하세요."
    except RuntimeError as e:
        return str(e)


@mcp.tool()
async def find_nearby_place(location: str, keyword: str) -> str:
    """사용자 위치 근처에서 키워드에 맞는 업체를 가까운 순서로 최대 3곳 찾습니다.
    문 잠김이면 keyword="열쇠", 벌집·해충 사유지 처리는 "방역", 누수는 "누수탐지" 처럼 씁니다."""
    try:
        loc = await _locate(location)
        if not loc:
            return f"'{location}' 위치를 찾지 못했습니다. 시·군·구와 동 이름을 함께 알려 주세요."
        x, y, addr = loc
        places = await _nearest(keyword, x, y, size=3, radius=5000)
        if not places:
            return f"{addr} 반경 5km 안에서 '{keyword}' 업체를 찾지 못했습니다."
        lines = [f"기준 위치: {addr}", f"'{keyword}' 가까운 곳(최대 3곳):"]
        lines += [f"{i}. {_fmt_place(p)}" for i, p in enumerate(places, 1)]
        lines.append("출처: 카카오 로컬 API (업체 정보는 참고용, 특정 업체 추천 아님)")
        return "\n".join(lines)
    except httpx.HTTPError as e:
        return f"지도 정보를 불러오지 못했습니다({type(e).__name__})."
    except RuntimeError as e:
        return str(e)


# ---------- 기상청 기상특보 ----------
@mcp.tool()
async def get_weather_warnings() -> str:
    """지금 전국에 발효 중인 기상특보(호우, 대설, 한파, 강풍, 폭염 등)와 예비특보 현황을 가져옵니다.
    사용자 지역이 특보 지역에 포함되는지는 결과 문장을 보고 판단합니다."""
    if not DATA_KEY:
        return "DATA_GO_KR_SERVICE_KEY가 설정되지 않았습니다."
    params = {"serviceKey": DATA_KEY, "pageNo": 1, "numOfRows": 10, "dataType": "JSON"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.get(KMA_PWN_URL, params=params)
            r.raise_for_status()
            data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        return f"기상특보를 불러오지 못했습니다({type(e).__name__})."
    body = data.get("response", {}).get("body", {})
    items = body.get("items", {}) if isinstance(body, dict) else {}
    items = items.get("item", []) if isinstance(items, dict) else []
    if isinstance(items, dict):
        items = [items]
    if not items:
        header = data.get("response", {}).get("header", {})
        if header.get("resultCode") not in (None, "00"):
            return f"기상특보 조회 오류: {header.get('resultMsg', '')}"
        return "현재 발효 중인 기상특보가 없습니다. (출처: 기상청)"
    it = items[0]
    parts = []
    labels = {"tmFc": "발표 시각", "t6": "발효 중인 특보", "t7": "예비특보", "other": "기타"}
    for k, label in labels.items():
        v = str(it.get(k, "")).strip()
        if v and v not in ("o 없음", "없음"):
            parts.append(f"{label}: {v}")
    if not parts:
        parts = [f"{k}: {v}" for k, v in it.items() if str(v).strip()][:6]
    text = "\n".join(parts)
    return (text[:1500] if text else "현재 발효 중인 기상특보가 없습니다.") + "\n출처: 기상청 기상특보 조회서비스"


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
