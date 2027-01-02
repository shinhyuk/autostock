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
from . import adapt, filings, market_hours

log = logging.getLogger("discover_kr")
KST = market_hours.KST
RUN_AT_KST = ((8, 0),)   # 12/7 사용자: 추천은 장 시작 1시간 전 한 번 (살 것 + 보유 종목 팔지 점검), 나머지는 속보 감시
OPEN_T, CLOSE_T = (9, 0), (15, 20)              # 매매 시간 (15:20~15:30 동시호가는 뺌)
# 휴장일 (주말 외). 빠진 날이 있어도 '오늘 코스피 시세가 있는 날에만 주문' 확인이 한 번 더 막는다.
KR_HOLIDAYS = {"2026-12-25", "2026-12-31", "2027-01-01", "2027-02-08", "2027-02-09", "2027-03-01", "2027-05-05",
               "2027-05-13", "2027-08-16", "2027-09-14", "2027-09-15", "2027-09-16", "2027-10-04", "2027-10-11",
               "2027-12-27", "2027-12-31"}

SYSTEM = """\
당신은 한국 주식(코스피·코스닥)에서 '아직 크게 알려지지 않았지만 앞으로 오를 만한' 종목을 찾는 리서치 담당입니다.
웹 검색으로 최근 2주 뉴스·공시(DART)·발표를 확인하고, 아래 조건을 지켜 후보를 반드시 5개 고르세요 (빈 목록 금지. 근거가 약하면 확신도를 낮게 적으면 됩니다).

찾는 방향:
- 실적 서프라이즈, 정부 정책(예산·규제 완화) 직접 수혜, 글로벌 빅테크·방산·조선·원전·전력기기·AI 반도체 공급망
- 공급계약(단일판매·공급계약체결) 공시를 근거로 고르지 말 것: 서버가 안 삼 (12/23 백테스트 2016~2026: 공시 뒤 사면
  20일 동안 평균 -1.1%, 매출의 30% 넘는 큰 계약은 -4.6%. 이미 공시 날·다음 날 시가에 반영됨)
- 미국 시장에서 밤사이 크게 움직인 테마의 한국 관련주 (예: 미국 원전주 급등 → 국내 원전 부품주)
- 최근 1년 안에 상장한 기업 중 사업이 빠르게 크는 곳
- 시가총액 상위 10위 안의 초대형주, 레버리지·인버스 ETF, 관리종목·거래정지·투자경고 종목, 스팩은 제외
- 예외: 시장 전체에 분명한 악재가 보이면 후보 하나를 인버스 상품으로 할 수 있음 (최대 5일 보유). 쓸 수 있는 것만:
  {INV}

규칙:
- symbol 은 6자리 종목코드 (예: 005930). 주가 1,000원 이상, 하루 거래대금이 충분한 종목
- 뒤쫓아 사지 말 것: buy_below 는 지금 가격 이하의 '저점' 가격(원). 상한가 근처까지 이미 오른 종목은 제외
- stop 은 buy_below 보다 낮게, target 은 buy_below 보다 높게 (원). 근거 없는 큰 목표 금지
- 이미 보유·대기 중인 종목은 다시 추천하지 말 것
- 최근 90일 안에 유상증자·전환사채 발행을 공시한 종목은 고르지 말 것: 서버가 안 삼 (12/23 백테스트: 그 뒤 지수보다 3~7% 약함)
- 최근 60일 안에 무상증자를 공시한 종목도 고르지 말 것: 서버가 안 삼 (12/27 백테스트: 공시 2~6주 뒤 대조군보다 6~12% 약함)
- 근거(thesis)는 한국어 두세 문장, 어떤 뉴스·공시에 근거했는지 포함
- 검색은 뉴스·공시 확인에만 쓰세요. 현재가를 찾으려고 검색하지 마세요: 가격(buy_below·stop·target)은 아는 범위에서 대략 적으면
  되고, 서버가 실제 시세로 다시 맞춥니다. 종목코드(6자리)만은 정확해야 합니다.
- confidence 는 '보유 기간 안에 손절가보다 목표가에 먼저 닿을 확률'. 부풀리지 말 것 (0.6 미만이면 사지 않음)
- scores 4개(0~10)를 반드시 채우고, confidence 가 그 점수와 맞게: 재료·신선도·근거가 높고 위험이 낮을수록 높게
- 먼저 거시 환경을 확인하세요: 최근 미국 FOMC 결정(금리·점도표), 다음 FOMC·미국 CPI·한국은행 금통위 일정, 원/달러 환율,
  밤사이 미국 증시(나스닥·반도체). market_note 에 '거시: …' 로 두세 문장 쓰고 반영: 긴축·환율 급등·외국인 매도 국면이면
  고평가 성장주·적자 소형주 확신도를 낮추고, 시장 전체가 나빠 보이면 인버스 후보를 고려""".replace("{INV}", us.inverse_text(us.INVERSE_KR))


