"""국내 주식(코스피·코스닥) AI 발굴 · 실계좌 매매.

미국 쪽(discover.py)과 같은 장부(Book)·규칙(ATR 첫 손절 → 추적 손절, 목표 도달 시 AI 판단, 84일)을 쓰고,
다른 것만 여기서 정한다: 추천 프롬프트, 시세(Yahoo 6자리.KS/.KQ), 장 시간(09:00~15:20 KST), 주문(한국투자 국내 시장가).
금액 단위는 원 (Book 에 usdkrw=1 로 넘긴다).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta

from pydantic import BaseModel, Field

from . import discover as us
from . import market_hours

log = logging.getLogger("discover_kr")
KST = market_hours.KST
RUN_AT_KST = ((8, 20), (9, 30), (10, 30), (11, 30), (12, 30), (13, 30), (14, 30))   # 장 전 + 장중 한 시간마다 (12/7 사용자: 빨리빨리)
OPEN_T, CLOSE_T = (9, 0), (15, 20)              # 매매 시간 (15:20~15:30 동시호가는 뺌)
# 휴장일 (주말 외). 빠진 날이 있어도 '오늘 코스피 시세가 있는 날에만 주문' 확인이 한 번 더 막는다.
KR_HOLIDAYS = {"2026-12-25", "2026-12-31", "2027-01-01", "2027-02-08", "2027-02-09", "2027-03-01", "2027-05-05",
               "2027-05-13", "2027-08-16", "2027-09-14", "2027-09-15", "2027-09-16", "2027-10-04", "2027-10-11",
               "2027-12-31"}

SYSTEM = """\
당신은 한국 주식(코스피·코스닥)에서 '아직 크게 알려지지 않았지만 앞으로 오를 만한' 종목을 찾는 리서치 담당입니다.
웹 검색으로 최근 2주 뉴스·공시(DART)·발표를 확인하고, 아래 조건을 지켜 후보를 반드시 5개 고르세요 (빈 목록 금지. 근거가 약하면 확신도를 낮게 적으면 됩니다).

찾는 방향:
- 대형 수주·공급 계약 공시, 실적 서프라이즈, 정부 정책(예산·규제 완화) 직접 수혜, 글로벌 빅테크·방산·조선·원전·전력기기·AI 반도체 공급망
- 미국 시장에서 밤사이 크게 움직인 테마의 한국 관련주 (예: 미국 원전주 급등 → 국내 원전 부품주)
- 최근 1년 안에 상장한 기업 중 사업이 빠르게 크는 곳
- 시가총액 상위 10위 안의 초대형주, 레버리지·인버스 ETF, 관리종목·거래정지·투자경고 종목, 스팩은 제외

