"""공시 필터 — 12/23 공시 백테스트(research_notes/filings_2026-12-23.md) 결과, 12/24 사용자 승인 ("그래").

1) 국장 속보: 공급계약·수주·주식 소각·무상증자 공시는 따라 사지 않는다.
   공시 뜨고 1분 뒤에 사도 이미 평균 +1.6%(공급계약) 반영, 그 뒤 그날 종가까지 -0.8% (2016~2026 다음 날 시가 매수도 하루 -1.2%).
2) 최근 90일 안에 유상증자·전환사채 발행을 공시한 국내 종목은 사지 않는다 (그 뒤 60거래일 동안 지수보다 3~7% 약함).
3) 미국: 직전 분기 EPS 서프라이즈(SUE = 1년 전 같은 분기 대비 변화 ÷ 지난 8분기 변화의 표준편차)가 -2 이하면 사지 않는다
   (2010~2026 두 기간 모두 20~60일 동안 IWM 보다 1~2% 약함).

자료는 하루 한 번 뒤에서 받아 파일로 두고(data/filings/), 매수 순간에는 그 파일만 읽는다.
받기에 실패하면 막지 않는다 (예전 파일이 있으면 그대로 씀)."""
from __future__ import annotations

import html
import json
import logging
import os
import re
import statistics
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

log = logging.getLogger("filings")
FOLDER: str | None = None                 # loop() 가 data/filings 로 정함. None 이면 필터 꺼짐 (테스트 기본)
KR_DAYS = 90                              # 유상증자·CB 공시 뒤 이 기간(달력일) 안 삼
KR_REPORTS = (("주요사항보고서(유상증자결정)", "유상증자"), ("주요사항보고서(전환사채권발행결정)", "전환사채 발행"),
              ("주요사항보고서(무상증자결정)", "무상증자"))
# 12/27 매일 점검 (research/kr_lagged.py): 무상증자 공시 10거래일 뒤 사서 20일 들면 대조군보다 -6.5%(t -4.7, 2016~21)·
#   -11.6%(t -5.8, 2022~26), 30거래일 뒤도 -2.6%·-3.5%, 60거래일 뒤는 차이 없음 → 60일만 막음
KR_DAYS_BY = {"무상증자": 60}
US_SUE = -2.0
US_DAYS = 135                             # 분기 끝 + 약 45일(10-Q 제출) + 90일
CHASE_RE = re.compile(r"공급계약|단일판매|수주|소각|무상증자")
CHASE_WHY = "공급계약·수주·소각·무상증자 공시는 따라 사지 않음 (뜨자마자 반영, 그 뒤 평균 하락)"
UA_SEC = {"User-Agent": "autostock-bot research-bot@example.com"}
UA_WEB = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/x-www-form-urlencoded"}
KST = timezone(timedelta(hours=9))
_cache: dict = {}
_last = [0.0]


def chase_hit(text: str) -> bool:
    return bool(CHASE_RE.search(text or ""))


def _path(name: str) -> str | None:
    return os.path.join(FOLDER, name) if FOLDER else None


def _load(name: str) -> dict:
    p = _path(name)
    if not p or not os.path.exists(p):
        return {}
    m = os.path.getmtime(p)
    c = _cache.get(p)
    if c and c[0] == m:
        return c[1]
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    _cache[p] = (m, d)
    return d


def _save(name: str, d: dict) -> None:
    p = _path(name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, p)


def bad(sym: str, now: datetime | None = None) -> str:
    """이 종목을 사지 말아야 할 공시 이유 (없으면 빈 문자열)."""
    now = now or datetime.now(KST)
    if re.fullmatch(r"\d{6}", sym or ""):
        r = (_load("kr_bad.json").get("rows") or {}).get(sym)
        days = KR_DAYS_BY.get((r or {}).get("kind"), KR_DAYS)
        if r and (now.astimezone(KST).date() - datetime.fromisoformat(r["date"]).date()).days <= days:
            return f"{r['date'][5:]} {r['kind']} 공시 → {days}일 안 삼"
        return ""
    r = (_load("us_bad.json").get("rows") or {}).get((sym or "").upper())
    if r:
        return f"직전 실적 크게 나쁨 (SUE {r['sue']:.1f}, {r['end'][:7]} 분기)"
    return ""