class KRPick(BaseModel):
    symbol: str = Field(description="6자리 종목코드 (예: 005930)")
    name: str = Field(description="회사 이름")
    theme: str = Field(description="테마 (한국어 짧게)")
    thesis: str = Field(description="오를 만한 근거, 한국어 2~3문장, 근거 뉴스·공시 포함")
    buy_below: float = Field(description="이 가격 이하로 내려오면 매수 (원, 지금가 이하)")
    stop: float = Field(description="손절 가격 (원, buy_below 보다 낮게)")
    target: float = Field(description="목표 가격 (원, buy_below 보다 높게)")
    confidence: float = Field(description=us.CONF_DESC)
    horizon_days: int = Field(description="예상 보유 기간(일), 5~60")
    scores: us.Scores | None = Field(default=None, description="확신도의 근거 점수 4개")


class KRPicks(BaseModel):
    market_note: str = Field(description="거시(미국 금리·FOMC·환율·밤사이 미국 증시) 판단과 오늘 국내 시장·테마 요약, 2~4문장 (한국어)")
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


NXT_PRE, NXT_POST = ((8, 0), (8, 50)), ((15, 30), (20, 0))   # 넥스트레이드 프리·애프터마켓 (12/9 사용자: 시간외도 바로 사)


def session(now: datetime) -> str:
    """'regular' (09:00~15:20) · 'pre' (넥스트레이드 08:00~08:50) · 'post' (넥스트레이드 15:30~20:00) · ''."""
    now = now.astimezone(KST)
    if not trading_day(now.date()):
        return ""
    t = (now.hour, now.minute)
    if OPEN_T <= t < CLOSE_T:
        return "regular"
    if NXT_PRE[0] <= t < NXT_PRE[1]:
        return "pre"
    if NXT_POST[0] <= t < NXT_POST[1]:
        return "post"
    return ""


def nxt_chart(broker, fallback=None):
    """시간외(넥스트레이드) 지금가를 5분봉 한 개처럼 돌려주는 시세 함수. 일봉 등은 야후 그대로.
    NXT 에서 안 거래되는 종목이면 야후(정규장 종가)로 — 주문은 증권사가 거절하고 정규장에 다시 시도한다."""
    fb = fallback or chart

    def q(sym, rng="5d", interval="5m", prepost=True):
        if interval != "5m":
            return fb(sym, rng, interval)
        x = broker.nxt_quote(code(sym)) if code(sym) else None
        if not x:
            return fb(sym, rng, interval)
        px = x["last"]
        return {"meta": {"nxt": True}, "bars": [(int(time.time()), px, px, px, px, 0)]}
    return q


def step_now(live, now: datetime, quote_fn=chart, broker=None) -> None:
    """실계좌 한 번 점검: 정규장은 전부, 넥스트레이드 시간외는 사기·장전 점검·속보 매도만 (손절은 정규장 가격으로)."""
    sess = session(now)
    if sess == "regular":
        live.step(now, quote_fn)
    elif sess in ("pre", "post"):
        br = broker or _live.get("broker")
        live.step(now, nxt_chart(br, quote_fn) if br and quote_fn is chart else quote_fn, ext=True)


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
        if t <= now < now.replace(hour=CLOSE_T[0], minute=CLOSE_T[1], second=0, microsecond=0) and key > last_run:
            return key                                    # 도중에 서버가 꺼졌으면 장 끝날 때까지 따라잡아 돌림
    return ""