규칙:
- symbol 은 6자리 종목코드 (예: 005930). 주가 1,000원 이상, 하루 거래대금이 충분한 종목
- 뒤쫓아 사지 말 것: buy_below 는 지금 가격 이하의 '저점' 가격(원). 상한가 근처까지 이미 오른 종목은 제외
- stop 은 buy_below 보다 낮게, target 은 buy_below 보다 높게 (원). 근거 없는 큰 목표 금지
- 이미 보유·대기 중인 종목은 다시 추천하지 말 것
- 근거(thesis)는 한국어 두세 문장, 어떤 뉴스·공시에 근거했는지 포함"""


class KRPick(BaseModel):
    symbol: str = Field(description="6자리 종목코드 (예: 005930)")
    name: str = Field(description="회사 이름")
    theme: str = Field(description="테마 (한국어 짧게)")
    thesis: str = Field(description="오를 만한 근거, 한국어 2~3문장, 근거 뉴스·공시 포함")
    buy_below: float = Field(description="이 가격 이하로 내려오면 매수 (원, 지금가 이하)")
    stop: float = Field(description="손절 가격 (원, buy_below 보다 낮게)")
    target: float = Field(description="목표 가격 (원, buy_below 보다 높게)")
    confidence: float = Field(description="확신도 0~1")
    horizon_days: int = Field(description="예상 보유 기간(일), 5~60")


class KRPicks(BaseModel):
    market_note: str = Field(description="오늘 국내 시장·테마 한 줄 요약 (한국어)")
    picks: list[KRPick] = Field(description="후보 5개 (최소 3개)")


# ── 시세: 6자리 코드 → Yahoo 005930.KS(코스피) / .KQ(코스닥) ──
_SUFFIX: dict[str, str] = {}


def code(sym: str) -> str:
    d = re.sub(r"\D", "", (sym or "").split(".")[0])
    return d.zfill(6) if d else ""


def chart(sym: str, rng: str = "5d", interval: str = "5m", prepost: bool = False) -> dict | None:
    c = code(sym)
    if not c:
        return None
    for suf in ([_SUFFIX[c]] if c in _SUFFIX else [".KS", ".KQ"]):
        d = us.chart(c + suf, rng, interval)
        if d and d["bars"]:
            _SUFFIX[c] = suf
            return d
    return None


def atr_pct(sym: str) -> float | None:
    return us.atr_pct(sym, chart)


def money(v: float) -> str:
    return f"{v:,.0f}원"


# ── 장 시간 ──
def trading_day(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in KR_HOLIDAYS


def session(now: datetime) -> str:
    now = now.astimezone(KST)
    if not trading_day(now.date()):
        return ""
    t = (now.hour, now.minute)
    return "regular" if OPEN_T <= t < CLOSE_T else ""


def market_open_today(now: datetime, quote_fn=us.chart) -> bool:
    """오늘 코스피 지수 시세가 찍혔는지 (휴장일 표에 없는 날 막기). 개장 직후 몇 분은 아직 없을 수 있다."""
    d = quote_fn("^KS11", "1d", "5m")
    if not d or not d["bars"]:
        return False
    return datetime.fromtimestamp(d["bars"][-1][0], KST).date() == now.astimezone(KST).date()


def due(now: datetime, last_run: str) -> str:
    now = now.astimezone(KST)
    if not trading_day(now.date()):
        return ""
    for h, m in RUN_AT_KST:
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        key = f"{t:%Y-%m-%d %H:%M}"
        if t <= now < t + timedelta(minutes=50) and key > last_run:
            return key
    return ""


def context(book: us.Book) -> str:
    held = ", ".join(book.s["positions"]) or "없음"
    wait = ", ".join(o["symbol"] for o in book.s["orders"]) or "없음"
    return (f"오늘(한국) {datetime.now(KST):%Y-%m-%d %H:%M}. 지금 보유: {held}. 매수 대기: {wait}.\n"
            "웹 검색으로 최근 뉴스·공시를 확인하고 조건에 맞는 국내 후보를 골라 주세요.")


def normalize(picks: KRPicks) -> KRPicks:
    for p in picks.picks:
        p.symbol = code(p.symbol)
    return picks


# ── 실계좌 ──
_live: dict = {}


def _broker(lc):
    if "broker" not in _live:
        from .brokers.kis import KISDomesticBroker
        from . import webdata
        _live["broker"] = KISDomesticBroker(webdata._client(lc, lc.kis_real), lc.kis_real.account_no, lc.kis_real.account_product)
    return _live["broker"]


def trader(broker):
    """Book 용 주문 함수 (discover.kis_trader 와 같은 약속)."""
    def trade(side: str, sym: str, qty: int, ref: float):
        trade.last_error, trade.sent = "", False
        broker.order_state = ""
        if qty < 1:
            trade.last_error = "수량 0 (예산·주가 확인)"
            return None
        try:
            f = broker.buy_now(code(sym), qty, ref) if side == "buy" else broker.sell(code(sym), qty, ref)
        except Exception as e:
            log.warning("국내 AI 실매매 %s %s 실패: %s", side, sym, e)
            trade.last_error = f"{type(e).__name__}: {e}"[:120]
            trade.sent = getattr(broker, "order_state", "sending") in ("sending", "sent")
            return None
        trade.sent = getattr(broker, "order_state", "sent") in ("sending", "sent")
        if not f:
            trade.last_error = "체결 확인 안 됨 — 같은 종목은 다시 주문하지 않고 계좌에서 확인"
        return (f.qty, f.price) if f else None

    def account():
        return {"holdings": broker.holdings(), "open": broker.open_orders()}
    trade.last_error, trade.sent, trade.account = "", False, account
    return trade


def enabled(lc) -> bool:
    return bool(getattr(lc, "discover_kr_live", False) and lc.kis_real.ok and len(lc.kis_real.account_no) == 8)


def live_book(live_cfg_fn):
    """국내 실계좌 장부: 예산 = 계좌에서 미수 없이 살 수 있는 원화 전부 (매수 직전 조회)."""
    try:
        lc = live_cfg_fn()
    except Exception:
        return None
    if not enabled(lc):
        return None
    broker = _broker(lc)
    if "trader" not in _live:
        _live["trader"] = trader(broker)
    mx = max(1, int(getattr(lc, "discover_kr_max", 0) or us.LIVE_MAX_POS + 1))
    return us.Book(os.path.join(lc.data_dir, "discover_kr_live"), 1.0, 1e12, us.ALL_CASH_FRAC, mx, _live["trader"],
                   rules=True, atr_fn=atr_pct, market="kr",
                   reviewer=lambda sym, pos, last: us.review_target(lc.model, sym, pos, last, quote_fn=chart, money=money),
                   cash_fn=lambda sym, px: broker.buying_power(code(sym), px))


def paper_book(cfg) -> us.Book:
    """추천 기록·가상 매매 (성적 확인용). 1,000만원 가상."""
    return us.Book(os.path.join(cfg.data_dir, "discover_kr"), 1.0, us.START_KRW, us.POS_FRAC, us.MAX_POS,
                   rules=True, atr_fn=atr_pct, market="kr")


def loop(cfg_fn, stop: threading.Event, every: float = 60, live_cfg_fn=None) -> None:
    """웹 서버 백그라운드: 장 전·오전·오후 국내 추천, 장중(09:00~15:20) 1분마다 사고팔기."""
    while not stop.is_set():
        try:
            cfg = cfg_fn()
            now = datetime.now(KST)
            api = bool(os.environ.get("ANTHROPIC_API_KEY"))
            with us.LOCK:
                book = paper_book(cfg)
                key = due(now, book.s.get("last_run", "")) if api else ""
                if key:
                    book.s["last_run"] = key
                    book.save()
                ctx = context(book)
            if key:
                folder = book.dir
                try:
                    picks, usage = us.ask_claude(cfg.model, ctx, system=SYSTEM, fmt=KRPicks)
                    picks = normalize(picks)
                    with us.LOCK:
                        rows = paper_book(cfg).add_picks(picks, usage, now, chart)
                        live = live_book(live_cfg_fn) if live_cfg_fn else None
                        if live:
                            got = us.buy_now(rows, live, now)
                            log.info("국내 AI 실매수 대기 등록: %s", ", ".join(got) or "없음")
                    log.info("국내 AI 발굴 %s: 후보 %d개, 통과 %d개, 비용 약 $%.3f", key, len(rows), sum(r["ok"] for r in rows),
                             usage.get("usd", 0))
                except Exception as e:
                    log.warning("국내 AI 발굴 실패: %s", e)
                    us._log(folder, "picks.jsonl", {"ts": now.isoformat(), "error": f"{type(e).__name__}: {e}"[:200], "picks": []})
            sess = session(now)
            opened = sess == "regular" and market_open_today(now)
            if opened:
                with us.LOCK:
                    paper_book(cfg).step(now, chart)
                    live = live_book(live_cfg_fn) if live_cfg_fn else None
                    if live:
                        live.step(now, chart)
            lv = live_book(live_cfg_fn) if live_cfg_fn else None
            nxt = next_run(now)
            where = ("장중 · 1분마다 사고팔기 점검" if opened else "장중인데 오늘 코스피 시세가 아직 없음 (휴장?)" if sess
                     else "장 쉬는 시간")
            us.beat(cfg.data_dir, "kr", f"{where} · {'실매매 켜짐' if lv else '추천만'} · AI 보유 {len(lv.s['positions']) if lv else 0}"
                    f" · 주문 대기 {len(lv.s['orders']) if lv else 0}" + (f" · 다음 추천 {nxt:%m/%d %H:%M}" if nxt else ""))
        except Exception as e:
            log.info("국내 AI 루프 오류: %s", e)
            try:
                us.beat(cfg_fn().data_dir, "kr", f"오류: {e}"[:150])
            except Exception:
                pass
        stop.wait(every)


def recent(cfg, n: int = 1) -> list[dict]:
    """최근 추천 회차 (화면용)."""
    try:
        with open(os.path.join(cfg.data_dir, "discover_kr", "picks.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
    except (FileNotFoundError, ValueError):
        return []
    return rows[-n:]


def next_run(now: datetime) -> datetime | None:
    now = now.astimezone(KST)
    for k in range(0, 10):
        d = (now + timedelta(days=k)).date()
        if not trading_day(d):
            continue
        for h, m in RUN_AT_KST:
            t = datetime(d.year, d.month, d.day, h, m, tzinfo=KST)
            if t > now:
                return t
    return None


_ = time  # noqa