def guard(rows: list[dict], now: datetime | None = None) -> list[dict]:
    """매수 후보 중 나쁜 공시가 있는 종목을 hard='filing' 으로 뺀다 (buy_now 가 hard 는 안 삼)."""
    if not FOLDER:
        return rows
    out = []
    for r in rows:
        if not r.get("hard"):
            why = bad(str(r.get("symbol", "")), now)
            if why:
                r = {**r, "hard": "filing", "why": why}
        out.append(r)
    return out


# ── 하루 한 번 받기 ────────────────────────────────────────────────

def _req(url: str, data: dict | None = None, headers=UA_WEB, gap: float = 1.0, timeout: float = 30) -> bytes:
    w = gap - (time.time() - _last[0])
    if w > 0:
        time.sleep(w)
    _last[0] = time.time()
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=timeout) as r:
        return r.read()


def parse_dart_rows(h: str) -> list[dict]:
    """DART 공시검색 결과 표 → [{rcp, corp_code, corp, title, date}]."""
    out = []
    for tr in re.findall(r"<tr>(.*?)</tr>", h, re.S):
        rcp = re.search(r"rcpNo=(\d{14})", tr)
        cc = re.search(r"openCorpInfoNew\('(\d{8})'", tr)
        if not rcp or not cc:
            continue
        tds = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip() for t in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        out.append({"rcp": rcp.group(1), "corp_code": cc.group(1), "corp": re.sub(r"^\S\s", "", tds[1]).strip() if len(tds) > 1 else "",
                    "title": tds[2] if len(tds) > 2 else "", "date": tds[4].replace(".", "-") if len(tds) > 4 else ""})
    return out


def stock_code(corp_code: str, fetch=None) -> str:
    """DART 회사 고유번호 → 6자리 종목코드 (기업개황 팝업, 한 번 찾으면 파일에 둠). 상장 안 된 회사는 빈 문자열."""
    cc = _load("corp_codes.json")
    if corp_code in cc:
        return cc[corp_code]
    h = (fetch or (lambda c: _req("https://dart.fss.or.kr/dsae001/selectPopup.ax", {"selectKey": c}).decode("utf-8", "replace")))(corp_code)
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))
    m = re.search(r"종목코드 ([0-9A-Z]{6})", t)
    cc = {**cc, corp_code: m.group(1) if m else ""}
    _save("corp_codes.json", cc)
    return cc[corp_code]


def refresh_kr(now: datetime, search=None, popup=None) -> int:
    """최근 KR_DAYS 일 유상증자·CB·무상증자 공시 (정정 포함, 철회·자회사 공시 뺌) → kr_bad.json. 종목마다 가장 오래 막는 공시 하나."""
    d1 = now.astimezone(KST).date()
    d0 = d1 - timedelta(days=KR_DAYS)
    search = search or (lambda rn, page: _req("https://dart.fss.or.kr/dsab007/detailSearch.ax", {
        "currentPage": page, "maxResults": 100, "maxLinks": 10, "sort": "date", "series": "desc", "reportName": rn,
        "startDate": d0.strftime("%Y%m%d"), "endDate": d1.strftime("%Y%m%d"), "businessCode": "all", "autoSearch": "N",
        "finalReport": "recent"}).decode("utf-8", "replace"))
    rows = {}
    for rn, kind in KR_REPORTS:
        for page in range(1, 30):
            h = search(rn, page)
            got = parse_dart_rows(h)
            for r in got:
                if "철회" in r["title"] or "자회사" in r["title"]:
                    continue
                code = stock_code(r["corp_code"], popup)
                until = (datetime.fromisoformat(r["date"]) + timedelta(days=KR_DAYS_BY.get(kind, KR_DAYS))).date().isoformat()
                if code and (code not in rows or until > rows[code]["until"]):     # 가장 오래 막는 공시를 남김
                    rows[code] = {"date": r["date"], "kind": kind, "corp": r["corp"], "title": r["title"][:60], "until": until}
            m = re.search(r"\[총 ([\d,]+)건\]", h)
            if not got or not m or page * 100 >= int(m.group(1).replace(",", "")):
                break
    _save("kr_bad.json", {"updated": now.isoformat(), "rows": rows})
    return len(rows)