def context(book: us.Book) -> str:
    held = ", ".join(book.s["positions"]) or "없음"
    wait = ", ".join(o["symbol"] for o in book.s["orders"]) or "없음"
    now = datetime.now(KST)
    return (f"오늘(한국) {now:%Y-%m-%d %H:%M}. 지금 보유: {held}. 매수 대기: {wait}.\n"
            + us.market_brief(book.dir, now, KST) +
            "위 제목·급등락주에서 먼저 후보를 찾고, 웹 검색은 그 근거(뉴스·공시)를 확인하는 데 쓰세요.")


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


def _norm(n: str) -> str:
    return re.sub(r"[\s()㈜·.,]|주식회사|우$", "", n or "").lower()


def verify_names(rows: list[dict], name_fn) -> list[dict]:
    """AI 가 적은 종목코드가 그 회사가 맞는지 증권사 종목명으로 확인 (코드를 잘못 알면 엉뚱한 종목을 사게 됨).
    이름이 서로 안 겹치면 hard='name' 으로 빼고, 확인을 못 하면(조회 실패) 안전하게 뺀다."""
    out = []
    for r in rows:
        want = _norm(r.get("name", ""))
        try:
            got = _norm(name_fn(r["symbol"]))
        except Exception:
            got = ""
        if not got or not want or not (want in got or got in want or want[:3] == got[:3]):
            r = {**r, "hard": "name", "why": f"종목코드·이름 불일치 ({r.get('name', '')} ↔ {got or '없음'})"}
        out.append(r)
    return out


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
                key = due(now, us.run_left(book.dir, book.s.get("last_run", ""), now, KST)) if api else ""
                if us.claim_run(book.s, key):
                    book.save()
                else:
                    key = ""
                ctx = context(book) + ("\n\n" + adapt.brief("kr") if adapt.brief("kr") else "")    # 12/24: 지난 실계좌 성적을 보고 고르게
            if key:
                folder = book.dir
                note_ = ""
                try:
                    picks, usage = us.ask_claude(cfg.model, ctx, system=SYSTEM, fmt=KRPicks, max_uses=12)
                    if not picks.picks:                       # 후보 0개면 한 번 더 (검색 적게)
                        picks, u2 = us.ask_claude(cfg.model, ctx + "\n\n(지난번 답이 후보 0개였습니다. 근거가 약해도 확신도를 낮게 "
                                                  "적어 반드시 5개를 주세요.)", system=SYSTEM, fmt=KRPicks, max_uses=6)
                        usage = {k: (usage.get(k, 0) + u2.get(k, 0)) if isinstance(u2.get(k), (int, float)) else u2.get(k)
                                 for k in set(usage) | set(u2)}
                    picks = normalize(picks)
                    note_ = picks.market_note
                    with us.LOCK:
                        rows = paper_book(cfg).add_picks(picks, usage, now, chart)
                        live = live_book(live_cfg_fn) if live_cfg_fn else None
                        if live:
                            rows = verify_names(rows, _live["broker"].name)
                            rows = no_contract(rows)
                            got = us.buy_now(us.spike_guard(rows, chart), live, now)
                            log.info("국내 AI 실매수 대기 등록: %s", ", ".join(got) or "없음")
                    log.info("국내 AI 발굴 %s: 후보 %d개, 통과 %d개, 비용 약 $%.3f", key, len(rows), sum(r["ok"] for r in rows),
                             usage.get("usd", 0))
                except Exception as e:
                    log.warning("국내 AI 발굴 실패: %s", e)
                    us._log(folder, "picks.jsonl", {"ts": now.isoformat(), "error": f"{type(e).__name__}: {e}"[:200], "picks": []})
                try:                                          # 보유 종목 장전 점검 (팔지 말지) — AI 호출은 잠금 밖에서
                    with us.LOCK:
                        live = live_book(live_cfg_fn) if live_cfg_fn else None
                    if live:
                        calls = us.preopen_calls(live, cfg.model, now, quote_fn=chart, money=money, tz=KST, macro=note_)
                        if calls:
                            with us.LOCK:
                                lv2 = live_book(live_cfg_fn)
                                if lv2:
                                    us.apply_preopen(lv2, calls, now, tz=KST)
                except Exception as e:
                    log.warning("국내 장전 점검 실패: %s", e)
                with us.LOCK:                                 # 끝까지 돌았을 때만 '이 회차 끝'
                    b_ = paper_book(cfg)
                    b_.s["last_run"] = key; b_.save()
            sess = session(now)
            opened = sess == "regular" and market_open_today(now)
            if opened:
                with us.LOCK:
                    paper_book(cfg).step(now, chart)
                    live = live_book(live_cfg_fn) if live_cfg_fn else None
                    if live:
                        live.step(now, chart)
            elif sess in ("pre", "post") and live_cfg_fn:     # 넥스트레이드 시간외: 바로 사기·속보 매도 (중복 매수 방지 장치는 그대로)
                with us.LOCK:
                    live = live_book(live_cfg_fn)
                    if live:
                        step_now(live, now)
            lv = live_book(live_cfg_fn) if live_cfg_fn else None
            nxt = next_run(now)
            where = ("장중 · 1분마다 사고팔기 점검" if opened else
                     "넥스트레이드 시간외 · 바로 사고팔기 (손절은 정규장 가격으로)" if sess in ("pre", "post") else
                     "장중인데 오늘 코스피 시세가 아직 없음 (휴장?)" if sess else "장 쉬는 시간")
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


