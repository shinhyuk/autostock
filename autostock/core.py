"""핵심 ETF 전략 (12/12 사용자: '최대 수익이 나도록 알고리즘·종목 전체 개선').

규칙 (12/24 부터 — 사용자 "최고의 전략으로 반영해"):
  - 추세: QQQ 50일선이 200일선 위(골든크로스)면 상승, 아래(데드크로스)면 하락.
      12/23 까지는 'QQQ 가격 > 200일선' 이었음. 세계 전략 40여 개 비교(research/world_bt.py, world_core.py, 1994~2026)에서
      추세 판단만 골든크로스로 바꾼 것이 1등: 실제 수수료 0.25% 로 연 +16.8% → +21.5%, 최대 낙폭 -57% → -50%,
      매매 횟수 절반 (가격이 200일선 근처에서 들락날락하는 헛신호가 적음). 60개 자산 중 47개에서도 같은 방향.
      대가: 급락 뒤 빨리 반등하는 해에는 늦게 들어감 (2025 -16%p).
  - 하락 추세면 이 전략은 주식 0%.
  - 상승 추세면 '노출 배수' e = 목표 변동성 35% ÷ QQQ 최근 20일 변동성 (최대 3배).
      e ≤ 1: QQQ e  /  e > 1: QQQ 와 TQQQ(3배) 를 섞어 e 배 (TQQQ 비중 = (e-1)/2).
  - 매매 횟수를 줄이려고 e 가 지금보다 0.3 넘게 바뀌거나 추세가 바뀔 때만 다시 맞춘다.
  변동성이 낮은 상승장에서 비중을 키우고, 출렁이거나 하락 추세면 줄이는 규칙 (변동성 관리: Moreira & Muir 2017).
  이전 비교: 12/12 maxret(2001~2026) 1등, 12/22 GitHub AI 트레이딩 에이전트 12개(2011~2026) 1등.

12/22 바꿈 (12/17 사용자 '안전금액 하지 마라, 다 AI 가 써'): SGOV 는 안 산다. 하락 추세(e=0)면 이 전략 몫 전부,
  e<1 이면 남는 몫을 AI 종목 매매가 쓴다 (ai_room). 상승 추세로 돌아서면 AI 종목이 팔리는 대로 돈이 이쪽으로 옮겨 온다.

실계좌: 정규장 마감 10분 전(15:50 ET)에 하루 한 번 판단하고 그때 가격으로 주문한다.
이 전략이 산 수량만 기록해 그만큼만 판다 (사용자가 직접 산 QQQ 등은 건드리지 않음).
돈 나누기: 봇이 쓰는 돈(이 전략 보유 + AI 보유 + 주문 가능 현금)의 CORE_FRAC 를 이 전략에, 나머지를 AI 종목 매매에.
기록: data/core/state.json (전략 보유 수량·마지막 판단), data/core/trades.jsonl.
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from datetime import datetime

from . import market_hours

log = logging.getLogger("core")
TARGET_VOL, VOL_WIN, SMA_N, CAP, STEP = 0.35, 20, 200, 3.0, 0.3
FAST_N = 50                                    # 12/24: 추세 = 50일선 > 200일선 (골든크로스)
BASE, LEV, SAFE = "QQQ", "TQQQ", "SGOV"
RUN_FROM, RUN_TO = (15, 50), (15, 58)          # ET, 정규장 마감 직전
CASH_USE = 0.98
IDLE_TO_AI = True                              # 12/22: SGOV 대신 남는 몫은 AI 가 씀 (False 면 예전처럼 SGOV)
MIN_TRADE_USD = 50                             # 이보다 작은 차이는 안 맞춤


def folder(data_dir: str) -> str:
    return os.path.join(data_dir, "core")


def load_state(data_dir: str) -> dict:
    try:
        with open(os.path.join(folder(data_dir), "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def save_state(data_dir: str, st: dict) -> None:
    os.makedirs(folder(data_dir), exist_ok=True)
    tmp = os.path.join(folder(data_dir), "state.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(folder(data_dir), "state.json"))


def _log(data_dir: str, row: dict) -> None:
    os.makedirs(folder(data_dir), exist_ok=True)
    with open(os.path.join(folder(data_dir), "trades.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def signal(closes: list[float], prev_e: float = 0.0) -> dict:
    """일봉 종가(마지막 = 오늘 지금가) → {e, raw, sma, fast, vol, above}. above = 상승 추세(골든크로스). 자료가 모자라면 e=0."""
    if len(closes) < SMA_N + 1:
        return {"e": 0.0, "raw": 0.0, "sma": None, "fast": None, "vol": None, "above": False, "why": "자료 부족"}
    sma = sum(closes[-SMA_N:]) / SMA_N
    fast = sum(closes[-FAST_N:]) / FAST_N
    r = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - VOL_WIN, len(closes))]
    m = sum(r) / len(r)
    vol = math.sqrt(sum((x - m) ** 2 for x in r) / len(r)) * math.sqrt(252)
    above = fast > sma
    raw = min(CAP, TARGET_VOL / max(vol, 1e-3)) if above else 0.0
    e = raw
    if above and prev_e > 0 and abs(raw - prev_e) <= STEP:
        e = prev_e                                     # 작은 변화는 무시 (매매 비용)
    return {"e": round(e, 3), "raw": round(raw, 3), "sma": round(sma, 2), "fast": round(fast, 2), "vol": round(vol, 4), "above": above,
            "why": (f"QQQ 50일선 {fast:.2f} > 200일선 {sma:.2f} (상승 추세) · 20일 변동성 {vol * 100:.0f}% → {e:.2f}배"
                    if above else f"QQQ 50일선 {fast:.2f} < 200일선 {sma:.2f} (하락 추세) → 이 전략은 주식 0%")}


def weights(e: float) -> dict:
    """노출 배수 → 이 전략 몫 안에서 종목별 비중. 합이 1 보다 작으면 나머지는 AI 몫 (IDLE_TO_AI)."""
    if e <= 0:
        return {} if IDLE_TO_AI else {SAFE: 1.0}
    if e <= 1:
        return {BASE: round(e, 4)} if IDLE_TO_AI else {BASE: round(e, 4), SAFE: round(1 - e, 4)}
    t = (e - 1) / 2
    return {LEV: round(t, 4), BASE: round(1 - t, 4)}


def daily_closes(quote_fn, sym: str = BASE) -> list[float]:
    """최근 2년 일봉 종가 + 오늘 지금가 (장중이면 마지막 봉이 오늘)."""
    d = quote_fn(sym, "2y", "1d")
    if not d or not d["bars"]:
        return []
    closes = [b[4] for b in d["bars"]]
    live = quote_fn(sym, "1d", "5m")
    if live and live["bars"]:
        today = datetime.fromtimestamp(live["bars"][-1][0], market_hours.ET).date()
        last_day = datetime.fromtimestamp(d["bars"][-1][0], market_hours.ET).date()
        if last_day == today:
            closes[-1] = live["bars"][-1][4]
        else:
            closes.append(live["bars"][-1][4])
    return closes


def plan(core_usd: float, w: dict, own: dict, px: dict, power: float) -> list[tuple[str, str, int]]:
    """목표 금액 → 주문 [(side, sym, qty)]. 파는 것 먼저(이 전략이 산 수량까지만), 사는 건 판 돈 + 주문 가능 현금 안에서."""
    sells, buys = [], []
    cash = power
    for sym in sorted(set(w) | set(own)):
        p = px.get(sym)
        if not p:
            continue
        want = int(core_usd * w.get(sym, 0) / p)
        have = int(own.get(sym, 0))
        if have > want and (have - want) * p >= MIN_TRADE_USD:
            sells.append(("sell", sym, have - want))
            cash += (have - want) * p
        elif want > have and (want - have) * p >= MIN_TRADE_USD:
            buys.append([sym, want - have])
    out = list(sells)
    need = sum(q * px[s] for s, q in buys)
    f = min(1.0, cash * CASH_USE / need) if need > 0 else 0.0   # 돈이 모자라면 같은 비율로 줄여 비중을 지킴
    for sym, q in buys:
        q = int(q * f)
        if q >= 1:
            out.append(("buy", sym, q))
    return out


def core_value(st: dict, px: dict) -> float:
    return sum(q * px.get(s, (st.get("px") or {}).get(s, 0)) for s, q in (st.get("own") or {}).items())


def stock_share(st: dict, frac: float) -> float:
    """봇 돈 중 이 전략이 지금 주식(QQQ·TQQQ)에 쓰는 비율 = frac × 마지막 판단의 비중 합. 하락 추세면 0."""
    w = st.get("w") or {}
    if not IDLE_TO_AI:
        return frac if w else 0.0
    return frac * sum(v for k, v in w.items() if k in (BASE, LEV))


def ai_room(data_dir: str, frac: float, ai_value: float, power: float) -> float:
    """AI 매매가 지금 쓸 수 있는 돈: (봇 전체 돈 × (1 − 이 전략이 주식에 쓰는 비율)) − AI 보유.
    하락 추세(마지막 판단 e=0)거나 아직 한 번도 판단 안 했으면 주문 가능한 돈 전부."""
    if frac <= 0:
        return power
    st = load_state(data_dir)
    use = stock_share(st, frac)
    if use <= 0:
        return power
    total = core_value(st, st.get("px") or {}) + ai_value + power
    return max(0.0, min(power, total * (1 - use) - ai_value))


def due(now_et: datetime, st: dict) -> bool:
    t = (now_et.hour, now_et.minute)
    return (market_hours.trading_day(now_et.date()) and RUN_FROM <= t <= RUN_TO
            and st.get("day") != now_et.date().isoformat())


def core_step(data_dir: str, frac: float, now_et: datetime, broker, trader, ai_value: float, quote_fn) -> dict | None:
    """하루 한 번(15:50~15:58 ET): 신호 → 목표 비중 → 이 전략 몫 금액 → 주문. trader(side, sym, qty, ref) → (수량, 가격) 또는 None."""
    st = load_state(data_dir)
    if frac <= 0:                                      # 12/17 사용자: 핵심 0% → 이 전략이 산 것(SGOV 등)은 정규장에 바로 다 팔아 AI 에 돌려줌
        return _unwind(data_dir, st, now_et, trader, quote_fn)
    if not due(now_et, st):
        return None
    closes = daily_closes(quote_fn)
    if not closes:
        return {"err": "QQQ 시세 없음"}
    sig = signal(closes, st.get("e", 0.0))
    w = weights(sig["e"])
    px = {}
    for s in {BASE, LEV, SAFE} | set(st.get("own") or {}):
        d = quote_fn(s, "1d", "5m")
        if d and d["bars"]:
            px[s] = d["bars"][-1][4]
    power = broker.buying_power(BASE, px.get(BASE) or closes[-1]) or 0.0
    own = {k: v for k, v in (st.get("own") or {}).items() if v > 0}
    total = core_value(st, px) + ai_value + power
    core_usd = total * frac
    changed = abs(sig["e"] - st.get("e", -1)) > 1e-9 or not own or bool(IDLE_TO_AI and own.get(SAFE))   # 예전에 산 SGOV 는 정리
    orders = plan(core_usd, w, own, px, power) if changed or _drift(own, px, w, core_usd) else []
    done, err = [], ""
    for side, sym, q in orders:
        try:
            got = trader(side, sym, q, px[sym])
        except Exception as e:
            got, err = None, f"{sym}: {type(e).__name__}: {e}"[:160]
        if got:
            fq, fp = got
            own[sym] = own.get(sym, 0) + (fq if side == "buy" else -fq)
            done.append({"side": side, "symbol": sym, "qty": fq, "price": fp})
        elif not err:
            err = f"{sym} {side} 실패: {getattr(trader, 'last_error', '')}"[:160]
    st.update(day=now_et.date().isoformat(), e=sig["e"], sig=sig, w=w, own={k: v for k, v in own.items() if v > 0},
              px=px, core_usd=round(core_usd, 2), at=time.time(), err=err)
    save_state(data_dir, st)
    row = {"ts": now_et.isoformat(), "sig": sig, "w": w, "core_usd": round(core_usd, 2), "orders": done, "err": err}
    _log(data_dir, row)
    return row


def _unwind(data_dir: str, st: dict, now_et: datetime, trader, quote_fn) -> dict | None:
    own = {k: v for k, v in (st.get("own") or {}).items() if v > 0}
    t = (now_et.hour, now_et.minute)
    if not own or not market_hours.trading_day(now_et.date()) or not ((9, 35) <= t <= RUN_TO):
        return None
    if time.time() - st.get("unwind_try", 0) < 300:
        return None
    done, err = [], ""
    for sym, q in sorted(own.items()):
        d = quote_fn(sym, "1d", "5m")
        ref = d["bars"][-1][4] if d and d["bars"] else None
        if not ref:
            continue
        try:
            got = trader("sell", sym, int(q), ref)
        except Exception as e:
            got, err = None, f"{sym}: {type(e).__name__}: {e}"[:160]
        if got:
            own[sym] = own.get(sym, 0) - got[0]
            done.append({"side": "sell", "symbol": sym, "qty": got[0], "price": got[1]})
    st.update(own={k: v for k, v in own.items() if v > 0}, unwind_try=time.time(), err=err, at=time.time())
    save_state(data_dir, st)
    row = {"ts": now_et.isoformat(), "unwind": True, "orders": done, "err": err}
    _log(data_dir, row)
    return row


def _drift(own: dict, px: dict, w: dict, core_usd: float) -> bool:
    """비중이 목표에서 10%p 넘게 벌어졌으면 (돈이 새로 들어왔거나 많이 움직임) 다시 맞춤."""
    if core_usd <= 0:
        return False
    return any(abs(own.get(s, 0) * px.get(s, 0) / core_usd - w.get(s, 0)) > 0.10 for s in set(w) | set(own))


_PREVIEW: dict = {}


def preview(quote_fn, ttl: float = 600) -> dict | None:
    """화면용: 지금 가격으로 본 신호 (10분 캐시). 실제 주문은 마감 10분 전 판단으로만."""
    if _PREVIEW.get("at", 0) > time.time() - ttl:
        return _PREVIEW.get("sig")
    try:
        closes = daily_closes(quote_fn)
        sig = signal(closes) if closes else None
    except Exception:
        sig = None
    _PREVIEW.update(at=time.time(), sig=sig)
    return sig


def card_html(data_dir: str, frac: float, quote_fn, e=None) -> str:
    """'핵심 ETF 전략' 카드."""
    import html
    e = e or html.escape
    st = load_state(data_dir)
    sig = preview(quote_fn) or st.get("sig")
    name = {BASE: "QQQ 나스닥100", LEV: "TQQQ 나스닥100 3배", SAFE: "SGOV 초단기 국채(현금)"}
    w = weights((sig or {}).get("e", 0.0)) if sig else {}
    rows = "".join(f"<div class=it><div class=l><b>{name.get(k, k)}</b></div><div class=r>{v * 100:.0f}%</div></div>"
                   for k, v in sorted(w.items(), key=lambda x: -x[1]))
    own = st.get("own") or {}
    held = " · ".join(f"{k} {q}주" for k, q in own.items()) or "아직 없음"
    status = (f"<span class='bd win'>켜짐 · 봇 돈의 {frac * 100:.0f}%</span>" if frac > 0 else "<span class=bd>꺼짐</span>")
    if sig and not w and IDLE_TO_AI:
        rows = "<div class=s>하락 추세 → 이 전략 몫도 지금은 AI 종목 매매가 씀 (SGOV 안 삼)</div>"
    last = (f"<div class=s>마지막 판단 {st['day']} · 전략 몫 ${st.get('core_usd', 0):,.0f}"
            + (f" · <span class=dn>{e(st['err'])}</span>" if st.get("err") else "") + "</div>") if st.get("day") else ""
    return ("<section class=card><div class=cap>핵심 ETF 전략 " + status + "</div>"
            f"<div class=s style='margin:6px 0'>{e((sig or {}).get('why', '시세 확인 중'))}</div>"
            + (f"<div class=s>지금 신호라면 이렇게 나눔 (매일 한국 05:50 · 여름 04:50 에 판단해 그때만 주문):</div>{rows}" if rows else "")
            + f"<div class=s>전략이 가진 것: {e(held)}</div>{last}"
            "<div class=s style='opacity:.75'>규칙: QQQ 50일선이 200일선 아래(데드크로스)면 이 몫도 AI 가 씀. 위(골든크로스)면 "
            "목표 변동성 35% ÷ 최근 20일 변동성만큼 QQQ~TQQQ(최대 3배). "
            "세계 전략 40여 개 비교(1994~2026, 수수료 0.25%) 1등: 연 +21.5% · 최대 낙폭 -50% (QQQ 보유 +14.2% · -83%)</div></section>")


_SERIES: dict = {}


def series(quote_fn, ttl: float = 600, n: int = 260) -> dict | None:
    """화면 차트용: 최근 n 거래일 QQQ 종가, 200일선(s), 50일선(f) (10분 캐시)."""
    if _SERIES.get("at", 0) > time.time() - ttl:
        return _SERIES.get("v")
    v = None
    try:
        d = quote_fn(BASE, "2y", "1d")
        if d and d["bars"]:
            c = [b[4] for b in d["bars"]]
            live = quote_fn(BASE, "1d", "5m")
            if live and live["bars"] and datetime.fromtimestamp(live["bars"][-1][0], market_hours.ET).date() != \
                    datetime.fromtimestamp(d["bars"][-1][0], market_hours.ET).date():
                c.append(live["bars"][-1][4])
            elif live and live["bars"]:
                c[-1] = live["bars"][-1][4]
            ma = lambda k: [sum(c[i - k + 1:i + 1]) / k if i >= k - 1 else None for i in range(len(c))]   # noqa: E731
            v = {"c": c[-n:], "s": ma(SMA_N)[-n:], "f": ma(FAST_N)[-n:]}
    except Exception:
        v = None
    _SERIES.update(at=time.time(), v=v)
    return v


def next_run_kst(now_et: datetime) -> datetime | None:
    """다음 판단 시각 (한국 시간)."""
    from datetime import timedelta
    d = now_et.date()
    for k in range(10):
        day = d + timedelta(days=k)
        if not market_hours.trading_day(day):
            continue
        t = datetime(day.year, day.month, day.day, RUN_FROM[0], RUN_FROM[1], tzinfo=market_hours.ET)
        if t > now_et or (k == 0 and (now_et.hour, now_et.minute) <= RUN_TO):
            return t.astimezone(market_hours.KST)
    return None