def quarters(now: datetime, n: int = 14) -> list[str]:
    """지금 분기(진행 중 포함)부터 거꾸로 n 개: CY2026Q4, CY2026Q3, ..."""
    y, q = now.year, (now.month - 1) // 3 + 1
    out = []
    for _ in range(n):
        out.append(f"CY{y}Q{q}")
        q -= 1
        if q == 0:
            y, q = y - 1, 4
    return out


def _qi(label: str) -> int:
    """'CY2026Q3' → 분기 번호 (연속 정수)."""
    return int(label[2:6]) * 4 + int(label[7]) - 1


def sue_table(frames: dict[str, list[dict]], now: datetime) -> dict[int, dict]:
    """분기별 EPS 표(frames) → 회사(CIK)별 최근 분기 SUE. 분기 끝이 US_DAYS 일 안인 것만."""
    by = {}
    for q, rows in frames.items():
        for r in rows:
            by.setdefault(r["cik"], {})[_qi(q)] = (r["val"], r["end"])
    cut = (now - timedelta(days=US_DAYS)).date().isoformat()
    out = {}
    for cik, v in by.items():
        i = max(v)
        if v[i][1] < cut:
            continue

        def diff(k):
            return v[k][0] - v[k - 4][0] if k in v and k - 4 in v else None
        d = diff(i)
        hist = [x for x in (diff(k) for k in range(i - 1, i - 9, -1)) if x is not None]
        if d is None or len(hist) < 4:
            continue
        sd = statistics.stdev(hist)
        if sd > 0:
            out[cik] = {"sue": d / sd, "end": v[i][1], "eps": v[i][0], "eps_ly": v[i - 4][0]}
    return out


def refresh_us(now: datetime, get=None) -> int:
    """SEC XBRL frames(분기마다 모든 회사의 희석 EPS, 없으면 기본 EPS) → SUE ≤ US_SUE 인 종목 → us_bad.json."""
    get = get or (lambda url: json.loads(_req(url, headers=UA_SEC, gap=0.2, timeout=60)))
    tick = get("https://www.sec.gov/files/company_tickers.json")
    tickers = {}
    for t in tick.values():
        tickers.setdefault(int(t["cik_str"]), []).append(t["ticker"].upper())
    frames = {}
    for q in quarters(now):
        rows = {}
        for tag in ("EarningsPerShareBasic", "EarningsPerShareDiluted"):        # 희석이 있으면 덮어씀
            try:
                for r in get(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD-per-shares/{q}.json").get("data", []):
                    rows[r["cik"]] = r
            except Exception as e:                       # 아직 없는 분기(404) 등
                log.debug("frames %s %s: %s", tag, q, e)
        if rows:
            frames[q] = list(rows.values())
    bad_rows = {}
    for cik, s in sue_table(frames, now).items():
        if s["sue"] <= US_SUE:
            for t in tickers.get(cik, []):
                bad_rows[t] = {**s, "sue": round(s["sue"], 2)}
    _save("us_bad.json", {"updated": now.isoformat(), "rows": bad_rows})
    return len(bad_rows)


def _fresh(name: str, now: datetime, hours: float = 20) -> bool:
    u = _load(name).get("updated")
    try:
        return u and (now - datetime.fromisoformat(u)).total_seconds() < hours * 3600
    except ValueError:
        return False


def loop(cfg_fn, stop: threading.Event, every: float = 1800) -> None:
    """30분마다: 받은 지 20시간 넘었으면 다시 받음. 실패하면 30분 뒤 다시 (예전 파일은 그대로 씀)."""
    global FOLDER
    from . import discover as us
    while not stop.is_set():
        msg = []
        try:
            cfg = cfg_fn()
            FOLDER = os.path.join(cfg.data_dir, "filings")
            now = datetime.now(KST)
            for name, fn, label in (("kr_bad.json", refresh_kr, "국내 유상증자·CB"), ("us_bad.json", refresh_us, "미국 실적 쇼크")):
                if not _fresh(name, now):
                    try:
                        n = fn(now)
                        log.info("공시 필터 %s %d종목", label, n)
                    except Exception as e:
                        log.info("공시 필터 %s 받기 실패: %s", label, e)
                        msg.append(f"{label} 받기 실패")
                msg.append(f"{label} {len(_load(name).get('rows') or {})}종목 안 삼")
            us.beat(cfg.data_dir, "filings", " · ".join(msg))
        except Exception as e:
            log.info("공시 필터 실패: %s", e)
        stop.wait(every)
