"""새 첫 화면 '홈' (12/12 사용자: 페이지 전면 교체).

한눈에: 총자산 → 지금 전략(공격/방어, QQQ·50/200일선 차트, 노출 배수, 비중) → 돈 배분(핵심 ETF · AI 종목 · 현금)
→ 보유 종목 → 최근 활동 → 봇 상태. 자세한 내용은 '보유' · 'AI' · '기록' 탭.
"""
from __future__ import annotations

import html
import json
import os
import time
from datetime import datetime

from . import core, market_hours

KST, ET = market_hours.KST, market_hours.ET
e = html.escape

HOME_CSS = """
:root{--bg:#f6f5f2;--card:#fff;--fg:#16181d;--mut:#6b7079;--line:#e9e6e0;--track:#efece6;--acc:#16181d;--up:#e5484d;--dn:#3e63dd;
--ok:#0f9f8f;--warn:#d98a00;--core:#0f9f8f;--ai:#8e4ec6;--cash:#b9b5ac;--kr:#e2873a;--r:18px}
@media(prefers-color-scheme:dark){:root{--bg:#0b0d10;--card:#14171c;--fg:#eef0f3;--mut:#8d95a3;--line:#232831;--track:#1c2027;--acc:#eef0f3;
--up:#ff6369;--dn:#7b9cff;--ok:#2dd4bf;--warn:#f5b042;--core:#2dd4bf;--ai:#b78cff;--cash:#5b6270;--kr:#f0a062}}
body{background:var(--bg);font-family:"Pretendard","Apple SD Gothic Neo",system-ui,-apple-system,"Malgun Gothic",sans-serif;letter-spacing:-.01em}
main{max-width:640px;padding:12px 16px 48px}
header.top{display:flex;justify-content:space-between;align-items:center;margin:6px 2px 14px}
header.top .brand{font-size:19px;font-weight:800;letter-spacing:-.03em}header.top .brand i{font-style:normal;color:var(--core)}
header.top .when{font-size:12.5px;color:var(--mut);font-variant-numeric:tabular-nums}
nav.tabs{display:flex;gap:2px;padding:4px;background:var(--track);border-radius:14px;margin:0 0 16px}
nav.tabs a{flex:1;text-align:center;padding:8px 2px;border-radius:11px;color:var(--mut);text-decoration:none;font-size:14px;font-weight:650;border:0;background:transparent}
nav.tabs a.on{background:var(--card);color:var(--fg);box-shadow:0 1px 3px rgba(0,0,0,.10)}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:18px;box-shadow:none}
.card+.card{margin-top:12px}
.lab{font-size:13px;color:var(--mut);font-weight:600;display:flex;justify-content:space-between;align-items:center;gap:8px}
.num{font-variant-numeric:tabular-nums}
.hero .tot{font-size:34px;font-weight:800;letter-spacing:-.035em;line-height:1.15;margin-top:4px}
.hero .chg{font-size:15px;font-weight:700;margin-top:2px}
.hero .chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:14px}
.hero .chips span{font-size:12.5px;padding:5px 10px;border-radius:999px;background:var(--track);color:var(--mut)}.hero .chips b{color:var(--fg);font-weight:700}
.up{color:var(--up)}.dn{color:var(--dn)}.mut{color:var(--mut)}
.mode{display:inline-flex;align-items:center;gap:6px;white-space:nowrap;flex:none;font-size:12.5px;font-weight:700;padding:4px 10px;border-radius:999px}
.mode::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.mode.atk{color:var(--core);background:color-mix(in srgb,var(--core) 13%,transparent)}
.mode.def{color:var(--warn);background:color-mix(in srgb,var(--warn) 14%,transparent)}
.mode.off{color:var(--mut);background:var(--track)}
.strat .head{font-size:22px;font-weight:800;letter-spacing:-.03em;margin:10px 0 2px}
.strat .why{font-size:13.5px;color:var(--mut)}
.spark{width:100%;height:auto;display:block;margin:14px 0 4px}
.spark .q{fill:none;stroke:var(--fg);stroke-width:1.8;stroke-linejoin:round}
.spark .s{fill:none;stroke:var(--mut);stroke-width:1.3;stroke-dasharray:4 4}
.spark .f{fill:none;stroke:var(--core);stroke-width:1.3;opacity:.8}
.spark .a{opacity:.13}
.spark text{font-size:10.5px;fill:var(--mut);font-family:inherit}
.leg{display:flex;gap:14px;font-size:12px;color:var(--mut);flex-wrap:wrap}.leg i{display:inline-block;width:14px;border-top:2px solid var(--fg);vertical-align:middle;margin-right:5px}
.leg i.d{border-top:2px dashed var(--mut)}.leg i.f{border-top:2px solid var(--core);opacity:.8}
.gauge{margin-top:16px}.gauge .tr{position:relative;height:10px;border-radius:999px;background:var(--track);overflow:hidden}
.gauge .fl{position:absolute;left:0;top:0;bottom:0;border-radius:999px;background:linear-gradient(90deg,var(--core),color-mix(in srgb,var(--core) 55%,var(--ai)))}
.gauge .tk{display:flex;justify-content:space-between;font-size:11.5px;color:var(--mut);margin-top:5px}
.stack{display:flex;height:12px;border-radius:999px;overflow:hidden;background:var(--track);margin-top:12px;gap:2px}
.stack i{display:block;height:100%}
.rows{margin-top:10px}.rows .r{display:flex;justify-content:space-between;align-items:center;padding:7px 0;font-size:14px;gap:10px}
.rows .r+.r{border-top:1px solid var(--line)}.rows .r .k{display:flex;align-items:center;gap:8px;min-width:0}
.rows .r .k i{width:9px;height:9px;border-radius:3px;flex:none}.rows .r .v{font-weight:700;white-space:nowrap}.rows .r .v small{color:var(--mut);font-weight:600;margin-left:6px}
.hk{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:14px}
.hk>div{background:var(--track);border-radius:12px;padding:9px 10px;min-width:0}
.hk .k{font-size:11.5px;color:var(--mut);white-space:nowrap;margin:0}.hk .v{font-size:16px;font-weight:750;margin:1px 0 0;line-height:1.3}
.hl{display:flex;align-items:center;gap:12px;padding:11px 0}.hl+.hl{border-top:1px solid var(--line)}
.hl .lg{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;font-size:10.5px;font-weight:800;color:#fff;flex:none;letter-spacing:-.02em}
.hl .nm{flex:1;min-width:0}.hl .nm b{font-size:15px}.hl .nm div{font-size:12.5px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hl .pv{text-align:right;white-space:nowrap}.hl .pv b{font-size:15px}.hl .pv div{font-size:12.5px}
.tag{font-size:10.5px;font-weight:700;padding:1px 6px;border-radius:6px;margin-left:6px;vertical-align:2px}
.tag.c{color:var(--core);background:color-mix(in srgb,var(--core) 13%,transparent)}.tag.a{color:var(--ai);background:color-mix(in srgb,var(--ai) 13%,transparent)}
.tag.m{color:var(--mut);background:var(--track)}
.feed .it{display:flex;gap:10px;padding:9px 0;font-size:13.5px}.feed .it+.it{border-top:1px solid var(--line)}
.feed .t{color:var(--mut);font-size:12px;width:76px;flex:none;padding-top:1px;white-space:nowrap}.feed .x{min-width:0;overflow-wrap:anywhere}.feed .x b{font-weight:700;margin-right:4px}
.feed .win b{color:var(--up)}.feed .loss b{color:var(--dn)}
.beats{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12.5px;color:var(--mut)}.beats span::before{content:"●";margin-right:5px;color:var(--ok)}
.beats span.bad::before{color:var(--up)}
.more{display:block;text-align:center;font-size:13px;color:var(--mut);text-decoration:none;margin-top:10px}
.pf .r .v{text-align:right}.pf .r .v small{display:block;margin:1px 0 0;font-size:11.5px}.pf .r .k{white-space:nowrap}
.why.sm{font-size:12.5px;line-height:1.55}
h2.sec{font-size:13px;color:var(--mut);font-weight:700;margin:22px 4px 8px}
"""