# ── 국내 속보 감시: 07:30~15:20 (장 전 뉴스도 봄, 매수는 09:00 부터) 20초마다 ──
KR_WORDS = re.compile(r"수주|공급계약|단일판매|계약 체결|체결|무상증자|자사주|자기주식|소각|합병|인수|M&A|임상|품목허가|허가|승인|"
                      r"FDA|특허|최대|흑자|어닝|실적|상한가|급등|특징주|정부|정책|예산|규제|국책|방산|원전|반도체|AI|로봇|이차전지|"
                      r"수출|협약|MOU|선정|낙찰|공개매수|최대주주|"
                      r"유상증자|전환사채|CB|감자|횡령|배임|거래정지|상장폐지|불성실|소송|해지|취소|적자|쇼크|급락|하한가|관세|제재|수출통제|"
                      r"폭락|리콜|압수수색|과징금")
FEEDS = (
    ("DART 공시", "https://dart.fss.or.kr/api/todayRSS.xml", KR_WORDS),
    ("연합뉴스 경제", "https://www.yna.co.kr/rss/economy.xml", KR_WORDS),
    ("연합뉴스 마켓", "https://www.yna.co.kr/rss/market.xml", KR_WORDS),
    ("한국경제 증권", "https://www.hankyung.com/feed/finance", KR_WORDS),
    ("매일경제 증권", "https://www.mk.co.kr/rss/50200011/", KR_WORDS),
    ("이데일리 증권", "https://www.edaily.co.kr/rss/stock.xml", KR_WORDS),
)
NEWS_FROM = (7, 30)

