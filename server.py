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


# ---------- 버리기 도우미: 대형폐기물 수수료 ----------
import csv
import re
from pathlib import Path

_BULKY_PATH = Path(__file__).with_name("bulky_fee.csv")
_BULKY: list[dict] = []
if _BULKY_PATH.exists():
    with _BULKY_PATH.open(encoding="utf-8") as f:
        _BULKY = list(csv.DictReader(f))
_REGIONS = sorted({(r["시도명"], r["시군구명"]) for r in _BULKY})

_SYNONYMS = {
    "쇼파": "소파", "침대매트리스": "매트리스", "장농": "장롱", "옷장": "장롱",
    "티비": "텔레비전", "tv": "텔레비전", "냉장": "냉장고", "세탁": "세탁기",
}


def _norm(s: str) -> str:
    return re.sub(r"[\s()·,]", "", s or "").lower()



_SIDO_TOKENS = {
    "서울": "서울", "부산": "부산", "대구": "대구", "인천": "인천", "광주": "광주", "대전": "대전",
    "울산": "울산", "세종": "세종", "경기": "경기", "강원": "강원", "충청북": "충북", "충북": "충북",
    "충청남": "충남", "충남": "충남", "전라북": "전북", "전북": "전북", "전라남": "전남", "전남": "전남",
    "경상북": "경북", "경북": "경북", "경상남": "경남", "경남": "경남", "제주": "제주",
}


def _sido_tokens(name: str) -> set[str]:
    return {v for k, v in _SIDO_TOKENS.items() if k in (name or "")}


def _disp(m: tuple[str, str]) -> str:
    return m[0] if m[1] in ("없음", "", "-") else f"{m[0]} {m[1]}"


def _match_any(regions: list[tuple[str, str]], sido: str, sigungu: str) -> tuple[str, str] | None:
    """카카오 행정구역명 → 데이터의 (시도명, 시군구명). 시군구가 없는 세종 등도 처리."""
    st = _sido_tokens(sido)
    same_sido = [r for r in regions if st & _sido_tokens(r[0])] if st else []
    sg = (sigungu or "").strip()
    if not sg:  # 세종특별자치시처럼 시·군·구가 없는 경우
        hits = [r for r in same_sido if r[1] in ("없음", "", "-") or r[1] == r[0]]
        return hits[0] if hits else (same_sido[0] if len(same_sido) == 1 else None)
    cands = [sg]
    if " " in sg:
        cands += [sg.split()[0], sg.split()[-1]]
    for name in cands:
        hits = [r for r in regions if r[1] == name]
        if len(hits) == 1 and (not st or st & _sido_tokens(hits[0][0])):
            return hits[0]
        both = [r for r in hits if r in same_sido]
        if both:
            return both[0]
    return None


def _match_region(sido: str, sigungu: str) -> tuple[str, str] | None:
    return _match_any(_REGIONS, sido, sigungu)


def _old_match_region(sido: str, sigungu: str) -> tuple[str, str] | None:
    """카카오 행정구역명 → 데이터의 (시도명, 시군구명). 데이터에 없으면 None."""
    cands = [sigungu.strip()]
    if " " in sigungu.strip():
        cands.append(sigungu.split()[0])          # '수원시 영통구' → '수원시'
        cands.append(sigungu.split()[-1])         # → '영통구'
    for name in cands:
        hits = [r for r in _REGIONS if r[1] == name]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:                         # 중구·동구 등 같은 이름
            same = [r for r in hits if r[0][:2] == (sido or "")[:2]]
            if same:
                return same[0]
    return None


async def _region_of(location: str) -> tuple[str, str, str] | None:
    loc = await _locate(location)
    if not loc:
        return None
    x, y, addr = loc
    reg = await _region(x, y)
    return reg.get("region_1depth_name", ""), reg.get("region_2depth_name", ""), addr


@mcp.tool()
async def get_bulky_waste_fee(location: str, item: str) -> str:
    """사용자 동네(시·군·구나 동 이름)와 버릴 물건(예: 소파, 장롱, 냉장고, 매트리스)으로
    그 시·군·구의 대형폐기물 배출 수수료를 규격별로 찾습니다.
    출처: 행정안전부 전국대형폐기물수거수수료정보 표준데이터(공공데이터포털)."""
    if not _BULKY:
        return "수수료 데이터 파일을 불러오지 못했습니다."
    try:
        reg = await _region_of(location)
    except httpx.HTTPError as e:
        return f"위치를 확인하지 못했습니다({type(e).__name__})."
    except RuntimeError as e:
        return str(e)
    if not reg:
        return f"'{location}' 위치를 찾지 못했습니다. 시·군·구 이름을 알려 주세요."
    sido, sigungu, addr = reg
    m = _match_region(sido, sigungu)
    if not m:
        return (f"기준 위치: {addr} ({sido} {sigungu})\n"
                f"이 시·군·구는 공공데이터 수수료 자료에 아직 없습니다. "
                f"관할 시·군·구청 누리집의 '대형폐기물 배출 신고' 메뉴나 110에서 확인하세요.")
    q = _norm(item)
    for k, v in _SYNONYMS.items():
        if _norm(k) in q:
            q = _norm(v)
            break
    rows = [r for r in _BULKY if (r["시도명"], r["시군구명"]) == m]
    hits = [r for r in rows if q and (q in _norm(r["대형폐기물명"]) or _norm(r["대형폐기물명"]) in q)]
    if not hits:
        hits = [r for r in rows if q and q in _norm(r["대형폐기물규격"])]
    head = (f"기준 위치: {addr}\n지역: {_disp(m)}\n"
            f"관리기관: {rows[0]['관리기관명'] or m[1] + '청'}\n데이터 기준일: {rows[0]['데이터기준일자']}")
    if not hits:
        names = sorted({r["대형폐기물명"] for r in rows})[:30]
        return head + f"\n'{item}' 품목을 찾지 못했습니다. 이 지역 등록 품목 예: " + ", ".join(names)
    lines = [head, f"'{item}' 수수료(최대 12건):"]
    for r in hits[:12]:
        fee = "무료" if r["유무료여부"] == "무료" or r["수수료"] in ("0", "") else f"{int(float(r['수수료'])):,}원"
        spec = r["대형폐기물규격"] or "규격 구분 없음"
        lines.append(f"- {r['대형폐기물명']} | {spec} | {fee}")
    lines.append("출처: 전국대형폐기물수거수수료정보 표준데이터(공공데이터포털). 실제 금액은 배출 신고 시 시·군·구 안내가 우선.")
    return "\n".join(lines)


