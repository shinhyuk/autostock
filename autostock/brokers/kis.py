"""한국투자증권 Open API (해외주식) 시세/주문.

엔드포인트와 TR ID는 공식 샘플(github.com/koreainvestment/open-trading-api)을 따른다.
미국 주식은 API로 시장가 주문이 안 되므로(모의투자는 지정가만) 현재가에서
약간 불리한 가격의 지정가로 즉시 체결을 노리고, 일정 시간 안에 안 되면 취소한다.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from .. import market_hours
from ..market_hours import ET
from ..models import Bar, Fill, Position, Quote

log = logging.getLogger("kis")
KST = ZoneInfo("Asia/Seoul")

BASE = {
    "real": "https://openapi.koreainvestment.com:9443",
    "demo": "https://openapivts.koreainvestment.com:29443",
}
# SOXL/SOXS는 NYSE Arca 상장 → 시세 코드 AMS, 주문 코드 AMEX
EXCD_QUOTE = {"SOXL": "AMS", "SOXS": "AMS", "TSM": "NYS", "SGOV": "AMS"}     # 표에 없으면 나스닥(NAS)
_ORDER_CODE = {"NAS": "NASD", "NYS": "NYSE", "AMS": "AMEX"}


class _OrderCodes(dict):
    def __missing__(self, symbol: str) -> str:
        return _ORDER_CODE[EXCD_QUOTE.get(symbol, "NAS")]


EXCD_ORDER = _OrderCodes()
EXCD_DAY = {"NAS": "BAQ", "NYS": "BAY", "AMS": "BAA"}           # 주간거래 시세 코드


def _is_day() -> bool:
    s = market_hours.current(market_hours.now_et())
    return bool(s and s.name == "day")


def _extended() -> bool:
    s = market_hours.current(market_hours.now_et())
    return bool(s and s.name != "regular")


def _excd(symbol: str) -> str:
    code = EXCD_QUOTE.get(symbol, "NAS")
    return EXCD_DAY[code] if _is_day() else code


class KISError(RuntimeError):
    pass


class KISClient:
    def __init__(self, app_key: str, app_secret: str, env: str = "demo", data_dir: str = "data"):
        if env not in BASE:
            raise ValueError("KIS_ENV는 demo 또는 real")
        if not app_key or not app_secret:
            raise ValueError("KIS_APP_KEY / KIS_APP_SECRET 이 필요합니다")
        self.key, self.secret, self.env = app_key, app_secret, env
        self.base = BASE[env]
        self.token_path = os.path.join(data_dir, f"kis_token_{env}.json")
        # 초당 호출 제한: 모의 2건, 실전 20건(신규 계좌는 한동안 더 낮음). 봇은 호출이 적으니 넉넉히 띄운다.
        self.min_gap = 1.0 if env == "demo" else 0.4
        self._last = 0.0
        self._token = ""
        self._exp = 0.0
        self.http = requests.Session()

    def _auth(self) -> str:
        if self._token and time.time() < self._exp - 600:
            return self._token
        if os.path.exists(self.token_path):
            with open(self.token_path) as f:
                t = json.load(f)
            if t.get("key") == self.key[-6:] and time.time() < t["exp"] - 600:
                self._token, self._exp = t["token"], t["exp"]
                return self._token
        r = self.http.post(f"{self.base}/oauth2/tokenP", timeout=10, json={
            "grant_type": "client_credentials", "appkey": self.key, "appsecret": self.secret})
        if r.status_code != 200:
            raise KISError(f"토큰 발급 실패 {r.status_code}: {r.text[:200]}")
        j = r.json()
        self._token, self._exp = j["access_token"], time.time() + int(j.get("expires_in", 86400))
        os.makedirs(os.path.dirname(self.token_path) or ".", exist_ok=True)
        self._last = time.time()
        with open(self.token_path, "w") as f:      # 토큰 발급은 분당 1회 제한 → 파일 캐시
            json.dump({"token": self._token, "exp": self._exp, "key": self.key[-6:]}, f)
        os.chmod(self.token_path, 0o600)
        return self._token

    def call(self, method: str, path: str, tr_id: str, payload: dict) -> dict:
        for attempt in range(1, 5):
            try:
                j = self._call_once(method, path, tr_id, payload)
            except (requests.ConnectionError, requests.Timeout):
                # 조회는 다시 보내도 안전하다. 주문(POST)은 서버가 받았을 수 있으므로 재전송하지 않는다.
                if method != "GET" or attempt == 4:
                    raise
                self.http = requests.Session()       # 끊긴 keep-alive 연결을 버린다
                time.sleep(attempt)
                continue
            # EGW00201 = 초당 거래건수 초과. 게이트웨이에서 거절된 것이라 처리되지 않았으므로 재시도해도 안전.
            if j.get("msg_cd") != "EGW00201" or attempt == 4:
                break
            time.sleep(attempt)
        if str(j.get("rt_cd")) != "0":
            raise KISError(f"{path} [{j.get('msg_cd')}] {j.get('msg1')}")
        return j

    def _call_once(self, method: str, path: str, tr_id: str, payload: dict) -> dict:
        token = self._auth()
        wait = self.min_gap - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        headers = {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {token}",
            "appkey": self.key, "appsecret": self.secret,
            "tr_id": tr_id, "custtype": "P",
        }
        url = self.base + path
        try:
            if method == "GET":
                r = self.http.get(url, headers=headers, params=payload, timeout=10)
            else:
                r = self.http.post(url, headers=headers, json=payload, timeout=10)
        finally:
            self._last = time.time()
        try:
            return r.json()
        except ValueError:
            raise KISError(f"{path} HTTP {r.status_code}: {r.text[:200]}") from None


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


class KISMarket:
    def __init__(self, client: KISClient):
        self.c = client

    def quote(self, symbol: str) -> Quote:
        j = self.c.call("GET", "/uapi/overseas-price/v1/quotations/price", "HHDFS00000300",
                        {"AUTH": "", "EXCD": _excd(symbol), "SYMB": symbol})
        o = j["output"]
        last = _num(o.get("last"))
        if last <= 0:
            raise KISError(f"{symbol} 현재가 없음: {o}")
        return Quote(symbol, last, _num(o.get("base")))

    def book(self, symbol: str) -> tuple[float, float] | None:
        """(매수1호가, 매도1호가). 조회가 안 되면 None — 호출부는 현재가 기준으로 주문한다."""
        try:
            j = self.c.call("GET", "/uapi/overseas-price/v1/quotations/inquire-asking-price", "HHDFS76200100",
                            {"AUTH": "", "EXCD": _excd(symbol), "SYMB": symbol})
            o = j.get("output2") or {}
            if isinstance(o, list):
                o = o[0] if o else {}
            bid, ask = _num(o.get("pbid1")), _num(o.get("pask1"))
            return (bid, ask) if bid > 0 and ask >= bid else None
        except (KISError, requests.RequestException) as e:
            log.warning("호가 조회 실패: %s", e)
            return None

    def book_levels(self, symbol: str, depth: int = 10) -> dict:
        """호가창: 매도·매수 호가와 잔량 (미국은 계좌 권한에 따라 1호가만 올 수 있다)."""
        j = self.c.call("GET", "/uapi/overseas-price/v1/quotations/inquire-asking-price", "HHDFS76200100",
                        {"AUTH": "", "EXCD": _excd(symbol), "SYMB": symbol})
        o = j.get("output2") or {}
        if isinstance(o, list):
            o = o[0] if o else {}
        asks, bids = [], []
        for i in range(1, depth + 1):
            pa, pb = _num(o.get(f"pask{i}")), _num(o.get(f"pbid{i}"))
            if pa > 0:
                asks.append([pa, _num(o.get(f"vask{i}"))])
            if pb > 0:
                bids.append([pb, _num(o.get(f"vbid{i}"))])
        o1 = j.get("output1") or {}
        if isinstance(o1, list):
            o1 = o1[0] if o1 else {}
        return {"asks": asks, "bids": bids, "last": _num(o1.get("last")) or None}

    def daily_ranges(self, symbol: str, n: int = 8) -> list[tuple[str, float]]:
        """최근 일봉의 (날짜 YYYYMMDD, 하루 변동폭 % = (고가-저가)/시가). 최신순."""
        j = self.c.call("GET", "/uapi/overseas-price/v1/quotations/dailyprice", "HHDFS76240000",
                        {"AUTH": "", "EXCD": EXCD_QUOTE.get(symbol, "NAS"), "SYMB": symbol, "GUBN": "0", "BYMD": "", "MODP": "1"})
        out = []
        for r in (j.get("output2") or [])[:n]:
            hi, lo = _num(r.get("high")), _num(r.get("low"))
            base = _num(r.get("open")) or _num(r.get("clos"))
            if r.get("xymd") and hi > 0 and lo > 0 and base > 0:
                out.append((r["xymd"], (hi - lo) / base * 100))
        if not out:
            raise KISError(f"일봉 응답에 고가·저가가 없음: {list((j.get('output2') or [{}])[0].keys())[:12]}")
        return out

    def bars(self, symbol: str, n: int = 120) -> list[Bar]:
        j = self.c.call("GET", "/uapi/overseas-price/v1/quotations/inquire-time-itemchartprice",
                        "HHDFS76950200",
                        {"AUTH": "", "EXCD": _excd(symbol), "SYMB": symbol, "NMIN": "1",
                         "PINC": "1", "NEXT": "", "NREC": str(min(n, 120)), "FILL": "", "KEYB": ""})
        out, day = [], _is_day()
        for r in j.get("output2") or []:
            try:
                if day and r.get("kymd") and r.get("khms"):     # 주간거래는 한국시간 필드가 확실
                    ts = datetime.strptime(r["kymd"] + r["khms"], "%Y%m%d%H%M%S").replace(tzinfo=KST).astimezone(ET)
                else:
                    ts = datetime.strptime(r["xymd"] + r["xhms"], "%Y%m%d%H%M%S").replace(tzinfo=ET)
            except (KeyError, ValueError):
                continue
            out.append(Bar(ts, _num(r.get("open")), _num(r.get("high")), _num(r.get("low")),
                           _num(r.get("last")), _num(r.get("evol"))))
        out.sort(key=lambda b: b.ts)       # API는 최신순 → 시간순으로
        return out[-n:]


class KISBroker:
    def __init__(self, client: KISClient, account_no: str, product: str = "01",
                 limit_slip_pct: float = 0.3, fill_timeout: float = 20.0, day_slip_pct: float = 0.5,
                 book=None):
        if len(account_no) != 8:
            raise ValueError("KIS_ACCOUNT_NO는 계좌번호 앞 8자리")
        self.c, self.cano, self.prdt = client, account_no, product
        self.slip, self.timeout, self.day_slip = limit_slip_pct / 100, fill_timeout, day_slip_pct / 100
        self.v = "V" if client.env == "demo" else "T"
        self.book = book             # 호가 조회 함수(없어도 됨)
        self.order_state = ""        # 마지막 주문: ""(안 보냄) · sending · sent · rejected

    def position(self, symbol: str) -> Position | None:
        j = self.c.call("GET", "/uapi/overseas-stock/v1/trading/inquire-balance", self.v + "TTS3012R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt,
                         "OVRS_EXCG_CD": EXCD_ORDER[symbol], "TR_CRCY_CD": "USD",
                         "CTX_AREA_FK200": "", "CTX_AREA_NK200": ""})
        for r in j.get("output1") or []:
            if r.get("ovrs_pdno") == symbol and int(_num(r.get("ovrs_cblc_qty"))) > 0:
                return Position(symbol, int(_num(r["ovrs_cblc_qty"])), _num(r.get("pchs_avg_pric")))
        return None

    def holdings(self) -> list[dict]:
        """계좌의 미국 주식 보유 전체. 실전은 NASD 가 미국 전체, 모의는 거래소별로 따로 조회해 합친다."""
        out: dict[str, dict] = {}
        for ex in (("NASD",) if self.v == "T" else ("NASD", "NYSE", "AMEX")):
            j = self.c.call("GET", "/uapi/overseas-stock/v1/trading/inquire-balance", self.v + "TTS3012R",
                            {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "OVRS_EXCG_CD": ex, "TR_CRCY_CD": "USD",
                             "CTX_AREA_FK200": "", "CTX_AREA_NK200": ""})
            for r in j.get("output1") or []:
                qty = int(_num(r.get("ovrs_cblc_qty")))
                sym = (r.get("ovrs_pdno") or "").strip()
                if qty <= 0 or not sym:
                    continue
                avg, now = _num(r.get("pchs_avg_pric")), _num(r.get("now_pric2"))
                out[sym] = {"symbol": sym, "name": (r.get("ovrs_item_name") or "").strip(), "qty": qty, "avg": avg,
                            "last": now or None,
                            "value": _num(r.get("ovrs_stck_evlu_amt")) or (now * qty if now else None),
                            "pnl": _num(r.get("frcr_evlu_pfls_amt")) if r.get("frcr_evlu_pfls_amt") else None,
                            "pnl_pct": _num(r.get("evlu_pfls_rt")) if r.get("evlu_pfls_rt") else None}
        return sorted(out.values(), key=lambda x: x["symbol"])

    def account_summary(self) -> dict:
        """계좌 전체 자산 (원화 환산): 총자산·원화 예수금·달러 예수금·주식 평가금액·평가손익. 해외주식 체결기준현재잔고."""
        j = self.c.call("GET", "/uapi/overseas-stock/v1/trading/inquire-present-balance",
                        "CTRP6504R" if self.v == "T" else "VTRP6504R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "WCRC_FRCR_DVSN_CD": "01",
                         "NATN_CD": "000", "TR_MKET_CD": "00", "INQR_DVSN_CD": "00"})
        o3 = j.get("output3") or {}
        if isinstance(o3, list):
            o3 = o3[0] if o3 else {}
        usd = next((r for r in (j.get("output2") or []) if (r.get("crcy_cd") or "").strip() == "USD"), {})
        g = lambda d, *ks: next((_num(d[k]) for k in ks if d.get(k) not in (None, "")), None)   # noqa: E731
        out = {"total_krw": g(o3, "tot_asst_amt"),
               "stock_krw": g(o3, "evlu_amt_smtl_amt", "evlu_amt_smtl"),
               "buy_krw": g(o3, "pchs_amt_smtl_amt", "pchs_amt_smtl"),
               "pnl_krw": g(o3, "tot_evlu_pfls_amt", "evlu_pfls_amt_smtl_amt", "evlu_pfls_amt_smtl"),
               "cash_krw": g(o3, "dncl_amt"),
               "deposit_krw": g(o3, "tot_dncl_amt"),
               "withdrawable_krw": g(o3, "wdrw_psbl_tot_amt"),
               "usd_cash": g(usd, "frcr_dncl_amt_2"),
               "usd_orderable": g(usd, "frcr_drwg_psbl_amt_1"),
               "usd_rate": g(usd, "frst_bltn_exrt")}
        if out["total_krw"] is None and out["deposit_krw"] is not None:
            out["total_krw"] = out["deposit_krw"] + (out["stock_krw"] or 0)
        if all(v is None for v in out.values()):
            raise KISError(f"자산 응답에 값이 없음: {list(o3)[:10]}")
        return out

    def realized(self, start: str, end: str) -> dict:
        """증권사가 계산한 기간 실현손익 (해외주식 기간손익, 실전 전용). 날짜·종목별 원화 손익과 합계.
        start/end: YYYYMMDD. 증권사 화면의 '실현손익'과 같은 숫자를 보여주기 위해 쓴다."""
        if self.v != "T":
            raise KISError("모의투자는 기간손익 조회를 지원하지 않음")
        rows = []
        j = self.c.call("GET", "/uapi/overseas-stock/v1/trading/inquire-period-profit", "TTTS3039R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "OVRS_EXCG_CD": "", "NATN_CD": "", "CRCY_CD": "",
                         "PDNO": "", "INQR_STRT_DT": start, "INQR_END_DT": end, "WCRC_FRCR_DVSN_CD": "02",
                         "CTX_AREA_FK200": "", "CTX_AREA_NK200": ""})
        for r in j.get("output1") or []:                    # 한 달 안쪽이면 한 번에 다 온다 (다음 쪽은 받지 않음)
            rows.append({"day": (r.get("trad_day") or "").strip(), "symbol": (r.get("ovrs_pdno") or "").strip(),
                         "qty": int(_num(r.get("slcl_qty"))), "krw": _num(r.get("ovrs_rlzt_pfls_amt")), "pct": _num(r.get("pftrt")),
                         "fee": _num(r.get("stck_sll_tlex"))})
        o2 = j.get("output2") or {}
        if isinstance(o2, list):
            o2 = o2[0] if o2 else {}
        total = _num(o2.get("ovrs_rlzt_pfls_tot_amt")) if o2.get("ovrs_rlzt_pfls_tot_amt") not in (None, "") else sum(r["krw"] for r in rows)
        return {"rows": rows, "total_krw": total, "start": start, "end": end}

    def buying_power(self, symbol: str, price: float) -> float | None:
        """주문 가능 외화 금액(USD). 응답 항목을 확인하지 못하면 None."""
        j = self.c.call("GET", "/uapi/overseas-stock/v1/trading/inquire-psamount", self.v + "TTS3007R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "OVRS_EXCG_CD": EXCD_ORDER[symbol],
                         "OVRS_ORD_UNPR": f"{price:.2f}", "ITEM_CD": symbol})
        o = j.get("output") or {}
        for k in ("ovrs_ord_psbl_amt", "ord_psbl_frcr_amt", "frcr_ord_psbl_amt1"):
            if o.get(k):
                return _num(o[k])
        return None

    def _qty(self, symbol: str) -> int:
        p = self.position(symbol)
        return p.qty if p else 0

    def _order(self, side: str, symbol: str, qty: int, limit: float) -> Fill | None:
        day = _is_day()
        body = {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "OVRS_EXCG_CD": EXCD_ORDER[symbol],
                "PDNO": symbol, "ORD_QTY": str(qty), "OVRS_ORD_UNPR": f"{limit:.2f}",
                "CTAC_TLNO": "", "MGCO_APTM_ODNO": "", "ORD_SVR_DVSN_CD": "0", "ORD_DVSN": "00"}
        if day:                     # 주간거래는 별도 주문 API (실전 전용, 지정가만)
            if self.v == "V":
                raise KISError("모의투자는 주간거래 주문을 지원하지 않습니다")
            path, tr = "/uapi/overseas-stock/v1/trading/daytime-order", "TTTS6036U" if side == "buy" else "TTTS6037U"
        else:
            path = "/uapi/overseas-stock/v1/trading/order"
            body["SLL_TYPE"] = "00" if side == "sell" else ""
            if side == "buy":
                tr = self.v + "TTT1002U"
            else:                   # 미국 매도: 실전 TTTT1006U / 모의 VTTT1001U
                tr = "VTTT1001U" if self.v == "V" else "TTTT1006U"
        before = self._qty(symbol)
        self.order_state = "sending"            # 네트워크 오류로 응답을 못 받으면 '보냈을 수도 있음'으로 남는다
        try:
            j = self.c.call("POST", path, tr, body)
        except KISError:
            self.order_state = "rejected"       # 증권사가 거절 → 주문 없음
            raise
        self.order_state = "sent"
        odno = (j.get("output") or {}).get("ODNO", "")
        log.info("주문 접수 %s %s x%d @%.2f (주문번호 %s)", side, symbol, qty, limit, odno)

        filled, deadline = 0, time.time() + self.timeout
        while time.time() < deadline:
            time.sleep(2)
            filled = abs(self._qty(symbol) - before)
            if filled >= qty:
                break
        if filled < qty:
            self._cancel(symbol, odno, qty - filled, day)
            time.sleep(1.5)
            filled = abs(self._qty(symbol) - before)   # 취소 직전 체결분 반영
        if filled <= 0:
            log.warning("체결 확인 안 됨(취소 요청함, 나중에 체결될 수 있음): %s %s 주문번호 %s", side, symbol, odno)
            return None
        return Fill(symbol, side, min(filled, qty), self._fill_price(symbol, side, odno) or limit)

    def open_orders(self) -> list[dict]:
        """미체결 주문 (실전 전용, 미국 전체). [{symbol, side, qty, price, odno}]. 모의투자는 조회 API 가 없어 빈 목록."""
        if self.v == "V":
            return []
        j = self.c.call("GET", "/uapi/overseas-stock/v1/trading/inquire-nccs", "TTTS3018R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "OVRS_EXCG_CD": "NASD", "SORT_SQN": "DS",
                         "CTX_AREA_FK200": "", "CTX_AREA_NK200": ""})
        out = []
        for r in j.get("output") or []:
            q = int(_num(r.get("nccs_qty")))
            sym = (r.get("pdno") or "").strip()
            if q > 0 and sym:
                out.append({"symbol": sym, "side": "sell" if r.get("sll_buy_dvsn_cd") == "01" else "buy", "qty": q,
                            "price": _num(r.get("ft_ord_unpr3")), "odno": r.get("odno", "")})
        return out

    def _cancel(self, symbol: str, odno: str, qty: int, day: bool = False) -> None:
        body = {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "OVRS_EXCG_CD": EXCD_ORDER[symbol],
                "PDNO": symbol, "ORGN_ODNO": odno, "RVSE_CNCL_DVSN_CD": "02",
                "ORD_QTY": str(qty), "OVRS_ORD_UNPR": "0", "MGCO_APTM_ODNO": "", "ORD_SVR_DVSN_CD": "0"}
        try:
            if day:
                self.c.call("POST", "/uapi/overseas-stock/v1/trading/daytime-order-rvsecncl", "TTTS6038U",
                            {**body, "CTAC_TLNO": ""})
            else:
                self.c.call("POST", "/uapi/overseas-stock/v1/trading/order-rvsecncl", self.v + "TTT1004U", body)
        except KISError as e:       # 이미 전량 체결된 경우 등
            log.warning("주문 취소 실패(이미 체결됐을 수 있음): %s", e)

    def _fill_price(self, symbol: str, side: str, odno: str) -> float | None:
        """체결내역에서 평균 체결가 조회. 실패하면 None(호출부가 지정가로 대체)."""
        if side == "buy":
            p = self.position(symbol)
            if p and p.avg_price > 0:
                return p.avg_price
        try:
            today = datetime.now(KST)
            demo = self.v == "V"       # 모의투자는 전체 조회만 가능
            j = self.c.call("GET", "/uapi/overseas-stock/v1/trading/inquire-ccnl", self.v + "TTS3035R", {
                "CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "PDNO": "" if demo else symbol,
                "ORD_STRT_DT": (today - timedelta(days=1)).strftime("%Y%m%d"),
                "ORD_END_DT": today.strftime("%Y%m%d"),
                "SLL_BUY_DVSN": "00", "CCLD_NCCS_DVSN": "00",
                "OVRS_EXCG_CD": "" if demo else EXCD_ORDER[symbol], "SORT_SQN": "DS",
                "ORD_DT": "", "ORD_GNO_BRNO": "", "ODNO": "",
                "CTX_AREA_NK200": "", "CTX_AREA_FK200": ""})
            for r in j.get("output") or []:
                if r.get("odno") == odno and _num(r.get("ft_ccld_unpr3")) > 0:
                    return _num(r["ft_ccld_unpr3"])
        except KISError as e:
            log.warning("체결가 조회 실패, 지정가로 대체: %s", e)
        return None

    def _limit(self, side: str, symbol: str, ref: float) -> float:
        """즉시 체결을 노리는 지정가. 현재가에 여유를 주되, 호가가 그보다 멀면 호가까지 따라간다(상한 있음).
        거래가 뜸한 시간대에는 현재가(마지막 체결가)와 실제 호가가 크게 벌어져 있기 때문."""
        slip, cap = (self.day_slip, 0.015) if _extended() else (self.slip, 0.008)
        bk = self.book(symbol) if self.book else None
        if side == "buy":
            px = ref * (1 + slip)
            if bk:
                px = min(max(px, bk[1]), ref * (1 + cap))
        else:
            px = ref * (1 - slip)
            if bk:
                px = max(min(px, bk[0]), ref * (1 - cap))
        return round(px, 2)

    def buy(self, symbol: str, qty: int, ref_price: float) -> Fill | None:
        return self._order("buy", symbol, qty, self._limit("buy", symbol, ref_price))

    def buy_now(self, symbol: str, qty: int, ref_price: float, pct: float = 3.0) -> Fill | None:
        """바로 사기: 미국 매수는 시장가가 없어서, 지금가·매도호가 중 높은 값보다 pct% 위 지정가로 낸다.
        지정가가 매도호가보다 높으므로 매도호가에 즉시 체결된다 (실제 체결가는 보통 지금 호가 근처)."""
        bk = self.book(symbol) if self.book else None
        base = max(ref_price, bk[1]) if bk and bk[1] else ref_price
        px = base * (1 + pct / 100)
        if _extended():             # 시간외는 호가가 얇아 매도호가가 멀 수 있음 → 지금가보다 6% 넘게는 안 씀
            px = min(px, ref_price * 1.06)
        return self._order("buy", symbol, qty, round(px, 2))

    def sell(self, symbol: str, qty: int, ref_price: float) -> Fill | None:
        return self._order("sell", symbol, qty, self._limit("sell", symbol, ref_price))


# ── 국내 주식 (코스피·코스닥) ─────────────────────────────────
# 12/9 사용자 '국장도 시간외 바로 사': 넥스트레이드(NXT) 프리마켓 08:00~08:50 · 애프터마켓 15:30~20:00 에 지정가로 주문.
NXT_PRE, NXT_POST = ((8, 0), (8, 50)), ((15, 30), (20, 0))


def kr_ext_now(now: datetime | None = None) -> bool:
    """지금이 넥스트레이드 프리·애프터마켓 시간인지 (평일 기준, 휴장일은 부르는 쪽이 거른다)."""
    now = (now or datetime.now(KST)).astimezone(KST)
    t = (now.hour, now.minute)
    return now.weekday() < 5 and (NXT_PRE[0] <= t < NXT_PRE[1] or NXT_POST[0] <= t < NXT_POST[1])


def kr_tick(px: float) -> int:
    """국내 주식 호가 단위 (2023년 개편, 코스피·코스닥 공통). ETF 는 5원 단위라 이 값의 배수면 맞다."""
    for lim, t in ((2000, 1), (5000, 5), (20000, 10), (50000, 50), (200000, 100), (500000, 500)):
        if px < lim:
            return t
    return 1000


def kr_round(px: float, up: bool) -> int:
    t = kr_tick(px)
    return int(-(-px // t) * t) if up else int(px // t * t)

# TR ID·항목은 공식 샘플 examples_llm/domestic_stock (order_cash · inquire_balance · inquire_psbl_rvsecncl ·
# inquire_psbl_order · order_rvsecncl · inquire_daily_ccld) 을 따른다. 종목은 6자리 코드, 금액은 원.
class KISDomesticBroker:
    def __init__(self, client: KISClient, account_no: str, product: str = "01", fill_timeout: float = 20.0):
        if len(account_no) != 8:
            raise ValueError("KIS_ACCOUNT_NO는 계좌번호 앞 8자리")
        self.c, self.cano, self.prdt, self.timeout = client, account_no, product, fill_timeout
        self.v = "V" if client.env == "demo" else "T"
        self.order_state = ""

    def holdings(self) -> list[dict]:
        out = []
        fk = nk = ""
        for _ in range(5):                                   # 연속 조회 (보유 종목이 많을 때)
            j = self.c.call("GET", "/uapi/domestic-stock/v1/trading/inquire-balance", self.v + "TTC8434R",
                            {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "AFHR_FLPR_YN": "N", "OFL_YN": "",
                             "INQR_DVSN": "02", "UNPR_DVSN": "01", "FUND_STTL_ICLD_YN": "N", "FNCG_AMT_AUTO_RDPT_YN": "N",
                             "PRCS_DVSN": "00", "CTX_AREA_FK100": fk, "CTX_AREA_NK100": nk})
            for r in j.get("output1") or []:
                qty = int(_num(r.get("hldg_qty")))
                code = (r.get("pdno") or "").strip()
                if qty <= 0 or not code:
                    continue
                last = _num(r.get("prpr"))
                out.append({"symbol": code, "name": (r.get("prdt_name") or "").strip(), "qty": qty,
                            "avg": _num(r.get("pchs_avg_pric")), "last": last or None,
                            "value": _num(r.get("evlu_amt")) or (last * qty if last else None),
                            "pnl": _num(r.get("evlu_pfls_amt")) if r.get("evlu_pfls_amt") else None,
                            "pnl_pct": _num(r.get("evlu_pfls_rt")) if r.get("evlu_pfls_rt") else None})
            fk, nk = (j.get("ctx_area_fk100") or "").strip(), (j.get("ctx_area_nk100") or "").strip()
            if not nk:
                break
        return out

    def cash(self) -> dict:
        """원화 예수금 요약 (inquire-balance output2)."""
        j = self.c.call("GET", "/uapi/domestic-stock/v1/trading/inquire-balance", self.v + "TTC8434R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "AFHR_FLPR_YN": "N", "OFL_YN": "",
                         "INQR_DVSN": "02", "UNPR_DVSN": "01", "FUND_STTL_ICLD_YN": "N", "FNCG_AMT_AUTO_RDPT_YN": "N",
                         "PRCS_DVSN": "00", "CTX_AREA_FK100": "", "CTX_AREA_NK100": ""})
        o = (j.get("output2") or [{}])
        o = o[0] if isinstance(o, list) and o else (o or {})
        return {"deposit": _num(o.get("dnca_tot_amt")), "d2": _num(o.get("prvs_rcdl_excc_amt")),
                "stock": _num(o.get("scts_evlu_amt")), "total": _num(o.get("tot_evlu_amt"))}

    def account_assets(self) -> dict:
        """계좌 전체 자산 (국내주식 + 해외주식 + 원화·외화 예수금, 원화 환산). 투자계좌자산현황조회 CTRP6548R
        (공식 샘플 examples_llm/domestic_stock/inquire_account_balance, HTS [0891] 계좌 자산비중). 실전 전용."""
        if self.v == "V":
            return {}
        j = self.c.call("GET", "/uapi/domestic-stock/v1/trading/inquire-account-balance", "CTRP6548R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "INQR_DVSN_1": "", "BSPR_BF_DT_APLY_YN": ""})
        o = j.get("output2") or {}
        o = o[0] if isinstance(o, list) and o else (o if isinstance(o, dict) else {})
        g = lambda k: _num(o[k]) if o.get(k) not in (None, "") else None   # noqa: E731
        return {"total": g("tot_asst_amt"), "net": g("nass_tot_amt"), "cash": g("tot_dncl_amt"),
                "frcr": g("frcr_evlu_tota"), "ovrs_stock": g("ovrs_stck_evlu_amt1")}

    def name(self, code: str) -> str:
        """종목코드 → 한글 종목명 (주식기본조회 CTPF1002R). 없는 코드면 빈 문자열."""
        try:
            j = self.c.call("GET", "/uapi/domestic-stock/v1/quotations/search-stock-info", "CTPF1002R",
                            {"PRDT_TYPE_CD": "300", "PDNO": code})
        except KISError:
            return ""
        o = j.get("output") or {}
        return (o.get("prdt_abrv_name") or o.get("prdt_name") or "").strip()

    def movers(self, kind: str = "up") -> list[dict]:
        """오늘 등락률 상위(up)·하위(down)·거래량 상위(volume) 국내 주식. [{symbol, name, pct, price}].
        공식 샘플 ranking/fluctuation(FHPST01700000) · quotations/volume-rank(FHPST01710000) 의 항목을 따른다."""
        if kind == "volume":
            j = self.c.call("GET", "/uapi/domestic-stock/v1/quotations/volume-rank", "FHPST01710000",
                            {"FID_COND_MRKT_DIV_CODE": "J", "FID_COND_SCR_DIV_CODE": "20171", "FID_INPUT_ISCD": "0000",
                             "FID_DIV_CLS_CODE": "0", "FID_BLNG_CLS_CODE": "0", "FID_TRGT_CLS_CODE": "111111111",
                             "FID_TRGT_EXLS_CLS_CODE": "0000000000", "FID_INPUT_PRICE_1": "", "FID_INPUT_PRICE_2": "",
                             "FID_VOL_CNT": "", "FID_INPUT_DATE_1": ""})
        else:
            j = self.c.call("GET", "/uapi/domestic-stock/v1/ranking/fluctuation", "FHPST01700000",
                            {"fid_cond_mrkt_div_code": "J", "fid_cond_scr_div_code": "20170", "fid_input_iscd": "0000",
                             "fid_rank_sort_cls_code": "0" if kind == "up" else "1", "fid_input_cnt_1": "0",
                             "fid_prc_cls_code": "0", "fid_input_price_1": "", "fid_input_price_2": "", "fid_vol_cnt": "",
                             "fid_trgt_cls_code": "0", "fid_trgt_exls_cls_code": "0", "fid_div_cls_code": "0",
                             "fid_rsfl_rate1": "", "fid_rsfl_rate2": ""})
        out = []
        for r in j.get("output") or []:
            code = (r.get("stck_shrn_iscd") or r.get("mksc_shrn_iscd") or "").strip()
            if code:
                out.append({"symbol": code, "name": (r.get("hts_kor_isnm") or "").strip(),
                            "pct": _num(r.get("prdy_ctrt")), "price": _num(r.get("stck_prpr"))})
        return out

    def buying_power(self, code: str, price: float) -> float | None:
        """미수 없이 살 수 있는 금액(원). 시장가 기준."""
        j = self.c.call("GET", "/uapi/domestic-stock/v1/trading/inquire-psbl-order", self.v + "TTC8908R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "PDNO": code, "ORD_UNPR": "",
                         "ORD_DVSN": "01", "CMA_EVLU_AMT_ICLD_YN": "N", "OVRS_ICLD_YN": "N"})
        o = j.get("output") or {}
        for k in ("nrcvb_buy_amt", "ord_psbl_cash"):
            if o.get(k) not in (None, ""):
                return _num(o[k])
        return None

    def open_orders(self) -> list[dict]:
        """정정·취소 가능한(아직 안 끝난) 주문. [{symbol, side, qty, price, odno, orgno}]. 모의투자는 조회 API 가 없어 빈 목록."""
        if self.v == "V":
            return []
        j = self.c.call("GET", "/uapi/domestic-stock/v1/trading/inquire-psbl-rvsecncl", "TTTC0084R",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "INQR_DVSN_1": "0", "INQR_DVSN_2": "0",
                         "CTX_AREA_FK100": "", "CTX_AREA_NK100": ""})
        out = []
        for r in j.get("output") or []:
            q = int(_num(r.get("psbl_qty")))
            code = (r.get("pdno") or "").strip()
            if q > 0 and code:
                out.append({"symbol": code, "side": "sell" if r.get("sll_buy_dvsn_cd") == "01" else "buy", "qty": q,
                            "price": _num(r.get("ord_unpr")), "odno": r.get("odno", ""), "orgno": r.get("ord_gno_brno", "")})
        return out

    def _qty(self, code: str) -> int:
        return next((h["qty"] for h in self.holdings() if h["symbol"] == code), 0)

    def _avg(self, code: str) -> float | None:
        return next((h["avg"] for h in self.holdings() if h["symbol"] == code and h["avg"]), None)

    def nxt_quote(self, code: str) -> dict | None:
        """넥스트레이드 지금가·1호가 {last, ask, bid}. NXT 에서 안 거래되는 종목이면 None."""
        try:
            j = self.c.call("GET", "/uapi/domestic-stock/v1/quotations/inquire-price", "FHKST01010100",
                            {"FID_COND_MRKT_DIV_CODE": "NX", "FID_INPUT_ISCD": code})
        except KISError:
            return None
        last = _num((j.get("output") or {}).get("stck_prpr"))
        if last <= 0:
            return None
        ask = bid = 0.0
        try:
            k = self.c.call("GET", "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn", "FHKST01010200",
                            {"FID_COND_MRKT_DIV_CODE": "NX", "FID_INPUT_ISCD": code})
            o = k.get("output1") or {}
            ask, bid = _num(o.get("askp1")), _num(o.get("bidp1"))
        except KISError:
            pass
        return {"last": last, "ask": ask, "bid": bid}

    @staticmethod
    def nxt_limit(side: str, q: dict) -> int:
        """시간외(NXT)는 시장가가 없어 바로 체결될 지정가: 매수 = 매도1호가(없으면 지금가)+2%, 지금가+5% 넘지 않게.
        매도 = 매수1호가(없으면 지금가)−2%, 지금가−5% 밑으로는 안 내림. 호가 단위로 맞춤."""
        last = q["last"]
        if side == "buy":
            return kr_round(min(max(last, q.get("ask") or 0) * 1.02, last * 1.05), up=True)
        b = q.get("bid") or last
        return kr_round(max(min(last, b) * 0.98, last * 0.95), up=False)

    def _cancel(self, code: str, odno: str, orgno: str, excg: str = "KRX") -> None:
        try:
            self.c.call("POST", "/uapi/domestic-stock/v1/trading/order-rvsecncl", self.v + "TTC0013U",
                        {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "KRX_FWDG_ORD_ORGNO": orgno, "ORGN_ODNO": odno,
                         "ORD_DVSN": "00" if excg == "NXT" else "01", "RVSE_CNCL_DVSN_CD": "02", "ORD_QTY": "0", "ORD_UNPR": "0",
                         "QTY_ALL_ORD_YN": "Y", "EXCG_ID_DVSN_CD": excg})
        except KISError as e:
            log.warning("국내 주문 취소 실패(이미 체결됐을 수 있음): %s", e)

    def _fill_price(self, code: str, side: str, odno: str, excg: str = "KRX") -> float | None:
        try:
            d = datetime.now(KST).strftime("%Y%m%d")
            j = self.c.call("GET", "/uapi/domestic-stock/v1/trading/inquire-daily-ccld", self.v + "TTC0081R",
                            {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "INQR_STRT_DT": d, "INQR_END_DT": d,
                             "SLL_BUY_DVSN_CD": "01" if side == "sell" else "02", "PDNO": code, "CCLD_DVSN": "01",
                             "INQR_DVSN": "00", "INQR_DVSN_3": "00", "ORD_GNO_BRNO": "", "ODNO": odno, "INQR_DVSN_1": "",
                             "CTX_AREA_FK100": "", "CTX_AREA_NK100": "", "EXCG_ID_DVSN_CD": excg})
            for r in j.get("output1") or []:
                if r.get("odno") == odno and _num(r.get("avg_prvs")) > 0:
                    return _num(r["avg_prvs"])
        except KISError as e:
            log.warning("국내 체결가 조회 실패: %s", e)
        return None

    def _order(self, side: str, code: str, qty: int) -> Fill | None:
        """정규장: KRX 시장가. 넥스트레이드 프리·애프터마켓: NXT 지정가(바로 체결되는 값).
        → 20초 안에 잔고로 체결 확인, 안 되면 남은 수량 취소."""
        tr = self.v + ("TTC0012U" if side == "buy" else "TTC0011U")
        excg, dvsn, unpr = "KRX", "01", "0"
        if kr_ext_now():
            if self.v == "V":
                raise KISError("모의투자는 넥스트레이드 시간외 주문을 지원하지 않습니다")
            q = self.nxt_quote(code)
            if not q:
                raise KISError("넥스트레이드 시세 없음 (NXT 에서 거래 안 되는 종목일 수 있음 → 정규장에 다시 시도)")
            excg, dvsn, unpr = "NXT", "00", str(self.nxt_limit(side, q))
        body = {"CANO": self.cano, "ACNT_PRDT_CD": self.prdt, "PDNO": code, "ORD_DVSN": dvsn, "ORD_QTY": str(qty),
                "ORD_UNPR": unpr, "EXCG_ID_DVSN_CD": excg, "SLL_TYPE": "01" if side == "sell" else "", "CNDT_PRIC": ""}
        before = self._qty(code)
        self.order_state = "sending"
        try:
            j = self.c.call("POST", "/uapi/domestic-stock/v1/trading/order-cash", tr, body)
        except KISError:
            self.order_state = "rejected"
            raise
        self.order_state = "sent"
        o = j.get("output") or {}
        odno, orgno = o.get("ODNO", ""), o.get("KRX_FWDG_ORD_ORGNO", "")
        log.info("국내 주문 접수 %s %s x%d %s (주문번호 %s)", side, code, qty, f"NXT 지정가 {unpr}원" if excg == "NXT" else "시장가", odno)
        filled, deadline = 0, time.time() + self.timeout
        while time.time() < deadline:
            time.sleep(2)
            filled = abs(self._qty(code) - before)
            if filled >= qty:
                break
        if filled < qty:
            self._cancel(code, odno, orgno, excg)
            time.sleep(1.5)
            filled = abs(self._qty(code) - before)
        if filled <= 0:
            log.warning("국내 체결 확인 안 됨(취소 요청함): %s %s 주문번호 %s", side, code, odno)
            return None
        px = self._fill_price(code, side, odno, excg) or (self._avg(code) if side == "buy" else None)
        return Fill(code, side, min(filled, qty), px or 0.0)

    def buy_now(self, code: str, qty: int, ref_price: float) -> Fill | None:
        f = self._order("buy", code, qty)
        return Fill(f.symbol, f.side, f.qty, f.price or ref_price) if f else None

    def sell(self, code: str, qty: int, ref_price: float) -> Fill | None:
        f = self._order("sell", code, qty)
        return Fill(f.symbol, f.side, f.qty, f.price or ref_price) if f else None