ALERT_SYSTEM = """\
당신은 한국 주식(코스피·코스닥) 속보 담당 단타 트레이더입니다. 방금 나온 뉴스·공시 제목(DART 공시·경제 뉴스) 목록을 보고,
국내 상장 종목을 몇 시간~며칠 동안 크게 움직일 '새로운' 사건(자기주식 취득, 인수합병, 임상 결과·품목허가,
정부 정책·예산의 직접 수혜 등)이 있는지 판단하고, 있으면 지금 바로 살 종목을 0~3개 고르세요.
빨리 사는 게 중요하므로 웹 검색 없이 제목과 알고 있는 지식으로 판단합니다.
- 공급계약·수주, 주식 소각, 무상증자 공시와 그 기사는 사건이 아닙니다 (is_event=false): 12/23 백테스트(2016~2026 약 1만 건,
  최근 60거래일은 공시 시각 기준)에서 공시 뜨고 1분 뒤에 사도 이미 반영된 뒤였고 그 뒤 평균 하락. 서버도 이런 매수는 막습니다.
- 이미 며칠 된 이야기, 시황 요약, 의견 기사, 의미 없는 MOU·수상 소식은 사건이 아닙니다. 계약 금액이 매출 대비 작으면 사건이 아닙니다.
- '[회사명 123456 오늘 +12%]' 처럼 시작하는 제목은 오늘 실제로 크게 움직이는 종목의 기사입니다 (몇 시간 전 기사일 수 있음).
  그 움직임의 원인이 며칠 더 이어질 재료면 사건으로 보세요 (전일보다 이미 10% 넘게 오른 종목은 서버가 알아서 안 삼).
- 고를 종목: 공시한 회사나 직접 수혜 기업만. 상한가 근처까지 이미 오른 종목, 시가총액 상위 10위 초대형주, ETF·스팩 제외.
- 인버스·레버리지 ETF 는 고르지 마세요 (시장 전체 하락 판단은 장전 판단에서만 함). 시장 악재는 is_event=false.
- symbol 은 6자리 종목코드 (정확해야 함, 모르면 고르지 말 것).
- confidence: '몇 시간~며칠 안에 오른다'는 확신 0~1. 애매하면 0.6 미만. 사건이 아니면 is_event=false, picks 는 빈 목록.
- sells: 메시지 끝의 '지금 보유 중' 종목에 '그 회사 자체'의 분명하고 큰 악재가 '새로' 나왔을 때만 그 코드:
  유상증자·CB/BW 대량 발행, 횡령·배임·회계 부정, 대형 실적 쇼크(잠정실적 적자·영업이익 급감 포함), 대형 소송·제재,
  핵심 계약 해지, 상장폐지·거래정지 사유. (12/23 백테스트: 유상증자·CB·적자 실적 뒤 60거래일 동안 지수보다 3~8% 약함)
  주가 하락 기사, 증권사 의견, 시장·업종 전체 약세, 루머, 며칠 된 이야기는 악재가 아닙니다 → 빈 목록.
- sell_confidence: 그 악재로 며칠 더 크게 떨어진다는 확신 0~1 (0.8 미만이면 서버가 안 팖, 애매하면 낮게).
- 모든 설명은 한국어."""


class KRFastPick(BaseModel):
    symbol: str = Field(description="6자리 종목코드")
    name: str = Field(description="회사 이름")
    reason: str = Field(description="이 사건으로 왜 오르는지 한 문장 (한국어)")
    confidence: float = Field(description="확신도 0~1")


class KRAlert(BaseModel):
    is_event: bool = Field(description="새롭고 주가를 크게 움직일 사건이면 true")
    headline: str = Field(description="가장 중요한 제목 (없으면 빈 문자열)")
    why: str = Field(description="왜 중요한지 한 문장 (한국어)")
    confidence: float = Field(description="사건이라는 확신도 0~1")
    picks: list[KRFastPick] = Field(default_factory=list, description="지금 바로 살 종목 0~3개")
    sells: list[str] = Field(default_factory=list, description="'지금 보유 중' 종목 가운데 이 뉴스(악재) 때문에 지금 팔아야 할 6자리 코드 (없으면 빈 목록)")
    sell_confidence: float = Field(default=0.0, description="sells 악재로 며칠 더 크게 떨어진다는 확신 0~1")


def kr_movers(broker) -> list[dict]:
    """12/9 사용자: 국장도 급등주 뉴스 → 증권사 순위 API(상승·하락·거래량 상위)에서 ±5% 넘게 움직인 1,000원 이상 종목."""
    out = {}
    for kind in ("up", "down", "volume"):
        for m in broker.movers(kind)[:30]:
            if m["price"] >= 1000 and abs(m["pct"]) >= us.MOVER_MIN_PCT:
                out[m["symbol"]] = {**m, "pct": round(m["pct"], 1)}
    return list(out.values())


def name_news(name_of: dict):
    """종목 이름으로 구글 뉴스 검색 (최근 18시간). 국내 종목은 야후 뉴스가 거의 없어서."""
    import urllib.parse

    def f(q):
        code = q[0]
        nm = name_of.get(code) or code
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": nm, "hl": "ko", "gl": "KR", "ceid": "KR:ko"})
        items = us.parse_feed(us._get(url, 8), "구글 뉴스", time.time(), max_age_min=18 * 60)
        return [{**h, "tickers": [code]} for h in sorted(items, key=lambda h: -h["ts"])]
    return f


CONTRACT_RE = re.compile(r"공급계약|공급 계약|단일판매")