# ---------- 버리기 도우미: 생활쓰레기 배출 요일·방법 ----------
_HH_PATH = Path(__file__).with_name("household_waste.csv")
_HH: list[dict] = []
if _HH_PATH.exists():
    with _HH_PATH.open(encoding="utf-8") as f:
        _HH = list(csv.DictReader(f))
_HH_REGIONS = sorted({(r["시도명"], r["시군구명"]) for r in _HH})


def _match_hh_region(sido: str, sigungu: str) -> tuple[str, str] | None:
    return _match_any(_HH_REGIONS, sido, sigungu)


def _old_match_hh_region(sido: str, sigungu: str) -> tuple[str, str] | None:
    cands = [sigungu.strip()]
    if " " in sigungu.strip():
        cands += [sigungu.split()[0], sigungu.split()[-1]]
    for name in cands:
        hits = [r for r in _HH_REGIONS if r[1] == name]
        if len(hits) == 1:
            return hits[0]
        same = [r for r in hits if r[0][:2] == (sido or "")[:2]]
        if same:
            return same[0]
    return None


def _time(a: str, b: str) -> str:
    return f"{a}~{b}" if a and b else (a or b or "정보 없음")


_WEEK = "월화수목금토일"


def _days(s: str) -> str:
    if not s:
        return "정보 없음"
    parts = [p.strip() for p in s.split("+") if p.strip()]
    if all(len(p) == 1 and p in _WEEK for p in parts):
        parts = sorted(set(parts), key=_WEEK.index)
    return "·".join(parts)


@mcp.tool()
async def get_disposal_schedule(location: str) -> str:
    """사용자 동네(시·군·구, 동 이름)의 생활쓰레기·음식물·재활용품 배출 요일과 시간,
    배출 장소, 대형(일시적 다량) 폐기물 배출 방법, 미수거일, 담당 부서 전화번호를 찾습니다.
    출처: 행정안전부 생활쓰레기배출정보 표준데이터."""
    if not _HH:
        return "배출정보 데이터 파일을 불러오지 못했습니다."
    try:
        loc = await _locate(location)
        if not loc:
            return f"'{location}' 위치를 찾지 못했습니다. 시·군·구와 동 이름을 알려 주세요."
        x, y, addr = loc
        reg = await _region(x, y)
    except httpx.HTTPError as e:
        return f"위치를 확인하지 못했습니다({type(e).__name__})."
    except RuntimeError as e:
        return str(e)
    sido, sigungu = reg.get("region_1depth_name", ""), reg.get("region_2depth_name", "")
    dong = re.sub(r"\d+", "", reg.get("region_3depth_name", "")).replace("동", "")
    m = _match_hh_region(sido, sigungu)
    if not m:
        return (f"기준 위치: {addr} ({sido} {sigungu})\n이 시·군·구는 배출정보 자료에 없습니다. "
                "관할 시·군·구청 청소 담당 부서나 110에 문의하세요.")
    rows = [r for r in _HH if (r["시도명"], r["시군구명"]) == m]
    picked = [r for r in rows if dong and dong in re.sub(r"\d+", "", r["관리구역대상지역명"])]
    note = ""
    if not picked:
        generic = [r for r in rows if r["관리구역대상지역명"] in ("없음", "", "-")]
        picked = generic or rows
        if not generic and len(rows) > 1:
            note = f"(동별 구역이 {len(rows)}개로 나뉘어 있어 대표 구역을 보여 줍니다. 정확한 요일은 담당 부서에 확인하세요.)"
    r = picked[0]
    lines = [
        f"기준 위치: {addr}",
        f"지역: {_disp(m)}" + (f" / 구역: {r['관리구역명']}" if r["관리구역명"] not in ("없음", "") else ""),
        f"배출 장소: {r['배출장소유형']} - {r['배출장소']}",
        f"생활쓰레기(종량제): {_days(r['생활쓰레기배출요일'])} {_time(r['생활쓰레기배출시작시각'], r['생활쓰레기배출종료시각'])}",
        f"음식물: {_days(r['음식물쓰레기배출요일'])} {_time(r['음식물쓰레기배출시작시각'], r['음식물쓰레기배출종료시각'])}",
        f"재활용품: {_days(r['재활용품배출요일'])} {_time(r['재활용품배출시작시각'], r['재활용품배출종료시각'])}",
        f"미수거일: {r['미수거일'] or '정보 없음'}",
        f"대형(일시적 다량) 폐기물 배출 방법: {r['일시적다량폐기물배출방법'] or '정보 없음'}",
        f"담당: {r['관리부서명']} {r['관리부서전화번호']}",
        f"데이터 기준일: {r['데이터기준일자']}",
    ]
    if note:
        lines.append(note)
    lines.append("출처: 행정안전부 생활쓰레기배출정보 표준데이터")
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