PALETTE = {"QQQ": "#0f9f8f", "TQQQ": "#0b7d71", "SGOV": "#9a968c"}


def _sym_color(s: str) -> str:
    if s in PALETTE:
        return PALETTE[s]
    h = sum(ord(c) * (i + 3) for i, c in enumerate(s)) % 360
    return f"hsl({h} 48% 46%)"


def spark(ser: dict | None, mode: str) -> str:
    """QQQ 1년 종가(실선), 200일선(점선), 50일선(가는 실선). 공격이면 초록, 방어면 주황으로 아래 면을 칠함."""
    if not ser or not ser.get("c"):
        return ""
    c, s, f = ser["c"], ser["s"], ser.get("f") or []
    vals = [x for x in c] + [x for x in s if x] + [x for x in f if x]
    lo, hi = min(vals), max(vals)
    W, H, P = 320, 120, 4
    sx = lambda i: P + i * (W - 2 * P) / max(1, len(c) - 1)            # noqa: E731
    sy = lambda v: P + (hi - v) * (H - 2 * P - 12) / max(hi - lo, 1e-9)  # noqa: E731
    q = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(c))
    sm = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(s) if v)
    fm = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(f) if v)
    col = "var(--core)" if mode == "atk" else "var(--warn)"
    area = f"{sx(0):.1f},{H - 12} " + q + f" {sx(len(c) - 1):.1f},{H - 12}"
    return (f"<svg class=spark viewBox='0 0 {W} {H}' role=img aria-label='QQQ 1년 가격, 50일선, 200일선'>"
            f"<polygon class=a fill='{col}' points='{area}'/><polyline class=s points='{sm}'/>"
            + (f"<polyline class=f points='{fm}'/>" if fm else "") + f"<polyline class=q points='{q}'/>"
            f"<circle cx='{sx(len(c) - 1):.1f}' cy='{sy(c[-1]):.1f}' r='3.5' fill='{col}'/>"
            f"<text x='{P}' y='{H - 1}'>1년 전</text><text x='{W - P}' y='{H - 1}' text-anchor=end>지금 {c[-1]:,.0f}</text></svg>")