def no_contract(rows: list[dict]) -> list[dict]:
    """12/24 사용자 승인: 아침 8시 추천도 공급계약 공시를 근거로 산 종목은 안 삼 (근거 글에 공급계약·단일판매가 있으면).
    '수주'는 조선·방산의 수주잔고처럼 긴 이야기에도 쓰여서 여기서는 안 막음 (속보 매수에서는 막음)."""
    return [{**r, "hard": "filing_chase", "why": "공급계약 공시 근거는 안 삼"}
            if not r.get("hard") and CONTRACT_RE.search(r.get("thesis") or "") else r for r in rows]


def no_chase(rows: list[dict], headline: str) -> list[dict]:
    """12/24 사용자 승인: 공급계약·수주·소각·무상증자 공시(와 그 기사)를 보고 사는 속보 매수는 막음 (filings.CHASE_RE).
    제목이나 그 종목을 고른 이유에 그 말이 있으면 hard='filing_chase'."""
    out = []
    for r in rows:
        if not r.get("hard") and filings.chase_hit(f"{headline} {r.get('thesis') or r.get('reason') or ''}"):
            r = {**r, "hard": "filing_chase", "why": filings.CHASE_WHY[:40]}
        out.append(r)
    return out


def news_watch_on(now: datetime) -> bool:
    now = now.astimezone(KST)
    return trading_day(now.date()) and NEWS_FROM <= (now.hour, now.minute) < NXT_POST[1]   # 넥스트레이드 애프터마켓 끝(20:00)까지


def news_step(cfg, folder: str, live_fn, now: datetime, fetch=None, screen=None, quote_fn=chart, atr_fn=None,
              name_fn=None) -> dict | None:
    """국내 속보 한 번: 새 제목 → 사건·종목 판단(웹 검색 없이) → 시세 확인 → 실계좌 매수 대기 (장중이면 바로 체결 시도)."""
    st = us.news_state(folder)
    srcs = st.setdefault("sources", {})
    heads = (fetch or (lambda: us.gather_news([], srcs, FEEDS, yahoo=False)))()
    br = _live.get("broker")
    if not fetch and br is not None and session(now) == "regular":   # 순위 API 는 장중에만 의미 있음
        try:
            def fm():
                try:
                    m = kr_movers(br)
                    st["movers_err"] = ""
                    return m
                except Exception as e:
                    st["movers_err"] = type(e).__name__
                    return st.get("movers") or []
            day0 = now.astimezone(KST).strftime("%Y-%m-%d")
            heads = heads + us.mover_heads(st, day0, fm, lambda q: name_news({m["symbol"]: m["name"] for m in st.get("movers") or []})(q),
                                           src="증권사 급등락주")
        except Exception as e:
            log.info("국내 급등락주 뉴스 실패: %s", e)
    seen = set(st.get("seen", []))
    new = list({h["title"]: h for h in heads if h["title"] not in seen}.values())
    st["seen"] = (st.get("seen", []) + [h["title"] for h in new])[-3000:]
    st["recent"] = (st.get("recent", []) + [{"ts": h["ts"], "p": h.get("publisher", ""), "t": h["title"][:140]} for h in new])[-150:]
    st["polled"] = time.time()
    day = now.astimezone(KST).strftime("%Y-%m-%d")
    ds = st.get("today") or {}
    if ds.get("day") != day:
        ds = {"day": day, "heads": 0, "judged": 0, "fail": 0}
        st["event_day"], st["event_n"] = day, 0
    ds["heads"] += len(new)
    st["today"] = ds
    us._save_news_state(folder, st)
    if not new:
        return None
    t0 = time.time()
    try:
        with us.LOCK:
            lv0 = live_fn()
        held = [f"{s_} {p_.get('name', '')}".strip() for s_, p_ in lv0.s["positions"].items()] if lv0 else []
    except Exception:
        held = []
    try:
        alert, u1 = (screen or (lambda h: us.screen_news(cfg.model, h, system=ALERT_SYSTEM, fmt=KRAlert, tz=KST, tzname="KST",
                                                         held=held)))(new)
        ds["judged"] += 1
        ds.pop("err", None)
    except Exception as ex:
        ds["fail"] += 1
        ds["err"] = str(ex)[:120]
        us._save_news_state(folder, st)
        raise
    us._save_news_state(folder, st)
    for p in alert.picks:
        p.symbol = code(p.symbol)
    us._log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "alert", "n_heads": len(new), "usage": u1, "is_event": alert.is_event,
                                   "headline": alert.headline, "confidence": alert.confidence, "sec": round(time.time() - t0, 1)})
    sold = []
    if getattr(alert, "sells", None) and getattr(alert, "sell_confidence", 0) >= us.NEWS_SELL_CONF:
        with us.LOCK:
            live = live_fn()
            if live:
                sold = us.mark_news_sells(live, [code(x) for x in alert.sells], f"{alert.headline[:80]} · {alert.why}"[:160], now, tz=KST)
                if sold:
                    step_now(live, now, quote_fn)            # 12/9: 시간외(넥스트레이드)에도 바로 팖
        if sold:
            us._log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "sell_event", "headline": alert.headline, "sold": sold})
    if not alert.is_event or alert.confidence < 0.55 or not alert.picks or st.get("event_n", 0) >= us.EVENT_MAX_PER_DAY:
        return {"alert": alert.model_dump(), "bought": [], "sold": sold}
    st["event_n"] = st.get("event_n", 0) + 1
    us._save_news_state(folder, st)
    if session(now) in ("pre", "post") and quote_fn is chart and _live.get("broker"):
        quote_fn = nxt_chart(_live["broker"])                 # 시간외 속보: 넥스트레이드 지금가로 매수가·뒤쫓기 판단
    picks = us.event_picks(alert, quote_fn, atr_fn or atr_pct)
    first = min((h["ts"] for h in new if h["title"] == alert.headline), default=None)
    with us.LOCK:
        live = live_fn()
        rows = [{**p.model_dump(), "last": p.buy_below, "hard": "", "ok": True} for p in picks.picks]
        bought, guarded = [], rows
        if live:
            rows = verify_names(rows, (name_fn or _live["broker"].name))
            rows = no_chase(rows, alert.headline)
            guarded = us.chase_guard(rows, quote_fn, limit=us.CHASE_MAX_KR)
            bought = us.buy_now(guarded, live, now, n=3, min_conf=us.FAST_MIN_CONF)
            if bought:                                    # 12/9 사용자: 시간외도 바로 사 → 넥스트레이드 지정가로
                step_now(live, now, quote_fn)
    us._log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "event", "headline": alert.headline, "picks": [r["symbol"] for r in rows],
                                   "bought": bought, "news_ts": first, "sec": round(time.time() - t0, 1),
                                   "reasons": {p.symbol: p.thesis for p in picks.picks},
                                   "conf": {r["symbol"]: r.get("confidence") for r in rows},
                                   "skip": us.skip_reasons(rows, guarded, live, bought, us.FAST_MIN_CONF)})
    return {"alert": alert.model_dump(), "bought": bought}