def _hb(data_dir: str) -> dict:
    try:
        with open(os.path.join(data_dir, "discover", "heartbeat.json"), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _kr_ai_positions(data_dir: str) -> dict:
    try:
        with open(os.path.join(data_dir, "discover_kr_live", "state.json"), encoding="utf-8") as f:
            return json.load(f).get("positions") or {}
    except (FileNotFoundError, ValueError):
        return {}


def account_total(cache: dict, fx_default: float) -> dict:
    """총자산 하나로 통일 (홈 맨 위·돈 배분·성적이 모두 이 값). 12/12 사용자: '총자산 표기가 이상'.
    전에는 해외 잔고 API 의 총자산(국내 주식 빠짐)을 썼고, 칸마다 따로 계산해 합이 안 맞았다.
    1순위: 계좌 전체 자산(국내+해외+예수금, 증권사 앱의 총자산). 없으면 해외 총자산 + 국내 주식.
    현금 = 총자산 − 주식 (결제 전 금액이 이중으로 잡히지 않게 남는 값으로)."""
    summ = cache.get("summary") or {}
    fx = summ.get("usd_rate") or fx_default
    val = lambda h: h.get("value") or (h.get("last") or h.get("avg") or 0) * h["qty"]   # noqa: E731
    us = [h for h in cache.get("holdings") or [] if h.get("qty", 0) > 0]
    kr = [h for h in cache.get("kr_holdings") or [] if h.get("qty", 0) > 0]
    us_krw = sum(val(h) for h in us) * fx
    kr_krw = sum(val(h) for h in kr)
    pnl = sum(h.get("pnl") or 0 for h in us) * fx + sum(h.get("pnl") or 0 for h in kr)
    a = cache.get("assets") or {}
    whole = a.get("total") or a.get("net")
    if whole and whole >= (us_krw + kr_krw) * 0.97:
        total, src = whole, "계좌 전체"
    else:
        base = summ.get("total_krw") or (us_krw + (summ.get("cash_krw") or 0) + (summ.get("usd_cash") or 0) * fx)
        total, src = (base + kr_krw if base else None), "해외 + 국내 주식"
    return {"total": total, "us": us_krw, "kr": kr_krw, "cash": max(0.0, (total or 0) - us_krw - kr_krw),
            "pnl": pnl, "fx": fx, "src": src, "usd_cash": summ.get("usd_cash"), "krw_cash": summ.get("cash_krw")}


def render_home(lc, cache: dict, ai_state: dict, quote_fn, activity: list[dict], now: datetime | None = None) -> str:
    """lc: 실계좌 설정 · cache: 증권사 잔고 캐시 · ai_state: AI 실계좌 장부 · activity: [{t, mk, kind, text, tone}] (최신 먼저)."""
    now = now or datetime.now(KST)
    frac = getattr(lc, "core_frac", 0.0) or 0.0
    summ = cache.get("summary") or {}
    fx = summ.get("usd_rate") or lc.usdkrw
    holds = [h for h in cache.get("holdings") or [] if h.get("qty", 0) > 0]
    cst = core.load_state(lc.data_dir)
    own = cst.get("own") or {}
    aipos = ai_state.get("positions") or {}
    out = []

    # ── 총자산 (한 번 계산해서 화면 전체가 같은 값을 씀)
    val = lambda h: h.get("value") or (h.get("last") or h.get("avg") or 0) * h["qty"]   # noqa: E731
    A = account_total(cache, lc.usdkrw)
    total = A["total"]
    stock_krw = A["us"] + A["kr"]
    base = stock_krw - A["pnl"]
    cls = "up" if A["pnl"] > 0 else "dn" if A["pnl"] < 0 else "mut"
    at = cache.get("at")
    if total:
        out.append("<section class='card hero'><div class=lab><span>총자산 · 증권사 계좌 전체</span>"
                   + (f"<span class=num>{datetime.fromtimestamp(at, KST):%H:%M} 기준</span>" if at else "") + "</div>"
                   f"<div class='tot num'>{total:,.0f}원</div>"
                   + (f"<div class='chg num {cls}'>보유 주식 평가손익 {A['pnl']:+,.0f}원 ({A['pnl'] / base * 100:+.1f}%)</div>" if base > 0 else "")
                   + "<div class=chips>"
                   + f"<span>미국 주식 <b class=num>{A['us'] / 1e4:,.0f}만</b></span>"
                   + (f"<span>국내 주식 <b class=num>{A['kr'] / 1e4:,.0f}만</b></span>" if A["kr"] else "")
                   + f"<span>현금 <b class=num>{A['cash'] / 1e4:,.0f}만</b></span>"
                   + f"<span>환율 <b class=num>{fx:,.0f}</b></span></div></section>")
    else:
        out.append("<section class='card hero'><div class=lab><span>총자산</span></div>"
                   "<div class=why>증권사 잔고를 불러오는 중… (30초마다 갱신)</div></section>")

    # ── 성적: 실제 vs 예상
    ser0 = core.series(quote_fn)
    out.append(perf_card(lc.data_dir, total, ser0["c"][-1] if ser0 and ser0.get("c") else None, now))

    # ── 지금 전략
    sig = core.preview(quote_fn) or cst.get("sig") or {}
    ex = sig.get("e", 0.0) if sig else 0.0
    mode = "off" if frac <= 0 else ("atk" if sig.get("above") else "def")
    label = {"atk": "공격 모드", "def": "방어 모드", "off": "꺼짐"}[mode]
    if not sig:
        head = "시세 확인 중"
    elif sig.get("above"):
        head = f"나스닥 {ex:.1f}배로 투자"
    else:
        head = "하락 추세 · 이 몫도 지금은 AI 종목 매매가 씀"
    ser = core.series(quote_fn)
    last = ser["c"][-1] if ser and ser.get("c") else None
    sma, fast = sig.get("sma"), sig.get("fast")
    nxt = core.next_run_kst(now.astimezone(ET))
    w = core.weights(ex) if sig else {}
    names = {"QQQ": "QQQ · 나스닥100", "TQQQ": "TQQQ · 나스닥100 3배", "SGOV": "SGOV · 초단기 국채"}
    stack = "".join(f"<i style='width:{v * 100:.1f}%;background:{PALETTE.get(k)}'></i>" for k, v in w.items() if v > 0)
    wrows = "".join(f"<div class=r><span class=k><i style='background:{PALETTE.get(k)}'></i>{names.get(k, k)}</span>"
                    f"<span class='v num'>{v * 100:.0f}%</span></div>" for k, v in sorted(w.items(), key=lambda x: -x[1]) if v > 0)
    kp = []
    kp.append(f"<div><div class=k>QQQ</div><div class='v num'>{last:,.2f}</div></div>" if last else
              "<div><div class=k>QQQ</div><div class=v>-</div></div>")
    if fast and sma:                                   # 12/24: 추세 = 50일선 vs 200일선 (골든크로스)
        kp.append(f"<div><div class=k>50일선−200일선</div><div class='v num {'up' if fast > sma else 'dn'}'>{(fast / sma - 1) * 100:+.1f}%</div></div>")
    else:
        kp.append("<div><div class=k>50일선−200일선</div><div class=v>-</div></div>")
    kp.append(f"<div><div class=k>변동성</div><div class='v num'>{sig['vol'] * 100:.0f}%</div></div>" if sig.get("vol") else
              "<div><div class=k>변동성</div><div class=v>-</div></div>")
    wd = "월화수목금토일"
    when = (f"다음 판단 {nxt:%m/%d}({wd[nxt.weekday()]}) {nxt:%H:%M} · 미국 장 마감 10분 전에 하루 한 번만 사고팖" if nxt else "")
    why = ("나스닥 50일 평균선이 200일 평균선 위(골든크로스) = 상승 추세. 시장이 조용할수록 비중을 키움 (최대 3배)" if sig.get("above") else
           "나스닥 50일 평균선이 200일 평균선 아래(데드크로스) = 하락 추세. 50일선이 다시 올라설 때까지 이 전략은 ETF 를 안 사고, "
           "그 돈을 AI 종목 매매가 씀")
    out.append("<h2 class=sec>지금 전략</h2><section class='card strat'>"
               f"<div class=lab><span>핵심 ETF 전략 · 봇 돈의 {frac * 100:.0f}%</span><span class='mode {mode}'>{label}</span></div>"
               f"<div class=head>{e(head)}</div><div class=why>{why}</div>"
               + spark(ser, "atk" if sig.get("above") else "def")
               + "<div class=leg><span><i></i>나스닥(QQQ)</span><span><i class=f></i>50일 평균선</span><span><i class=d></i>200일 평균선</span></div>"
               + "<div class=hk>" + "".join(kp) + "</div>"
               + "<div class=gauge><div class=lab><span>투자 배수</span><span class=num>" + f"{ex:.2f}배</span></div>"
               + f"<div class=tr><div class=fl style='width:{min(ex, 3) / 3 * 100:.1f}%'></div></div>"
               + "<div class=tk><span>0 (현금)</span><span>1배</span><span>2배</span><span>3배</span></div></div>"
               + (f"<div class=stack>{stack}</div><div class=rows>{wrows}</div>" if stack else "")
               + (f"<div class=why style='margin-top:10px'>{when}</div>" if when else "") + "</section>")

    # ── 돈 배분
    px = {h["symbol"]: (h.get("last") or h.get("avg") or 0) for h in holds}
    core_krw = sum(q * px.get(s, (cst.get("px") or {}).get(s, 0)) for s, q in own.items()) * fx
    ai_krw = sum(p["qty"] * px.get(s, (ai_state.get("prices") or {}).get(s, p["entry"])) for s, p in aipos.items()) * fx
    krh = [h for h in cache.get("kr_holdings") or [] if h.get("qty", 0) > 0]
    krpos = _kr_ai_positions(lc.data_dir)
    kr_ai = sum(val(h) for h in krh if h["symbol"] in krpos)
    core_krw, ai_krw = min(core_krw, A["us"]), min(ai_krw, max(0.0, A["us"] - core_krw))
    other = max(0.0, A["us"] + A["kr"] - core_krw - ai_krw - kr_ai)
    parts = [("핵심 ETF", core_krw, "var(--core)"), ("AI 종목 (미국)", ai_krw, "var(--ai)"),
             ("AI 종목 (국내)", kr_ai, "var(--ai)"), ("직접 산 종목", other, "var(--kr)"), ("현금", A["cash"], "var(--cash)")]
    tot = total or sum(v for _, v, _ in parts) or 1
    use = frac * sum(v for k, v in w.items() if k in (core.BASE, core.LEV)) if sig else frac   # 지금 신호로 핵심이 주식에 쓸 몫
    out.append("<h2 class=sec>돈 배분</h2><section class=card>"
               f"<div class=lab><span>목표: 핵심 {use * 100:.0f}% · AI {100 - use * 100:.0f}%"
               + (" (하락 추세라 핵심 몫도 AI)" if frac > 0 and sig and use <= 0 else "") + "</span>"
               f"<span class=num>합계 {tot / 1e4:,.0f}만</span></div>"
               "<div class=stack>" + "".join(f"<i style='width:{v / tot * 100:.1f}%;background:{c}'></i>" for _, v, c in parts if v > 0) + "</div>"
               "<div class=rows>" + "".join(f"<div class=r><span class=k><i style='background:{c}'></i>{n}</span>"
                                            f"<span class='v num'>{v:,.0f}원<small>{v / tot * 100:.0f}%</small></span></div>"
                                            for n, v, c in parts if v >= 1 or n in ("핵심 ETF", "AI 종목 (미국)"))
               + "</div>" + ("<div class=why style='margin-top:8px'>AI 종목이 팔리면 그 돈이 목표 비율에 맞게 핵심 ETF 로 옮겨갑니다.</div>"
                            if use > 0 and core_krw < tot * use * 0.9 else "") + "</section>")

    # ── 보유 종목 (미국 달러 → 원화 환산, 국내는 원화 그대로)
    if holds or krh:
        rows = []
        for h in sorted(holds, key=lambda h: -val(h)):
            s = h["symbol"]
            tag = ("<span class='tag c'>핵심</span>" if s in own else "<span class='tag a'>AI</span>" if s in aipos
                   else "<span class='tag m'>직접</span>")
            pl, pp = h.get("pnl") or 0, h.get("pnl_pct")
            c2 = "up" if pl > 0 else "dn" if pl < 0 else "mut"
            rows.append(f"<div class=hl><div class=lg style='background:{_sym_color(s)}'>{e(s[:4])}</div>"
                        f"<div class=nm><b>{e(s)}</b>{tag}<div>{h['qty']:,}주 · {e(h.get('name') or '')}</div></div>"
                        f"<div class=pv><b class=num>{val(h) * fx:,.0f}원</b><div class='num {c2}'>{pl * fx:+,.0f}원"
                        + (f" ({pp:+.1f}%)" if pp is not None else "") + "</div></div></div>")
        for h in sorted(krh, key=lambda h: -val(h)):
            s, nm = h["symbol"], h.get("name") or h["symbol"]
            tag = "<span class='tag a'>AI</span>" if s in krpos else "<span class='tag m'>직접</span>"
            pl, pp = h.get("pnl") or 0, h.get("pnl_pct")
            c2 = "up" if pl > 0 else "dn" if pl < 0 else "mut"
            rows.append(f"<div class=hl><div class=lg style='background:{_sym_color(s)}'>{e(nm[:2])}</div>"
                        f"<div class=nm><b>{e(nm)}</b>{tag}<div>{h['qty']:,}주 · 국내 {e(s)}</div></div>"
                        f"<div class=pv><b class=num>{val(h):,.0f}원</b><div class='num {c2}'>{pl:+,.0f}원"
                        + (f" ({pp:+.1f}%)" if pp is not None else "") + "</div></div></div>")
        holds = holds + krh
        out.append(f"<h2 class=sec>보유 {len(holds)}종목</h2><section class=card style='padding:6px 18px'>" + "".join(rows) + "</section>")

    # ── 최근 활동
    if activity:
        items = "".join(f"<div class='it {r.get('tone', '')}'><div class='t num'>{r['t']:%m/%d %H:%M}</div>"
                        f"<div class=x><b>{e(r['kind'])}</b>{e(r['text'][:120])}</div></div>" for r in activity[:8])
        out.append(f"<h2 class=sec>최근 활동</h2><section class='card feed' style='padding:8px 18px'>{items}</section>")

    # ── 봇 상태
    hb = _hb(lc.data_dir)
    names2 = (("us", "미국 매매"), ("news", "미국 속보"), ("kr", "국내 매매"), ("kr_news", "국내 속보"))
    beats = "".join(f"<span class={'bad' if not hb.get(k) or time.time() - hb[k]['ts'] > (120 if 'news' in k else 180) else ''}>{n}</span>"
                    for k, n in names2)
    if cst.get("err"):
        beats += f"<span class=bad>핵심 ETF: {e(cst['err'][:60])}</span>"
    out.append(f"<h2 class=sec>봇 상태</h2><section class=card style='padding:14px 18px'><div class=beats>{beats}</div></section>")
    return "".join(out)



# ── 성적: 실제 vs 예상 (12/12 사용자) ─────────────────────────
EXP_LO, EXP_MID, EXP_HI = 0.10, 0.12, 0.14      # 예상 연 수익 (백테스트 13.8% 를 보수적으로 낮춘 범위)
PERF_BASIS = 2                                   # 2 = 계좌 전체 총자산 (국내 주식 포함, 12/12 수정)


def perf_path(data_dir: str) -> str:
    return os.path.join(data_dir, "perf.json")


def load_perf(data_dir: str) -> dict:
    try:
        with open(perf_path(data_dir), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def record_perf(data_dir: str, total_krw: float | None, qqq: float | None = None, now: datetime | None = None) -> dict | None:
    """계좌 총자산을 하루 한 줄로 남긴다 (그날 마지막 값). 처음 기록한 날이 '시작'."""
    if not total_krw or total_krw <= 0:
        return None
    now = (now or datetime.now(KST)).astimezone(KST)
    day = now.date().isoformat()
    p = load_perf(data_dir)
    if p.get("basis") != PERF_BASIS:                     # 총자산 계산 방식이 바뀌면 기준점을 다시 잡음 (예전 값과 섞이지 않게)
        p = {"basis": PERF_BASIS}
    if not p.get("start"):
        p["start"] = {"day": day, "krw": total_krw, "qqq": qqq}
    elif qqq and not p["start"].get("qqq"):
        p["start"]["qqq"] = qqq
    p.setdefault("days", {})[day] = {"krw": total_krw, "qqq": qqq}
    os.makedirs(data_dir, exist_ok=True)
    tmp = perf_path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(p, f)
    os.replace(tmp, perf_path(data_dir))
    return p


def _perf_chart(start_day, days: list[tuple], horizon: int) -> str:
    """실제 총자산(실선)과 예상 범위(연 10~14%, 칠한 띠). x = 시작부터 날짜."""
    from datetime import date
    d0 = date.fromisoformat(start_day)
    v0 = days[0][1]
    W, H, P = 320, 130, 6
    pts = [((date.fromisoformat(d) - d0).days, v) for d, v in days]
    X = max(horizon, pts[-1][0], 1)
    band_hi = [v0 * (1 + EXP_HI) ** (x / 365) for x in range(0, X + 1, max(1, X // 40))]
    allv = [v for _, v in pts] + band_hi + [v0 * 0.9]
    lo, hi = min(allv), max(allv)
    sx = lambda x: P + x * (W - 2 * P) / X                                   # noqa: E731
    sy = lambda v: P + (hi - v) * (H - 2 * P - 12) / max(hi - lo, 1)          # noqa: E731
    xs = list(range(0, X + 1, max(1, X // 40))) + [X]
    up = " ".join(f"{sx(x):.1f},{sy(v0 * (1 + EXP_HI) ** (x / 365)):.1f}" for x in xs)
    dn = " ".join(f"{sx(x):.1f},{sy(v0 * (1 + EXP_LO) ** (x / 365)):.1f}" for x in reversed(xs))
    mid = " ".join(f"{sx(x):.1f},{sy(v0 * (1 + EXP_MID) ** (x / 365)):.1f}" for x in xs)
    act = " ".join(f"{sx(x):.1f},{sy(v):.1f}" for x, v in pts)
    lx, lv = pts[-1]
    return (f"<svg class=spark viewBox='0 0 {W} {H}' role=img aria-label='실제 총자산과 예상 범위'>"
            f"<polygon points='{up} {dn}' fill='var(--core)' opacity='.14'/>"
            f"<polyline points='{mid}' fill=none stroke='var(--core)' stroke-width='1.2' stroke-dasharray='4 4'/>"
            f"<polyline points='{act}' fill=none stroke='var(--fg)' stroke-width='2' stroke-linejoin=round/>"
            f"<circle cx='{sx(lx):.1f}' cy='{sy(lv):.1f}' r='3.5' fill='var(--fg)'/>"
            f"<text x='{P}' y='{H - 1}'>{d0:%m/%d} 시작</text><text x='{W - P}' y='{H - 1}' text-anchor=end>+{X}일</text></svg>")


def perf_card(data_dir: str, total_now: float | None, qqq_now: float | None, now: datetime | None = None) -> str:
    from datetime import date
    now = (now or datetime.now(KST)).astimezone(KST)
    p = load_perf(data_dir)
    st = p.get("start")
    if not st or not total_now:
        return ("<h2 class=sec>성적</h2><section class=card><div class=why>오늘부터 매일 총자산을 기록해 실제 성적과 예상치를 비교합니다.</div></section>")
    n = max(0, (now.date() - date.fromisoformat(st["day"])).days)
    v0 = st["krw"]
    act = total_now / v0 - 1
    e_lo, e_mid, e_hi = ((1 + r) ** (n / 365) - 1 for r in (EXP_LO, EXP_MID, EXP_HI))
    q = (qqq_now / st["qqq"] - 1) if qqq_now and st.get("qqq") else None
    cls = "up" if act > 0 else "dn" if act < 0 else "mut"
    if n < 1:
        verdict = "오늘 시작 — 내일부터 비교됩니다"
    elif act >= e_hi:
        verdict = "예상보다 좋음"
    elif act >= e_lo:
        verdict = "예상 범위 안"
    else:
        verdict = "예상보다 낮음"
    days = sorted((d, x["krw"]) for d, x in (p.get("days") or {}).items() if x.get("krw"))
    if not days or days[0][0] != st["day"]:
        days = [(st["day"], v0)] + days
    chart = _perf_chart(st["day"], days, horizon=max(90, n + 30))
    rows = [("실제", f"{act * 100:+.2f}%", f"{v0 / 1e4:,.0f}만 → {total_now / 1e4:,.0f}만원 ({total_now - v0:+,.0f}원)", cls),
            ("예상", f"{e_lo * 100:+.2f}% ~ {e_hi * 100:+.2f}%", f"{v0 * e_lo:+,.0f} ~ {v0 * e_hi:+,.0f}원", "mut")]
    if q is not None:
        rows.append(("참고: 나스닥(QQQ)", f"{q * 100:+.2f}%", "같은 기간", "mut"))
    table = "".join(f"<div class=r><span class=k>{k}</span><span class='v num {c}'>{a}<small>{b}</small></span></div>" for k, a, b, c in rows)
    proj = "".join(f"<div><div class=k>{y}년 뒤</div><div class='v num'>{total_now * (1 + EXP_MID) ** y / 1e4:,.0f}만</div>"
                   f"<div class=k style='margin-top:2px'>{total_now * (1 + EXP_LO) ** y / 1e4:,.0f}~{total_now * (1 + EXP_HI) ** y / 1e4:,.0f}만</div></div>"
                   for y in (1, 3, 5))
    note = (f"아직 {n}일째라 운의 영향이 큽니다. 몇 달은 지나야 비교가 의미 있어요." if n < 90 else
            f"연으로 환산하면 {((1 + act) ** (365 / n) - 1) * 100:+.1f}% (예상 {EXP_LO * 100:.0f}~{EXP_HI * 100:.0f}%)")
    return ("<h2 class=sec>성적 · 실제 vs 예상</h2><section class=card>"
            f"<div class=lab><span>{st['day'][5:].replace('-', '/')} 시작 · {n}일째</span>"
            f"<span class='mode {'atk' if verdict.startswith('예상보다 좋') or verdict == '예상 범위 안' else 'def' if n else 'off'}'>{verdict}</span></div>"
            + chart + "<div class=leg><span><i></i>실제 총자산</span><span><i class=d style='border-color:var(--core)'></i>예상 (연 12%, 띠는 10~14%)</span></div>"
            f"<div class='rows pf'>{table}</div>"
            f"<div class=lab style='margin-top:14px'><span>지금 금액에서 연 12%로 간다면</span></div><div class=hk>{proj}</div>"
            f"<div class='why sm' style='margin-top:10px'>{note} 예상치는 백테스트(2001~2026, 연 +13.8%)를 보수적으로 낮춘 값이며, "
            "나쁜 해에는 -30% 안팎, 중간 최대 -45%까지 빠질 수 있습니다. 입금·출금이 있으면 그만큼 성적이 틀어집니다.</div></section>")