def news_loop(cfg_fn, stop: threading.Event, live_cfg_fn=None, every: float = us.NEWS_EVERY) -> None:
    while not stop.is_set():
        t0 = time.time()
        try:
            cfg = cfg_fn()
            now = datetime.now(KST)
            folder = os.path.join(cfg.data_dir, "discover_kr")
            if os.environ.get("ANTHROPIC_API_KEY") and news_watch_on(now):
                r = news_step(cfg, folder, lambda: live_book(live_cfg_fn) if live_cfg_fn else None, now)
                if r and r["alert"]["is_event"]:
                    log.info("국내 속보: %s → 매수 %s", r["alert"]["headline"], ", ".join(r["bought"]) or "없음")
                ds = us.news_state(folder).get("today") or {}
                us.beat(cfg.data_dir, "kr_news", f"{us.NEWS_EVERY}초마다 확인 중 · 오늘 새 제목 {ds.get('heads', 0)}개 · AI 판단 {ds.get('judged', 0)}번"
                        + (f" · 방금: {'사건! ' + r['alert']['headline'][:60] if r['alert']['is_event'] else '사건 아님'}" if r else " · 방금: 새 제목 없음"))
            else:
                us.beat(cfg.data_dir, "kr_news", "장 시간 아님 · 대기 (평일 07:30 ~ 20:00 감시)")
        except Exception as e:
            log.info("국내 속보 감시 실패: %s", e)
            try:
                us.beat(cfg_fn().data_dir, "kr_news", f"실패: {e}"[:150])
            except Exception:
                pass
        stop.wait(max(1.0, every - (time.time() - t0)))

