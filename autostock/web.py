"""읽기 전용 결과 페이지. 봇과 별도 프로세스로 돌며 data/ 의 상태·기록 파일만 읽는다.

    python -m autostock.web        # http://<서버IP>:8080/?k=<WEB_TOKEN>

주소의 k 값(.env 의 WEB_TOKEN)이 맞아야 열린다. 주문 기능은 없고, 바꿀 수 있는 설정은 실계좌 장외 거래 켜기/끄기 하나뿐이다.
"""
from __future__ import annotations

import hmac
import html
import json
import logging
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from . import config, extbox, market_hours

log = logging.getLogger("web")

MODES = {"paper": "가상매매", "kis-demo": "모의투자", "live": "실계좌"}
KST = ZoneInfo("Asia/Seoul")
ET = ZoneInfo("America/New_York")
ACTION = {"BUY": "매수", "SELL": "청산", "HOLD": "관망", "AGREE": "AI 동의", "DISAGREE": "AI 반대"}
CSS = """
:root{--bg:#f4f5f7;--card:#fff;--fg:#14161a;--mut:#667085;--line:#e4e7ec;--up:#d92d20;--dn:#1d4ed8;--acc:#111827;--ok:#16a34a;--warn:#d97706;--track:#eceef2;--vwap:#7c3aed;--noise:#0e7490}
@media(prefers-color-scheme:dark){:root{--bg:#0e1014;--card:#171a20;--fg:#eceef2;--mut:#98a2b3;--line:#272b34;--up:#ff6b5e;--dn:#6ea8ff;--acc:#eceef2;--ok:#4ade80;--warn:#fbbf24;--track:#22262e;--vwap:#a78bfa;--noise:#22d3ee}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Apple SD Gothic Neo","Malgun Gothic",sans-serif;-webkit-text-size-adjust:100%}
main{max-width:720px;margin:0 auto;padding:14px 14px 40px}
header{display:flex;justify-content:space-between;align-items:center;gap:8px;margin:2px 0 12px}
h1{font-size:17px;margin:0}h2{font-size:13px;color:var(--mut);margin:24px 2px 8px;font-weight:600;letter-spacing:.02em}
nav{display:flex;gap:6px;margin-bottom:12px}nav a{flex:1;text-align:center;padding:8px 2px;white-space:nowrap;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--mut);text-decoration:none;font-size:13.5px}
nav a.on{background:var(--acc);color:var(--bg);border-color:var(--acc);font-weight:700}
.pill{display:inline-flex;align-items:center;gap:6px;font-size:13px;padding:4px 10px;border-radius:999px;border:1px solid var(--line);background:var(--card);white-space:nowrap}
.dot{width:8px;height:8px;border-radius:50%;background:var(--mut)}.dot.ok{background:var(--ok)}.dot.warn{background:var(--warn)}.dot.bad{background:var(--up)}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}
.note{font-size:13px;color:var(--mut);margin-top:8px}.card.note{margin:0 0 10px}.note a{color:var(--fg)}
.hero .k{font-size:13px;color:var(--mut)}.hero .big{font-size:38px;font-weight:800;line-height:1.15;font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.hero .sub{font-size:14px;color:var(--mut);font-variant-numeric:tabular-nums}
.up{color:var(--up)}.dn{color:var(--dn)}.mut{color:var(--mut)}
.meter{position:relative;height:10px;border-radius:5px;background:var(--track);margin:18px 0 6px}
.meter i{position:absolute;top:0;bottom:0;border-radius:5px}.meter b{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--mut)}
.ends{display:flex;justify-content:space-between;font-size:12px;color:var(--mut);font-variant-numeric:tabular-nums}
.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:14px;padding-top:14px;border-top:1px solid var(--line)}
.stats .k{font-size:12px;color:var(--mut)}.stats .v{font-size:16px;font-weight:700;font-variant-numeric:tabular-nums}
.pos{display:flex;justify-content:space-between;align-items:baseline;gap:10px}.pos .sym{font-size:22px;font-weight:800}
.kv{display:grid;grid-template-columns:repeat(2,1fr);gap:6px 14px;margin-top:12px;font-size:14px;font-variant-numeric:tabular-nums}.kv span{color:var(--mut)}
.feed{padding:0}.row{display:grid;grid-template-columns:52px 1fr;gap:10px;padding:12px 16px;border-bottom:1px solid var(--line)}.row:last-child{border-bottom:0}
.row .t{font-size:13px;color:var(--mut);font-variant-numeric:tabular-nums;padding-top:2px}.row .h{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-weight:700;font-variant-numeric:tabular-nums}.row .h>span:last-child{white-space:nowrap;flex:none}
.row .r{font-size:13px;color:var(--mut);margin-top:2px;overflow-wrap:anywhere}
.tag{font-size:12px;font-weight:700;padding:2px 8px;border-radius:6px;border:1px solid var(--line)}.tag.buy{border-color:var(--up);color:var(--up)}.tag.sell{border-color:var(--dn);color:var(--dn)}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}th,td{padding:9px 6px;border-bottom:1px solid var(--line);text-align:left}
th{color:var(--mut);font-weight:600;font-size:12px}td.r,th.r{text-align:right}tr:last-child td{border-bottom:0}
.seg{display:flex;gap:6px;align-items:center;margin-bottom:8px}.seg button{font:inherit;font-size:13px;padding:5px 12px;border-radius:8px;border:1px solid var(--line);background:transparent;color:var(--mut);cursor:pointer}
.seg button.on{background:var(--acc);color:var(--bg);border-color:var(--acc);font-weight:700}
.lg{margin-left:auto;font-size:12px;color:var(--mut);display:flex;align-items:center;gap:4px}.lg i{width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;margin-left:6px}
.lg i.b{border-bottom:9px solid var(--up)}.lg i.s{border-top:9px solid var(--dn)}
#chart,#bc{width:100%;height:360px;display:block;touch-action:none;cursor:grab}
#tip{display:none;position:absolute;top:0;pointer-events:none;background:var(--acc);color:var(--bg);font-size:12px;padding:5px 8px;border-radius:8px;white-space:nowrap;font-variant-numeric:tabular-nums}
.sp{flex:1}.seg{flex-wrap:wrap}.legend{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;color:var(--mut);margin:2px 0 6px}
.legend span{display:inline-flex;align-items:center;gap:5px}.legend i{display:inline-block}
.lg-up{width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;border-bottom:9px solid var(--up)}
.lg-dn{width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;border-top:9px solid var(--dn)}
.lg-line{width:16px;height:0;border-top:2px solid}.lg-line.vwap{border-color:var(--vwap)}.lg-line.rng{border-top-style:dashed;border-color:var(--warn)}
.lg-band{width:14px;height:10px;border-radius:2px}.lg-band.bl{background:var(--up);opacity:.3}.lg-band.bs{background:var(--dn);opacity:.3}
.lg-line.bx{border-top-style:dotted;border-color:var(--mut)}.lg-line.nz{border-top-style:dashed;border-color:var(--noise)}
.lg-line.stp{border-top-style:dashed;border-color:var(--dn)}.lg-line.tkp{border-top-style:dashed;border-color:var(--up)}
.big2{font-size:26px;font-weight:800;line-height:1.25;margin:2px 0}.sub{font-size:14px;color:var(--mut);font-variant-numeric:tabular-nums}
.plab{display:flex;justify-content:space-between;gap:8px;margin-top:14px;font-size:13px;font-weight:700;font-variant-numeric:tabular-nums}
.pbar{display:flex;height:12px;border-radius:6px;overflow:hidden;margin:4px 0 2px;background:var(--track)}.pbar i{display:block}.pbar .u{background:var(--up)}.pbar .d{background:var(--dn)}
.verdict{margin-top:14px;padding:12px;border-radius:10px;border:1.5px solid var(--line)}.verdict.vu{border-color:var(--up)}.verdict.vd{border-color:var(--dn)}.verdict b{display:block;font-size:16px;margin-bottom:2px}.verdict.vu b{color:var(--up)}.verdict.vd b{color:var(--dn)}
table.plan{margin-top:10px}table.plan td,table.plan th{padding:7px 4px}
#bc{width:100%;height:380px;display:block;touch-action:none;cursor:grab}.zone{margin-top:8px;padding:8px 10px;border-radius:8px;font-size:13.5px;font-variant-numeric:tabular-nums}.zone.zb{border-left:4px solid var(--ok);background:color-mix(in srgb,var(--ok) 10%,transparent)}.zone.zs{border-left:4px solid var(--warn);background:color-mix(in srgb,var(--warn) 10%,transparent)}.lgs,.lgr,.lgb{display:inline-block;width:14px;border-top:2px dashed;margin-right:5px;vertical-align:middle}.lgs{border-color:var(--warn)}.lgr{border-color:var(--ok)}.lgb{border-color:var(--warn);border-top-style:dotted}.brow{position:relative;display:flex;justify-content:space-between;padding:4px 8px;font-size:13.5px;font-variant-numeric:tabular-nums}.brow i{position:absolute;right:0;top:2px;bottom:2px;opacity:.15}.brow.ask span:first-child{color:var(--dn)}.brow.ask i{background:var(--dn)}.brow.bid span:first-child{color:var(--up)}.brow.bid i{background:var(--up)}.brow span{position:relative}.bhead{display:flex;justify-content:space-between;font-size:12px;color:var(--mut);padding:0 8px 4px}.bmid{text-align:center;font-size:12px;color:var(--mut);padding:4px;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}.tgl{font:inherit;font-weight:700;padding:8px 18px;border-radius:10px;border:1px solid var(--acc);background:var(--acc);color:var(--bg);cursor:pointer}tr.cur td{font-weight:700}details summary{cursor:pointer;font-size:13px;color:var(--mut);margin-top:16px}small{font-size:11.5px}h3{font-size:13px;color:var(--mut);margin:18px 0 4px;font-weight:600}.seg .mutt{font-size:13px;margin-right:2px}.zb{font:inherit;font-size:13px;padding:3px 10px;border-radius:8px;border:1px solid var(--line);background:transparent;color:var(--mut);cursor:pointer}
.tu{color:var(--up)}.td{color:var(--dn)}.mutt{color:var(--mut)}.warnt{color:var(--warn)}.pad{padding:0 4px}
.hold{margin-bottom:10px}.pnlbig{font-size:18px;font-weight:800;font-variant-numeric:tabular-nums}.pnlbig small{font-size:13px}
dl.kv{display:grid;grid-template-columns:max-content 1fr;gap:5px 14px;margin:12px 0 0;font-size:14px;font-variant-numeric:tabular-nums}
dl.kv dt{color:var(--mut)}dl.kv dd{margin:0;text-align:right}
.actlog{max-height:420px;overflow-y:auto}.actlog .row{padding:8px 14px}.actlog .a{font-size:13.5px;overflow-wrap:anywhere}
.trip .h{flex-wrap:wrap}.trip .h>span:first-child{white-space:nowrap}
.spans{display:flex;gap:4px;margin:0 0 8px}.spans button{flex:1;font:inherit;font-size:12px;padding:4px 0;border-radius:7px;border:1px solid var(--line);background:transparent;color:var(--mut);cursor:pointer}
.spans button.on{background:var(--acc);color:var(--bg);border-color:var(--acc);font-weight:700}
.trip .leg{font-size:13px;margin-top:3px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}.trip .leg b{font-size:12px;margin-right:4px}
.stats4{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-top:10px;padding-top:12px;border-top:1px solid var(--line)}
.stats4 .k{font-size:12px;color:var(--mut)}.stats4 .v{font-size:16px;font-weight:700;font-variant-numeric:tabular-nums}
#tip .tu{color:#ff9b91}#tip .td{color:#9cc2ff}
footer{color:var(--mut);font-size:12px;margin:20px 2px}

/* ── 정리된 디자인 (공통) */
:root{--r:16px}
body{background:var(--bg);letter-spacing:-.005em}
main{padding:12px 14px 48px}
header{margin:4px 2px 12px}h1{font-size:18px;font-weight:800;letter-spacing:-.02em}h1 small{font-size:12px;font-weight:600;color:var(--mut);margin-left:8px;letter-spacing:0}
h2{font-size:12px;text-transform:none;color:var(--mut);margin:22px 4px 8px;font-weight:700;letter-spacing:.03em;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.hsub{font-weight:500;letter-spacing:0;font-size:12px}
nav{gap:4px;padding:4px;background:var(--track);border-radius:12px;margin-bottom:14px}nav a{border:0;background:transparent;padding:7px 2px;border-radius:9px;font-weight:600}
nav a.on{background:var(--card);color:var(--fg);box-shadow:0 1px 3px rgba(0,0,0,.12)}
.card{border:0;border-radius:var(--r);box-shadow:0 1px 2px rgba(16,24,40,.06),0 1px 3px rgba(16,24,40,.04)}
@media(prefers-color-scheme:dark){.card{box-shadow:none;border:1px solid var(--line)}}
.card.empty{color:var(--mut);text-align:center;padding:18px}
.hero{margin-top:10px}.hero .big{font-size:34px}.hero .sub{margin-top:2px}
.grid4{grid-template-columns:repeat(4,1fr);gap:8px}.grid4 dt{font-size:11.5px;color:var(--mut)}.grid4 dd{margin:2px 0 0;font-weight:700;font-size:14px}
@media(max-width:420px){.grid4{grid-template-columns:repeat(3,1fr)}}
.pos .sym{font-size:20px}
.trip .tmain{min-width:0}.trip .tr{display:flex;flex-direction:column;align-items:flex-end;line-height:1.25}.trip .tr small{font-weight:600}
.row{padding:11px 14px}.row .t{font-size:12px;line-height:1.35}.row .a{font-size:13.5px}
.more{padding:4px 14px}.more details{border-bottom:1px solid var(--line)}.more details:last-child{border-bottom:0}
.more summary{list-style:none;padding:13px 2px;margin:0;font-size:14px;font-weight:600;color:var(--fg);display:flex;justify-content:space-between}
.more summary::after{content:'＋';color:var(--mut)}.more details[open] summary::after{content:'－'}.more summary::-webkit-details-marker{display:none}
.more .feed .row{padding:8px 2px}.more table{margin-bottom:8px}.more .note{margin:0 2px 10px}
.legend{margin:8px 0 0;gap:4px 10px}.lg-line.fcl{border-color:var(--vwap);border-top-width:3px}.lg-line.okl{border-color:var(--ok)}.lg-line.wrl{border-color:var(--warn)}.lg-line.pdl{border-color:var(--vwap);border-top-style:dashed;opacity:.7}
.lgdot{width:7px;height:7px;border-radius:50%}.lgdot.okd{background:var(--ok)}.lgdot.wrd{background:var(--warn)}
.note.small{font-size:12px}.seg button{border-radius:999px;padding:4px 11px}.zb{border-radius:999px}
footer{font-size:12px;color:var(--mut);text-align:center;margin-top:20px}
.acct .big{font-size:30px;font-weight:800;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}.chip{background:var(--track);border-radius:999px;padding:4px 10px;font-size:12.5px;font-variant-numeric:tabular-nums}.chip b{font-weight:700}
.trow{display:flex;justify-content:space-between;align-items:center;gap:10px}.trow .tgl{padding:6px 14px;font-size:13px}
"""


from .webchart import CHART_JS  # noqa: E402
from .boardjs import BOARD_JS  # noqa: E402
from .chartjs import CHART_CORE  # noqa: E402
from . import board  # noqa: E402
from . import webdata  # noqa: E402

STORE: webdata.BarStore | None = None


def _read(cfg, mode):
    return webdata.read(cfg, mode)


def _kst(ts: str, fmt: str = "%H:%M") -> str:
    try:
        return datetime.fromisoformat(ts).astimezone(KST).strftime(fmt)
    except ValueError:
        return ts[11:16]


def _next_open(cfg, now: datetime) -> str:
    market_hours.ENABLED = cfg.sessions
    o = market_hours.next_open(now)
    if o is None:
        return "?"
    o = o.astimezone(KST)
    return f"{'월화수목금토일'[o.weekday()]}요일 {o:%H:%M}"


def _nav(token: str, mode: str, running) -> str:
    e = html.escape
    tabs = [("ai", "AI 발굴")] + [(m, name) for m, name in MODES.items() if m in running]   # 차트·시간외·안 쓰는 모드 탭은 숨김
    return "".join(f"<a{' class=on' if m == mode else ''} href='/?k={e(token)}&mode={m}'>{e(n)}</a>" for m, n in tabs)


def trade_day(ts: str):
    """거래가 속한 미국 거래일: 미국 동부 20:00 이후(주간거래)는 다음 날로 센다. 프리·정규·애프터는 그날."""
    return (datetime.fromisoformat(ts).astimezone(market_hours.ET) + timedelta(hours=4)).date()


KIND_KO = {"fade": "개장 되돌림", "orb": "돌파", "box": "박스권"}


def _signal_book(cfg, mode: str) -> str:
    """신호 장부: 산 신호와 걸러서 안 산 신호의 '샀다면' 결과 비교."""
    from . import signals as sigbook
    e = html.escape
    cls = lambda v: "up" if v > 0 else "dn" if v < 0 else "mut"
    rs = sigbook.rows(cfg, mode)
    if not rs:
        return ""
    tbl = ""
    for x in sigbook.summary(rs):
        avg = "" if x["avg"] is None else f"{x['avg']:+.2f}%"
        win = "" if x["win"] is None else f"{x['win'] * 100:.0f}%"
        tbl += (f"<tr><td>{KIND_KO.get(x['kind'], x['kind'])}</td><td>{'산 것' if x['taken'] else '거른 것'}</td>"
                f"<td class=r>{x['n']} ({x['done']} 결과)</td><td class='r {cls(x['avg'] or 0)}'>{avg}</td><td class=r>{win}</td></tr>")
    recent = "".join(
        f"<div class=row><div class=t>{_kst(r['ts'], '%m-%d %H:%M')}</div><div class=a>"
        f"<span class='tag {'buy' if r.get('taken') else ''}'>{'샀음' if r.get('taken') else '거름'}</span> "
        f"{KIND_KO.get(r['kind'], r['kind'])} {e(r['symbol'])}"
        + (f" · {e(r.get('why', ''))}" if r.get("why") else "")
        + (f" · 샀다면 <b class={cls(r['res']['pct'])}>{r['res']['pct']:+.2f}%</b> ({e(r['res']['exit'])})" if r.get("res") else " · 결과 대기")
        + "</div></div>" for r in rs[-15:][::-1])
    return ("<details><summary>신호 장부 (산 것 vs 거른 것)</summary><table><tr><th>종류</th><th></th><th class=r>신호</th>"
            "<th class=r>샀다면 평균</th><th class=r>승률</th></tr>" + tbl + "</table>"
            "<div class=note>걸러서 안 산 신호도 '그때 샀다면' 결과(비용 0.6% 뺌)를 계산해, 필터가 실제로 손실을 막았는지 확인합니다.</div>"
            f"<div class=feed>{recent}</div></details>")


def cfg_paper():
    from . import config as _c
    return _c.load("paper")


def render(cfg, mode: str, token: str, now: datetime | None = None) -> str:
    e = html.escape
    now = now or datetime.now(KST)
    state, events, live = _read(cfg, mode)
    fx = cfg.usdkrw
    if mode != "paper":                               # 실계좌·모의투자: 증권사가 쓰는 오늘 환율로 원화 환산
        fx = (((webdata._acct_cache.get(mode) or {}).get("summary") or {}).get("usd_rate")) or fx
    real = webdata._realized_cache.get(mode) if mode != "paper" else None
    real = real if real and not real.get("error") and real.get("rows") is not None else None

    def won(v: float, sign: bool = True) -> str:
        return f"{v * fx:+,.0f}원" if sign else f"{v * fx:,.0f}원"

    def usd(v: float) -> str:
        return f"${v:,.2f}" if v is not None else "-"

    def cls(v) -> str:
        return "mut" if v is None else "up" if v > 0 else "dn" if v < 0 else "mut"

    def arrow(v) -> str:
        return "" if v is None else "▲" if v > 0 else "▼" if v < 0 else ""

    # ── 상태 표시
    running = mode in cfg.modes
    age = None
    if live:
        try:
            age = (now - datetime.fromisoformat(live["ts"])).total_seconds()
        except (ValueError, KeyError):
            pass
    if not running:
        dot, label = "", "실행 안 함"
    elif age is None or age > 150:
        dot, label = "bad", "봇 응답 없음"
    elif live["status"] == "running":
        dot, label = "ok", "매매 중"
    elif live["status"] == "halted":
        dot, label = "warn", "오늘 매매 종료"
    elif live["status"] == "error":
        dot, label = "bad", "오류 발생"
    else:
        dot, label = "", f"장 닫힘 · {_next_open(cfg, now)} 개장"

    out = [f"<!doctype html><html lang=ko><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<meta http-equiv=refresh content=120><meta name=referrer content=no-referrer><title>autostock</title>"
           f"<style>{CSS}</style><main><header><h1>{e(' · '.join(cfg.symbols))}<small>{MODES[mode]}</small></h1>"
           f"<span class=pill><span class='dot {dot}'></span>{e(label)}</span></header><nav>"]
    out.append(_nav(token, mode, cfg.modes) + "</nav>")
    if not running:
        out.append(f"<div class='card note'>지금 실행 중이 아니라 지난 기록만 보입니다.</div>")

    # ── 총액: 실계좌·모의투자는 증권사 총 평가금액, 가상매매는 봇 장부 자산
    s = state or {"date": "", "realized_usd": 0.0, "trades": 0, "wins": 0, "losses": 0, "halted": "", "open": None, "history": []}
    o = s.get("open")
    unreal = (live or {}).get("unrealized_usd") if o and age is not None and age <= 150 else None
    led = (live or {}).get("ledger")
    if not led:
        try:
            with open(os.path.join(cfg.data_dir, f"ledger_{mode}.json"), encoding="utf-8") as f:
                led = json.load(f)
        except (FileNotFoundError, ValueError):
            led = None
    equity = cfg.capital_usd + (led["realized_usd"] if led else 0)
    acct_total = ((webdata._acct_cache.get(mode) or {}).get("summary") or {}).get("total_krw") if mode != "paper" else None
    total_usd = acct_total / fx if acct_total else equity          # '총액 대비' 계산 기준
    if mode != "paper":
        out.append(_account_card(cfg, mode))
        if mode == "live":
            out.append(_ext_toggle(cfg, mode, token))
    elif cfg.news_pick:
        out.append(_news_card(cfg))
    tests = [x for x in events if x.get("kind") == "ordertest"]
    if mode != "paper" and tests and not tests[-1].get("ok"):
        out.append(_test_status(cfg, mode, events, live))          # 주문 테스트가 실패했을 때만 위에 크게

    # ── 오늘 손익: 세션(주간·프리·정규·애프터)과 상관없이 미국 거래일 하루 전체 (주간거래는 그다음 거래일로 셈)
    tday = trade_day
    trips0, _ = webdata.round_trips(events, cfg.fee_pct)
    day = tday(datetime.now(market_hours.ET).isoformat())
    if not market_hours.trading_day(day):                        # 주말·휴장일이면 직전 거래일
        while not market_hours.trading_day(day):
            day -= timedelta(days=1)
    tdone = [t for t in trips0 if t["pnl"] is not None and tday(t["sell_ts"]) == day]
    day_real = sum(t["pnl"] for t in tdone)
    total = day_real + (unreal or 0)
    target, limit = cfg.target_usd, cfg.max_loss_usd
    pct = total / cfg.capital_usd * 100 if cfg.capital_usd else 0
    span = target + limit
    zero = limit / span * 100
    pos = min(max((total + limit) / span * 100, 0), 100)
    lo, hi = sorted((zero, pos))
    color = "var(--up)" if total > 0 else "var(--dn)"
    key = s.get("date") or ""
    sname = {"D": "주간거래", "P": "프리마켓", "A": "애프터마켓"}.get(key[-1:], "정규장") if key else ""
    out.append(f"<section class='card hero'><div class=k>오늘 손익 (미국 {day.month}/{day.day} 거래일 전체)"
               f"{' · 보유 평가 포함' if unreal is not None else ''}</div>"
               f"<div class='big {cls(total)}'>{arrow(total)} {won(total)}</div>"
               f"<div class=sub>운용금 대비 {pct:+.2f}%{f' · 총액 대비 {total / total_usd * 100:+.2f}%' if mode != 'paper' and total_usd else ''}</div>"
               f"<div class=meter role=img aria-label='손실한도와 목표 사이 현재 위치'><i style='left:{lo:.1f}%;width:{hi - lo:.1f}%;background:{color}'></i>"
               f"<b style='left:{zero:.1f}%'></b></div>"
               f"<div class=ends><span>-{cfg.daily_max_loss_krw / 1e4:,.0f}만</span><span>+{cfg.daily_target_krw / 1e4:,.0f}만</span></div>"
               f"<div class=stats><div><div class=k>거래</div><div class=v>{len(tdone)}회</div></div>"
               f"<div><div class=k>승 / 패</div><div class=v>{sum(t['pnl'] > 0 for t in tdone)} / {sum(t['pnl'] <= 0 for t in tdone)}</div></div>"
               f"<div><div class=k>{'계좌 총액' if acct_total else '현재 자산'}</div><div class=v>{(acct_total or equity * fx) / 1e4:,.1f}만</div></div></div>"
               + (f"<div class=note>누적 실현 <b class='{cls(led['realized_usd'])}'>{won(led['realized_usd'])}</b> · {led.get('trades', 0)}건"
                  f" · {_kst(led['start'], '%m-%d')}부터</div>" if led else "")
               + (f"<div class=note>지금 {sname} 세션만 보면 {won(s['realized_usd'])} (일일 목표·손실 한도는 세션마다 따로 셈)</div>"
                  if key and len(cfg.sessions) > 1 else "")
               + (f"<div class='note warnt'>멈춤: {e(s['halted'])}</div>" if s["halted"] else "") + "</section>")

    # ── 보유 종목
    acct = webdata.account(cfg, mode, state, live)
    trips, _open_lots = webdata.round_trips(events, cfg.fee_pct)
    out.append("<h2>보유</h2>")
    if acct.get("loading"):
        out.append("<section class='card note'>증권사 잔고를 불러오는 중입니다 (최대 30초).</section>")
    elif acct.get("error"):
        out.append(f"<section class='card note'>잔고 조회 실패: {e(acct['error'])}</section>")
    elif not acct["holdings"]:
        out.append("<section class='card empty'>보유 종목 없음 · 현금 대기</section>")
    for h in acct.get("holdings", []):
        q, avg, last = h["qty"], h["avg"], h.get("last")
        if o and h["symbol"] == o.get("symbol") and not last:
            last = (live or {}).get("last")
        cost = avg * q
        value = h.get("value") or (last * q if last else None)
        pnl = h.get("pnl") if h.get("pnl") is not None else (value - cost if value else None)
        if h.get("bot") and o and unreal is not None and mode == "paper":
            pnl = unreal
        ppct = pnl / cost * 100 if pnl is not None and cost else None
        head = (f"<div class='{cls(pnl)} pnlbig'>{arrow(pnl)} {won(pnl)} <small>{ppct:+.2f}%</small></div>"
                if pnl is not None else "<div class=mut>평가 중</div>")
        rows = [("수량", f"{q:,}주"), ("평단", usd(avg)), ("현재가", usd(last) if last else "-"),
                ("평가금액", won(value, False) if value else "-")]
        if h.get("bot") and o and h["symbol"] == o["symbol"]:
            ent = o["entry_price"]
            rows += [("손절", usd(ent * (1 - o["stop_pct"] / 100))), ("익절", usd(ent * (1 + o["take_pct"] / 100)))]
        tag = "" if h.get("bot") else " <span class='tag mutt'>봇 관리 밖</span>"
        out.append(f"<section class='card hold'><div class=pos><div class=sym>{e(h['symbol'])}{tag}</div>{head}</div>"
                   "<dl class='kv grid4'>" + "".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in rows) + "</dl></section>")
    if acct.get("mismatch"):
        out.append(f"<div class='note pad warnt'>⚠ {e(acct['mismatch'])}</div>")

    # ── 차트
    held_sym = o["symbol"] if o else cfg.bull
    out.append("<h2>차트</h2><section class=card><div class=seg>"
               + "".join(f"<button data-sym='{e(s_)}'{' class=on' if s_ == held_sym else ''}>{e(s_)}</button>" for s_ in cfg.symbols)
               + "<span class=sp></span>"
               + "".join(f"<button data-span='{v}'>{t}</button>" for v, t in ((60, "1h"), (120, "2h"), (240, "4h"), (0, "전체")))
               + "</div><div class=seg>" + "".join(f"<button data-ctf='{k}'{' class=on' if k == '1m' else ''}>{v}</button>" for k, v in board.TFLABEL.items())
               + "<button data-czoom=out class=zb>－</button><button data-czoom=in class=zb>＋</button></div>"
               f"<canvas id=chart data-mode='{e(mode)}' data-sym='{e(held_sym)}'></canvas>"
               "<div class=legend><span><i class='lg-up'></i>매수</span><span><i class='lg-dn'></i>매도</span>"
               "<span><i class='lg-line vwap'></i>VWAP</span><span><i class='lg-line fcl'></i>예상</span>"
               "<span><i class='lg-line pdl'></i>지난 예측</span><span><i class='lgdot okd'></i>맞음</span><span><i class='lgdot wrd'></i>틀림</span></div>"
               "<div id=cmsg class='note small'>불러오는 중…</div></section>")

    # ── 거래 내역: 각 거래의 손익과 총액 대비 %
    if trips:
        done = [t for t in trips if t["pnl"] is not None]
        today = [t for t in trips if (s.get("date") or "")[:10] and t["sell_ts"][:10] == (s.get("date") or "")[:10]]
        cum = sum(t["pnl"] for t in done)
        if real:                                      # 합계는 증권사가 계산한 실현손익 (수수료·환율이 실제와 같음)
            rk = real["total_krw"]
            out.append(f"<h2>거래 <span class=hsub>오늘 {len(today)} · 전체 {len(trips)} · 실현손익(증권사) "
                       f"<b class={cls(rk)}>{rk:+,.0f}원</b> (총액 대비 {rk / (total_usd * fx) * 100:+.2f}%)</span></h2><section class='card feed'>")
        else:
            out.append(f"<h2>거래 <span class=hsub>오늘 {len(today)} · 전체 {len(trips)} · 합계 "
                       f"<b class={cls(cum)}>{won(cum)}</b> (총액 대비 {cum / total_usd * 100:+.2f}%)</span></h2><section class='card feed'>")
        for t in trips[-30:][::-1]:
            p = t["pnl"]
            tp = p / total_usd * 100 if p is not None and total_usd else None
            right = (f"<span class='{cls(p)}'>{won(p)}</span><small class='{cls(p)}'>{t['pct']:+.2f}% · 총액 {tp:+.2f}%</small>"
                     if p is not None and t["pct"] is not None else "")
            legs = (f"{usd(t['buy_px'])} → {usd(t['sell_px'])}" if t["buy_px"] else f"매도 {usd(t['sell_px'])}")
            held = f" · {t['hold_min']:.0f}분" if t["hold_min"] is not None else ""
            out.append(f"<div class='row trip'><div class=t>{_kst(t['sell_ts'], '%m-%d')}<br>{_kst(t['sell_ts'])}</div>"
                       f"<div class=tmain><div class=h><span>{e(t['symbol'])} <small class=mut>{t['qty']:,}주</small></span><span class=tr>{right}</span></div>"
                       f"<div class=r>{legs}{held} · {e(_short_reason(t['sell_reason']))}</div></div></div>")
        out.append("</section>")
        if done:
            pts, c = [], 0.0
            for t in done:
                c += t["pnl"]
                pts.append(c)
            wins = [t for t in done if t["pnl"] > 0]
            out.append(f"<section class=card style='margin-top:10px'>{_equity_svg(pts, fx)}"
                       f"<div class=stats4><div><div class=k>승률</div><div class=v>{len(wins) / len(done) * 100:.0f}%</div></div>"
                       f"<div><div class=k>평균 이익</div><div class='v up'>{won(sum(t['pnl'] for t in wins) / len(wins)) if wins else '-'}</div></div>"
                       f"<div><div class=k>평균 손실</div><div class='v dn'>{won(sum(t['pnl'] for t in done if t['pnl'] <= 0) / max(1, len(done) - len(wins))) if len(done) > len(wins) else '-'}</div></div>"
                       f"<div><div class=k>수수료</div><div class=v>{won(sum(t['fees'] for t in done), False)}</div></div></div></section>")

    # ── 접어 둔 자세한 정보
    out.append("<h2>자세히</h2><section class='card more'>")
    orb = (live or {}).get("orb") if cfg.strategy == "orb" else None
    out.append(f"<details><summary>전략 · 지금 상태</summary><div class=note>{e((orb or {}).get('status') or '-')}</div>"
               f"<div class=note>{_strategy_text(cfg)}</div></details>")
    acts = webdata.activity(cfg, mode, 40)
    if acts:
        rows = "".join(f"<div class=row><div class=t>{_kst(x['ts'])}</div><div class=a>{e(x.get('msg', ''))}</div></div>" for x in acts[::-1])
        out.append(f"<details><summary>활동 로그 <span class=mut>· {_kst(acts[-1]['ts'])}</span></summary><div class='feed actlog'>{rows}</div></details>")
    if trips and len(cfg.sessions) > 1:
        by = defaultdict(lambda: [0.0, 0, 0])
        for t in trips:
            if t["pnl"] is not None:
                g = by[market_hours.session_of(t["buy_ts"] or t["sell_ts"])]
                g[0] += t["pnl"]
                g[1] += 1
                g[2] += t["pnl"] > 0
        out.append("<details><summary>시간대별</summary><table><tr><th>시간대</th><th class=r>손익</th><th class=r>거래</th><th class=r>승률</th></tr>"
                   + "".join(f"<tr><td>{market_hours.LABEL[x]}</td><td class='r {cls(by[x][0])}'>{won(by[x][0])}</td><td class=r>{by[x][1]}</td>"
                             f"<td class=r>{by[x][2] / by[x][1] * 100:.0f}%</td></tr>" for x in ("regular", "pre", "post", "day") if x in by)
                   + "</table></details>")
    if real and real["rows"]:
        kd = defaultdict(lambda: [0.0, 0, defaultdict(float)])
        for r in real["rows"]:
            d = kd[r["day"]]
            d[0] += r["krw"]
            d[1] += 1
            d[2][r["symbol"]] += r["krw"]
        out.append("<details open><summary>일별 실현손익 (증권사, 미국 날짜)</summary><table><tr><th>날짜</th><th class=r>손익</th><th class=r>총액 대비</th><th>종목별</th></tr>"
                   + "".join(f"<tr><td>{e(d[4:6] + '-' + d[6:8])}</td><td class='r {cls(kd[d][0])}'>{kd[d][0]:+,.0f}원</td>"
                             f"<td class='r {cls(kd[d][0])}'>{kd[d][0] / (total_usd * fx) * 100:+.2f}%</td>"
                             f"<td class=mutt style='font-size:12.5px'>{' · '.join(f'{k} {v:+,.0f}' for k, v in kd[d][2].items())}</td></tr>"
                             for d in sorted(kd, reverse=True))
                   + "</table><div class=note>한국투자증권 '실현손익'과 같은 값입니다 (실제 수수료·환율). 아래 거래별 금액은 봇 기록으로 계산해 조금 다를 수 있습니다.</div></details>")
    elif trips:
        days = defaultdict(lambda: [0.0, 0, 0])
        for t in trips:
            if t["pnl"] is not None:
                d = days[t["sell_ts"][:10]]
                d[0] += t["pnl"]
                d[1] += 1
                d[2] += t["pnl"] > 0
        out.append("<details><summary>일별</summary><table><tr><th>날짜</th><th class=r>손익</th><th class=r>총액 대비</th><th class=r>거래</th><th class=r>승률</th></tr>"
                   + "".join(f"<tr><td>{e(d[5:])}</td><td class='r {cls(days[d][0])}'>{won(days[d][0])}</td>"
                             f"<td class='r {cls(days[d][0])}'>{days[d][0] / total_usd * 100:+.2f}%</td><td class=r>{days[d][1]}</td>"
                             f"<td class=r>{days[d][2] / days[d][1] * 100:.0f}%</td></tr>" for d in sorted(days, reverse=True)[:60])
                   + "</table></details>")
    out.append(_signal_book(cfg, mode))
    decisions = [x for x in events if x.get("kind") == "decision"][-25:][::-1]
    if decisions:
        rows = "".join(f"<div class=row><div class=t>{_kst(x['ts'])}</div><div><span class='tag {'buy' if x.get('action') == 'BUY' else 'sell' if x.get('action') in ('SELL', 'DISAGREE') else ''}'>"
                       f"{ACTION.get(x.get('action', ''), e(str(x.get('action', ''))))}</span> <span class=a>{e(str(x.get('reason', '')))}</span></div></div>" for x in decisions)
        out.append(f"<details><summary>AI 판단 기록</summary><div class=feed>{rows}</div></details>")
    system = [x for x in events if x.get("kind") in ("ordertest", "error")][-6:][::-1]
    if system or mode == "live":
        rows = f"<div class=row><div class=t>호가 기록</div><div class=a>{e(webdata.book_summary(cfg_paper()))}</div></div>" + "".join(f"<div class=row><div class=t>{_kst(x['ts'], '%m-%d %H:%M')}</div><div class=a>"
                       f"{'주문 테스트 ' + ('통과' if x.get('ok') else '실패') if x['kind'] == 'ordertest' else '오류'} · {e(str(x.get('detail', ''))[:160])}</div></div>" for x in system)
        out.append(f"<details><summary>시스템 기록</summary><div class=feed>{rows}</div></details>")
    if mode != "paper" and not (tests and not tests[-1].get("ok")):
        out.append(f"<details><summary>설정 · 주문 테스트</summary>{_test_status(cfg, mode, events, live)}</details>")
    else:
        out.append(f"<details><summary>설정</summary><div class=note>세션 {e(', '.join(market_hours.LABEL.get(x, x) for x in cfg.sessions))} · "
                   f"정규장 밖 전략 {e({'box': '시간외 고정 박스', 'always': '항상 매매', 'ai': 'Claude 판단', 'orb': '없음'}.get(cfg.ext_strategy, '없음'))} · 코드 {e(_code_version())}</div></details>")
    out.append("</section>")
    if not state and not events:
        out.append("<div class='card note' style='margin-top:14px'>아직 기록이 없습니다. 이 모드로 장이 열린 적이 없습니다.</div>")
    out.append(f"<footer>{now:%m-%d %H:%M} · 환율 {fx:,.0f}원 · 수수료 편도 {cfg.fee_pct}%</footer></main>"
               f"{_appv()}<script>{CHART_CORE}</script><script>{CHART_JS}</script>")
    return "".join(out)


def _short_reason(r: str) -> str:
    r = str(r or "")
    for k, v in (("장 마감 전 강제 청산", "마감 정리"), ("손절", "손절"), ("익절", "익절"), ("추적", "추적 청산"), ("반대 방향", "방향 전환"),
                 ("항상 매매", "시간 정리"), ("영역", "노이즈 이탈")):
        if k in r:
            return v if k != "손절" and k != "익절" else r.split("(")[0].strip()[:14]
    return r[:16]


def _strategy_text(cfg) -> str:
    e = html.escape
    parts = [f"<b>돌파</b> 개장 {cfg.orb_minutes}분 범위를 뚫으면 그 방향(엔비디아·SOXX 동조) · 개장 {cfg.orb_window_min}분까지 · 하루 {cfg.orb_max_trades}회 · "
             + ("손절 범위 중간 · " if cfg.orb_stop_mode == "mid" else f"손절 {cfg.orb_stop_pct}% · ") + f"익절 {cfg.orb_take_pct:g}%"
             + (f" · 분할매수 {cfg.scale_in_frac:g}→+{cfg.scale_in_add_pct:g}%" if cfg.scale_in_frac < 1 else "")]
    if cfg.box:
        parts.append(f"<b>박스권</b> 범위 폭 {cfg.box_min_width:g}% 이상, 경계 근처 반등 · " + (f"하루 {cfg.box_max}회" if cfg.box_max else "횟수 제한 없음"))
    if cfg.noise:
        parts.append(f"<b>노이즈</b> 30분마다 {cfg.noise_lookback}일 평균 움직임 밖이면 그 방향")
    if cfg.vol_filter_min:
        parts.append(f"<b>필터</b> 5일 평균 변동폭 {cfg.vol_filter_min:g}% 미만이면 쉼")
    if cfg.risk_per_trade_pct:
        parts.append(f"<b>수량</b> 손절 시 자본 {cfg.risk_per_trade_pct:g}%")
    ext = {"box": "시간외 고정 박스", "always": f"항상 매매 {cfg.fixed_qty or ''}주", "ai": "Claude 판단"}.get(cfg.ext_strategy)
    if ext and len(cfg.sessions) > 1:
        parts.append(f"<b>정규장 밖</b> {e(ext)}")
    return "<br>".join(parts)


def ext_card(adv: dict, cfg) -> str:
    """시간외 탭의 '지금 판단' 카드 (10초마다 /data 로 다시 받아 바꿔 끼운다)."""
    e = html.escape
    x, st, bull, bear = adv["x"], adv.get("stats"), cfg.bull, cfg.bear
    usd = lambda v: f"${v:,.2f}"   # noqa: E731
    sess, out = adv.get("session"), []
    if not sess:
        nxt = adv.get("next")
        when = ""
        if nxt:
            o = nxt[1].astimezone(KST)
            when = f"다음 {extbox.SLABEL[nxt[0]]}: 한국시간 {'월화수목금토일'[o.weekday()]}요일 {o:%H:%M}"
        out.append(f"<div class=big2>지금은 시간외 거래 시간이 아닙니다</div><div class=sub>{e(when)}</div>")
        show = nxt[0] if nxt else "pre"
    else:
        show = sess
        head = f"{extbox.SLABEL[sess]} · 한국시간 {adv['close'].astimezone(KST):%H:%M} 종료"
        if adv.get("stale"):
            out.append(f"<div class=sub>{e(head)}</div><div class=big2>시세가 {adv['age_min']:.0f}분째 멈춰 있습니다</div>"
                       "<div class=sub>거래가 없거나 시세를 받지 못하고 있어 판단하지 않습니다"
                       f"{' · 마지막 ' + usd(adv['last']) if adv.get('last') else ''}</div>")
        elif "zone" not in adv:
            brk = adv.get("last_break")
            why = (f"{datetime.fromtimestamp(brk['ts'], KST):%H:%M} 에 박스({usd(brk['lo'])}~{usd(brk['hi'])})를 "
                   f"{'위' if brk['dir'] == 'up' else '아래'}로 뚫었습니다. 가격이 다시 자리 잡으면 새 박스가 생깁니다." if brk else
                   "위·아래 경계에 각각 2번 이상 닿으며 옆으로 움직이는 구간(45분~3시간)을 찾는 중입니다.")
            out.append(f"<div class=sub>{e(head)}</div><div class=big2>박스 없음 · 기다리기</div>"
                       f"<div class=sub>{e(why)}{' · 현재 ' + usd(adv['last']) if adv.get('last') else ''}</div>")
        else:
            out.append(_ext_box_part(adv, cfg, head))
    # ── 참고: ±폭 확률 (접어 둠)
    ref = []
    if sess and "zone" in adv and not adv.get("stale"):
        b = adv.get("b")
        if b and b["up"] + b["dn"]:
            res = b["up"] + b["dn"]
            pu = b["up"] / res * 100
            half = lambda h: f"{h[0] / sum(h) * 100:.0f}% ({sum(h)}번)" if sum(h) else "사례 없음"   # noqa: E731
            ref.append(f"<div class=plab><span class=tu>▲ +{x:g}% 먼저 {pu:.0f}%</span><span class=td>{100 - pu:.0f}% -{x:g}% 먼저 ▼</span></div>"
                       f"<div class=pbar role=img aria-label='위로 먼저 {pu:.0f}%'><i class=u style='width:{pu:.1f}%'></i><i class=d style='width:{100 - pu:.1f}%'></i></div>"
                       f"<div class=note>과거 {st['days']}일 {extbox.SLABEL[sess]}에서 {e(bull)} 가격이 이 위치에 들어온 {b['n']}번: "
                       f"+{x:g}% 에 먼저 닿음 {b['up']}번, -{x:g}% 에 먼저 닿음 {b['dn']}번, 2시간 안에 둘 다 안 닿음 {b['none']}번. "
                       f"위로 먼저 간 비율: 앞 기간 {half(b['old'])} · 뒤 기간 {half(b['new'])} · {e(adv.get('why', ''))}</div>")
            be = 50 + st["cost"] / (2 * x) * 100
            ref.append(f"<div class=note>±{x:g}% 로 사고팔아 이익이 나려면 맞힐 확률이 {be:.0f}% 를 넘어야 합니다 (수수료·호가 차이 왕복 약 {st['cost']:.1f}%).</div>")
    by = ((st or {}).get("by") or {}).get(show)
    if by:
        ref.append(f"<h3>{extbox.SLABEL[show]} 위치별 (±{x:g}%) · 오른쪽 두 칸은 그 종목을 샀다면 수수료 뺀 1회 평균</h3><table>"
                   f"<tr><th>위치</th><th class=r>▲ 먼저</th><th class=r>사례</th><th class=r>{e(bull)}</th><th class=r>{e(bear)}</th></tr>")
        for z in extbox.ZONES:
            b = by.get(z)
            res = (b["up"] + b["dn"]) if b else 0
            if not res:
                continue
            cur = sess == show and adv.get("zone") == z
            ref.append(f"<tr{' class=cur' if cur else ''}><td>{'● ' if cur else ''}{extbox.ZSHORT[z]}</td>"
                       f"<td class=r>{b['up'] / res * 100:.0f}%</td><td class=r>{res}</td>"
                       f"<td class=r>{b['ev_up']:+.1f}%</td><td class=r>{b['ev_dn']:+.1f}%</td></tr>")
        ref.append("</table>")
    xs = "".join(f"<button data-x='{v:g}'{' class=on' if v == x else ''}>±{v:g}%</button>" for v in extbox.X_CHOICES)
    out.append(f"<details id=ref><summary>참고: 위·아래 어느 쪽에 먼저 닿았나 (±폭 확률)</summary>"
               f"<div class=seg style='margin-top:10px'><span class=mutt>폭</span>{xs}</div>{''.join(ref)}</details>")
    if st:
        out.append(f"<div class=note>과거 자료 {st['since']} ~ {st['until']} (야후 5분봉, 6시간마다 갱신) · 앞·뒤 기간은 {st['split']} 기준 · "
                   f"사례는 그 위치에 새로 들어온 순간만 셈 · {e(bear)} 는 {e(bull)} 반대 방향으로 같은 비율 움직인다고 보고 계산 · "
                   f"수수료 편도 {cfg.fee_pct}% + 호가 차이 편도 {extbox.SLIP_PCT}% 가정</div>")
    elif show == "day":
        out.append("<div class=note>주간거래는 야후에 과거 시세가 없어, 서버가 주간거래 1분봉을 직접 모으는 중입니다. "
                   "며칠 쌓이면 과거 결과가 표시됩니다. 그 전까지는 박스와 권장가만 참고하세요.</div>")
    else:
        out.append("<div class=note>과거 자료를 아직 받지 못했습니다. 서버가 야후 금융에서 받는 중이며, 받으면 과거 결과가 표시됩니다.</div>")
    return "".join(out)


def _ext_box_part(adv: dict, cfg, head: str) -> str:
    """박스 매매 권장: SOXL 이 박스 하단이면 SOXL, 상단이면 SOXS. 매수·매도 목표·손절가."""
    e = html.escape
    bull, bear = cfg.bull, cfg.bear
    usd = lambda v: f"${v:,.2f}"   # noqa: E731
    z, rec, last = adv["zone"], adv.get("rec"), adv["last"]
    hi, lo = adv["hi"], adv["lo"]
    sig_s = hi - extbox.ZONE * (hi - lo)
    lvb, lvs = adv["bull_lv"], adv.get("bear_lv")
    if rec == "bull":
        title, vc = f"{bull} 매수 권장", "vu"
    elif rec == "bear":
        title, vc = f"{bear} 매수 권장", "vd"
    elif z == "mid":
        title, vc = "기다리기 (박스 가운데)", ""
    else:
        title, vc = "쉬기 (박스를 벗어남, 새 박스를 기다림)", ""
    out = [f"<div class=sub>{e(head)}</div><div class='big2 {'tu' if vc == 'vu' else 'td' if vc == 'vd' else ''}'>{e(title)}</div>"
           f"<div class=sub>{e(bull)} {usd(last)} · {extbox.ZLABEL[z]} · 박스 {usd(lo)} ~ {usd(hi)} (폭 {adv['width']:.1f}%, "
           f"{datetime.fromtimestamp(adv['box_start'], KST):%H:%M} 부터)</div>"]
    rows = []

    def row(sym, lv, px, strong):
        base = min(px, lv["buy_max"])                     # 아직 매수가 위에 있으면 매수가 기준으로 %
        g, l_ = (lv["target"] / base - 1) * 100, (lv["stop"] / base - 1) * 100
        nm = f"<b>{e(sym)}</b>" if strong else e(sym)
        rows.append(f"<tr><td>{nm}<br><small class=mutt>지금 {usd(px)}</small></td><td class=r>{usd(lv['buy_max'])} 이하</td>"
                    f"<td class='r tu'>{usd(lv['target'])}<br><small>{g:+.1f}%</small></td>"
                    f"<td class='r td'>{usd(lv['stop'])}<br><small>{l_:+.1f}%</small></td></tr>")
    if rec == "bull":
        row(bull, lvb, last, True)
    elif rec == "bear" and lvs:
        row(bear, lvs, adv["bear_last"], True)
    elif z == "mid":
        row(bull, lvb, last, False)
        if lvs and adv.get("bear_last"):
            row(bear, lvs, adv["bear_last"], False)
    if rows:
        out.append("<table class=plan><tr><th>종목</th><th class=r>매수가</th><th class=r>매도 목표</th><th class=r>손절</th></tr>"
                   + "".join(rows) + "</table>")
    if z == "mid":
        out.append(f"<div class=note>{e(bull)} 가 <b>{usd(lvb['buy_max'])} 이하</b>로 내려오면 {e(bull)} 매수, "
                   f"<b>{usd(sig_s)} 이상</b>으로 오르면 {e(bear)} 매수 차례입니다.</div>")
    elif z in ("above", "below"):
        out.append(f"<div class=note>{e(bull)} 가 박스 {'위' if z == 'above' else '아래'}로 나가 박스 매매를 쉽니다. "
                   "종가가 2봉 연속 박스 밖에 머물면 박스를 지우고, 가격이 다시 옆으로 움직이면 새 박스를 그립니다.</div>")
    bk = adv.get("book") or {}
    if bk:
        parts = []
        for sym_, (bid, ask) in bk.items():
            sp = (ask / bid - 1) * 100
            parts.append(f"{e(sym_)} 매수호가 {usd(bid)} / 매도호가 {usd(ask)} (차이 {sp:.2f}%)")
        worst = max((a / b - 1) * 100 for b, a in bk.values())
        out.append(f"<div class='note{' warnt' if worst > 0.3 else ''}'>지금 호가: {' · '.join(parts)}. "
                   f"사고팔면 수수료 {2 * cfg.fee_pct:.1f}% + 호가 차이만큼 듭니다 — 시장가 말고 위 매수가로 지정가 주문하세요.</div>")
    if adv.get("rec_thin"):
        out.append(f"<div class='note warnt'>박스 폭이 좁아 목표까지 {adv['rec_gain']:+.1f}% 뿐이라, 수수료·호가 차이(왕복 약 0.7%)를 빼면 남는 게 거의 없습니다.</div>")
    bb = adv.get("bbox") or {}
    shown = ["bottom"] if rec == "bull" else ["top"] if rec == "bear" else ["bottom", "top"] if z == "mid" else []
    for k in shown:
        b = bb.get(k)
        if not b:
            continue
        who = bull if k == "bottom" else bear
        oldnew = " · ".join(f"{n_} {v:+.2f}%" for n_, v in (("앞 기간", b["old"]), ("뒤 기간", b["new"])) if v is not None)
        out.append(f"<div class='note{' warnt' if b['avg'] < 0 else ''}'>과거 {adv['stats']['days'] if adv.get('stats') else '?'}일 "
                   f"{extbox.SLABEL[adv['session']]}에 이렇게 {e(who)} 매수했다면 {b['n']}번: 목표 도달 {b['win'] / b['n'] * 100:.0f}% · "
                   f"손절 {b['loss'] / b['n'] * 100:.0f}% · 2시간 안에 둘 다 안 닿음 {b['none'] / b['n'] * 100:.0f}% · "
                   f"1회 평균 {b['avg']:+.2f}% (수수료·호가 차이 뺀 값; {oldnew})</div>")
    if any(bb.get(k) and bb[k]["avg"] < 0 for k in shown):
        out.append("<div class='note warnt'>시간외에서는 경계를 뚫고 계속 가는 경우가 많아, 지금까지 이 박스 매매는 평균적으로 손해였습니다. 금액을 작게 하세요.</div>")
    return "".join(out)


EXT_JS = r"""
(()=>{let x='1';try{x=localStorage.getItem('extx')||'1'}catch(e){}
window.chartQ='&x='+x;
window.onChart=D=>{if(!D||D.advice_html==null)return;const c=document.getElementById('adv'),o=c.querySelector('#ref');const open=o&&o.open;c.innerHTML=D.advice_html;const n=c.querySelector('#ref');if(n&&open)n.open=true};
document.addEventListener('click',ev=>{const b=ev.target.closest('button[data-x]');if(!b)return;x=b.dataset.x;window.chartQ='&x='+x;try{localStorage.setItem('extx',x)}catch(e){}if(window.chartReload)window.chartReload()})})();
"""


# 시간외 방법 비교 (research/README.md, 2026-11-24 기준). 수수료 편도 0.25% + 호가 차이 포함한 1회 평균.
EXT_RESEARCH = (
    "<h2>시간외 방법 비교 (연구 결과)</h2><section class=card>"
    "<div class=big2 style='font-size:19px'>결론: 시간외에서 꾸준히 이익 난 방법은 없었습니다</div>"
    "<div class=note>최근 60일(5분봉)에서 고른 방법을 지난 2년(1시간봉, 약 490일)에 다시 돌려 반기마다 확인했습니다. "
    "60일에서 좋아 보인 것들은 모두 2026년 하반기에만 이익이었고, 그 전 4개 반기는 손해였습니다.</div>"
    "<table><tr><th>방법</th><th class=r>최근 60일</th><th class=r>2년</th></tr>"
    "<tr><td>박스 아래 SOXL · 위 SOXS (이 탭의 권장)</td><td class=r>-0.5~-0.8%</td><td class=r>-</td></tr>"
    "<tr><td>박스 돌파 따라가기</td><td class=r>-0.6% 이하</td><td class=r>-</td></tr>"
    "<tr><td>프리 20:00(한국) 갭 따라가기 → 23:25</td><td class=r>+0.2~0.3%</td><td class=r>-0.0~-0.2%</td></tr>"
    "<tr><td>프리 초반 흐름 따라가기 → 23:30</td><td class=r>+0.4%</td><td class=r>-0.2~-0.5%</td></tr>"
    "<tr><td>정규장 4% 넘게 간 날 애프터에 따라 사서 다음 날 아침 청산</td><td class=r>+0.5~1.7%</td><td class=r>-0.3~-0.5%</td></tr>"
    "<tr><td>프리 갭 보고 정규장 개장에 따라가기 / 되돌림</td><td class=r>-</td><td class=r>-0.1~-1.0%</td></tr>"
    "</table><div class=note>숫자는 1회 평균 손익(수수료·호가 차이 뺀 값). 시간외 움직임은 수수료(왕복 0.5%)와 호가 차이를 넘을 만큼 한쪽으로 꾸준하지 않습니다.<br>"
    "<b>권장</b>: 시간외에 직접 하신다면 위 박스 권장가로 <b>지정가</b> 주문, <b>소액</b>으로만. "
    "큰 금액은 근거가 있는 정규장(한국시간 23:30~) 개장 범위 돌파·박스권 자동매매에 두세요.</div></section>")


AI_CSS = """
.acct2 .tot{font-size:30px;font-weight:800;letter-spacing:-.02em;font-variant-numeric:tabular-nums;line-height:1.2}
.acct2 .row2{display:flex;gap:14px;flex-wrap:wrap;margin-top:6px;font-size:13.5px;color:var(--mut);font-variant-numeric:tabular-nums}.acct2 .row2 b:not(.up):not(.dn){color:var(--fg)}
.hold{padding:14px 16px}.hold+.hold{margin-top:8px}
.hold .top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.hold .sym{font-size:18px;font-weight:800}.hold .th{font-size:12.5px;color:var(--mut)}
.hold .pl{text-align:right;font-variant-numeric:tabular-nums}.hold .pl b{font-size:20px}.hold .pl div{font-size:12.5px}
.hold .px{font-size:13.5px;margin-top:4px;font-variant-numeric:tabular-nums;color:var(--mut)}.hold .px b{color:var(--fg)}
.bar{position:relative;height:6px;border-radius:3px;background:linear-gradient(90deg,color-mix(in srgb,var(--dn) 35%,transparent),var(--track) 45%,var(--track) 55%,color-mix(in srgb,var(--up) 35%,transparent));margin:14px 0 4px}
.bar i{position:absolute;top:-5px;width:3px;height:16px;border-radius:2px;background:var(--fg)}.bar u{position:absolute;top:-3px;width:2px;height:12px;background:var(--mut);text-decoration:none}
.bar-l{display:flex;justify-content:space-between;font-size:12px;color:var(--mut);font-variant-numeric:tabular-nums}
.lst{padding:4px 16px}.lst .it{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:11px 0;border-top:1px solid var(--line);font-variant-numeric:tabular-nums}
.lst .it:first-child{border-top:0}.lst .l{min-width:0}.lst .l b{font-size:15px}.lst .s{font-size:12.5px;color:var(--mut)}.lst .r{text-align:right;white-space:nowrap}
.bd{display:inline-block;font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:999px;background:var(--track);color:var(--mut)}
.bd.buy{background:color-mix(in srgb,var(--up) 14%,transparent);color:var(--up)}.bd.wait{background:color-mix(in srgb,var(--warn) 16%,transparent);color:var(--warn)}
.bd.win{background:color-mix(in srgb,var(--up) 14%,transparent);color:var(--up)}.bd.loss{background:color-mix(in srgb,var(--dn) 14%,transparent);color:var(--dn)}
.score{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;text-align:center}.score .k{font-size:11.5px;color:var(--mut)}.score .v{font-size:18px;font-weight:800;font-variant-numeric:tabular-nums}
details.more>summary{list-style:none;cursor:pointer;font-size:13px;color:var(--mut);margin:18px 2px 8px}details.more>summary::-webkit-details-marker{display:none}
.th2{font-size:12.5px;color:var(--mut);margin-top:2px;white-space:normal}
.acct2 .cap{font-size:13.5px;color:var(--mut);font-weight:600;margin-bottom:2px;display:flex;justify-content:space-between}.acct2 .at{font-weight:500;font-size:12px}.acct2 .chg{font-size:15px;font-weight:700;margin-top:2px;font-variant-numeric:tabular-nums}
.acct2 .row2{margin-top:12px;padding-top:10px;border-top:1px solid var(--line)}
.tl{padding:2px 16px}.tl .it{display:flex;align-items:center;gap:12px;padding:13px 0;border-top:1px solid var(--line);font-variant-numeric:tabular-nums}
.tl .it:first-child{border-top:0}.tl .nm{flex:1;min-width:0}.tl .n{font-size:15.5px;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tl .s{font-size:13px;color:var(--mut);margin-top:1px}.tl .s.up{color:var(--up)}.tl .s.dn{color:var(--dn)}.tl .r{text-align:right;white-space:nowrap}
.tl .v{font-size:15.5px;font-weight:700}.tl .ai{font-size:12px;color:var(--mut);margin-top:4px;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.tl .ai .bd{padding:1px 6px;font-size:10.5px;margin-right:3px}
.lg{flex:none;width:40px;height:40px;border-radius:50%;display:grid;place-items:center;font-size:11px;font-weight:800;letter-spacing:-.02em;color:#fff;background:hsl(var(--h) 52% 46%)}
.tl .hr{border-top:1px solid var(--line);padding:13px 0}.tl .hr:first-child{border-top:0}.tl .hr .it{border:0;padding:0}
.tl .px2{margin:6px 0 0 52px;font-size:13px;color:var(--mut);font-variant-numeric:tabular-nums}.tl .px2 b{color:var(--fg);font-weight:650}.tl .px2 b.up{color:var(--up)}.tl .px2 b.dn{color:var(--dn)}
.plan2{padding-top:24px}.tl .plan2{margin:10px 0 0 52px}.bar2{position:relative;height:8px;border-radius:4px;background:var(--track)}
.bar2 .zl,.bar2 .zg{position:absolute;top:0;height:8px}.bar2 .zl{left:0;border-radius:4px 0 0 4px;background:color-mix(in srgb,var(--dn) 20%,transparent)}
.bar2 .zg{border-radius:0 4px 4px 0;background:color-mix(in srgb,var(--up) 20%,transparent)}
.lbl2{font-size:11.5px;color:var(--mut);margin-top:3px;font-variant-numeric:tabular-nums}.lbl2 .up{color:var(--up)}.lbl2 .dn{color:var(--dn)}
.bar2 u{position:absolute;top:-4px;width:2px;height:16px;margin-left:-1px;background:var(--mut);text-decoration:none}
.bar2 i{position:absolute;top:-6px;width:20px;height:20px;margin-left:-10px;border-radius:50%;background:color-mix(in srgb,currentColor 50%,#fff);
border:3px solid var(--card);box-shadow:0 0 0 1.5px color-mix(in srgb,currentColor 55%,transparent),0 2px 6px color-mix(in srgb,currentColor 25%,transparent);z-index:2}
.bar2 i.up,.bar2 .nowt.up{color:var(--up)}.bar2 i.dn,.bar2 .nowt.dn{color:var(--dn)}.bar2 i.ok,.bar2 .nowt.ok{color:var(--ok)}.bar2 i.wt,.bar2 .nowt.wt{color:var(--warn)}
.bar2 .zb{position:absolute;top:0;height:8px;left:0;border-radius:4px 0 0 4px;background:color-mix(in srgb,var(--ok) 24%,transparent)}
.bar2 .nowt{position:absolute;bottom:16px;transform:translateX(-50%);padding:2px 8px;border-radius:10px;font-size:12px;font-weight:750;line-height:1.35;
white-space:nowrap;font-variant-numeric:tabular-nums;background:color-mix(in srgb,currentColor 13%,var(--card));
border:1px solid color-mix(in srgb,currentColor 28%,transparent);box-shadow:0 1px 4px color-mix(in srgb,currentColor 14%,transparent);z-index:3}
.tl .lbl{display:flex;justify-content:space-between;flex-wrap:wrap;gap:2px 8px;margin-top:6px;font-size:12px;color:var(--mut);font-variant-numeric:tabular-nums}
.tl .lbl>span{white-space:nowrap}.tl .lbl>span:last-child{margin-left:auto}
h2 .h2r{margin-left:auto;font-weight:600;color:var(--fg);font-variant-numeric:tabular-nums;letter-spacing:0;white-space:nowrap}
.acct2 .brk{margin-top:12px;border-top:1px solid var(--line)}
.acct2 .br{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:10px;align-items:baseline;padding:9px 0;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
.acct2 .br .k{font-size:14px;font-weight:600;white-space:nowrap}.acct2 .br .m{font-size:12.5px;color:var(--mut);text-align:right;overflow-wrap:anywhere}
.acct2 .br b{font-size:15px;white-space:nowrap}
.tl .lbl .up{color:var(--up)}.tl .lbl .dn{color:var(--dn)}.tl .lbl .bd{padding:1px 6px;font-size:10.5px;margin-right:4px;color:var(--up)}
.tl .legend{font-size:12px;color:var(--mut);line-height:1.5;padding:10px 0 12px;border-top:1px solid var(--line)}
"""

def _logo(sym: str) -> str:
    """종목 로고 대신 색 동그라미 + 앞 글자 (종목마다 같은 색)."""
    h = sum(ord(c) * (i + 7) for i, c in enumerate(sym)) % 360
    return f"<span class=lg style='--h:{h}'>{html.escape(sym[:4])}</span>"


FIRST = {"목표 도달": ("win", "목표 ✓"), "손절": ("loss", "손절"), "보유 기간 끝": ("", "기간 끝"), "추적 매도": ("win", "추적 매도")}


REFRESH_JS = """<script>(()=>{const u=new URL(location.href);u.searchParams.set('wait','1');
fetch(u,{cache:'no-store'}).then(r=>r.ok?r.text():null).then(t=>{if(!t)return;const m=new DOMParser().parseFromString(t,'text/html').querySelector('main');
if(m)document.querySelector('main').replaceWith(m)}).catch(()=>{})})()</script>"""


def render_ai(cfg, token: str, now: datetime | None = None, view: str = "home", refresh: bool = False) -> str:
    """메인 화면: 계좌 · 보유(산 값 → 지금 → 목표·손절) · 주문 중 · 판 것 · 최근 추천 · 추천 성적 · 장기 후보. 설명 글은 최소."""
    from . import discover
    e = html.escape
    now = now or datetime.now(KST)
    folder = os.path.join(cfg.data_dir, "discover")
    lc = config.load("live")
    fx = lc.usdkrw
    cls = lambda v: "up" if (v or 0) > 0 else "dn" if (v or 0) < 0 else "mut"
    won = lambda v: f"{v:+,.0f}원"
    out, pk = [], []                                  # out = 내 현황, pk = AI 추천

    # 실계좌 AI 장부
    lb = None
    if getattr(lc, "discover_live_krw", 0) > 0:
        frac, mx = discover.live_sizing(lc)
        lb = discover.Book(os.path.join(lc.data_dir, "discover_live"), fx, lc.discover_live_krw, frac, mx)
    st = lb.s if lb else {"positions": {}, "orders": [], "prices": {}}
    prices = st.get("prices", {})
    trades = []
    if lb:
        try:
            with open(lb.p("trades.jsonl"), encoding="utf-8") as f:
                trades = [json.loads(x) for x in f if x.strip()]
        except FileNotFoundError:
            pass
    sells = sold_rows(trades)
    open_pl = sum((prices.get(s_, p["entry"]) - p["entry"]) * p["qty"] for s_, p in st["positions"].items())
    real_pl = sum((t["price"] - t["entry"]) * t["qty"] for t in sells)

    # 계좌 (토스처럼: 주식 평가금액 크게 → 전체 손익 → 종목 목록)
    cache = webdata._acct_cache.get("live") or {}
    acct = cache.get("summary") or {}
    fx2 = acct.get("usd_rate") or fx
    holds = list(cache.get("holdings") or [])
    if not holds:                                     # 잔고를 아직 못 받았으면 AI 장부로
        holds = [{"symbol": s_, "name": "", "qty": p["qty"], "avg": p["entry"], "last": prices.get(s_, p["entry"]),
                  "value": prices.get(s_, p["entry"]) * p["qty"], "pnl": (prices.get(s_, p["entry"]) - p["entry"]) * p["qty"]}
                 for s_, p in st["positions"].items()]
    hv = lambda h: h.get("value") or (h.get("last") or h.get("avg") or 0) * h["qty"]   # noqa: E731
    val = sum(hv(h) for h in holds) * fx2
    pnl = sum(h.get("pnl") or 0 for h in holds) * fx2
    base = val - pnl
    # 국내 쪽 (보유·주문·판 것)을 먼저 만들어 두고 미국 다음 자리에 끼움 (12/17 사용자: 체계적으로 — 계좌 → 미국 → 국내 → 주문 → 매매)
    kr = {}
    if view == "me":
        try:
            kr = render_kr(cfg, lc, "me", parts=True, cache=cache) or {}
        except Exception as ex:                       # 국내 쪽 오류가 있어도 화면 전체는 보이게
            log.warning("국내 화면 오류: %s", ex)
    from .home import account_total
    A = account_total(cache, fx)
    at = cache.get("at")
    usd_stock = sum(hv(h) for h in holds)
    if A["total"]:
        cash_note = " · ".join(x for x in (f"${acct['usd_cash']:,.0f}" if acct.get("usd_cash") is not None else "",
                                           f"{acct['cash_krw'] / 1e4:,.0f}만원" if acct.get("cash_krw") is not None else "") if x)
        brk = [("미국 주식", f"${usd_stock:,.2f}", A["us"]), ("국내 주식", "", A["kr"]), ("현금", cash_note, A["cash"])]
        rows_ = "".join(f"<div class=br><span class=k>{k}</span><span class=m>{m}</span><b>{v:,.0f}원</b></div>" for k, m, v in brk)
        rl = real_pl * fx2 + (kr.get("realized") or 0)
        pbase = A["us"] + A["kr"] - A["pnl"]
        out.append("<section class='card acct2'><div class=cap>내 계좌 · 총자산"
                   + (f"<span class=at>{datetime.fromtimestamp(at, KST):%H:%M:%S} 잔고</span>" if at and not cache.get("error") else "")
                   + "</div>"
                   + f"<div class=tot>{A['total']:,.0f}원</div>"
                   + (f"<div class='chg {cls(A['pnl'])}'>보유 주식 평가손익 {won(A['pnl'])} ({A['pnl'] / pbase * 100:+.1f}%)</div>" if pbase > 0 else "")
                   + f"<div class=brk>{rows_}</div>"
                   + f"<div class=row2><span>환율 <b>{fx2:,.0f}원</b></span>"
                   + (f"<span>AI 실현 손익 <b class={cls(rl)}>{won(rl)}</b></span>" if sells or kr.get("realized") else "")
                   + "</div></section>")
    else:
        out.append("<section class='card acct2'><div class=cap>내 계좌</div><div class=note>증권사 잔고를 불러오는 중… (30초마다 갱신)</div></section>")

    # 보유: 종목마다 (왼쪽 이름·수량, 오른쪽 평가금액·손익) + 산 값 → 지금. AI 가 관리하는 종목은 손절(익절)선·목표를 막대와 함께
    usd = lambda v: f"${v:,.2f}"                      # noqa: E731
    rows = []

    def hold_row(h):
        s_, p = h["symbol"], st["positions"].get(h["symbol"])
        v, pl = hv(h) * fx2, (h.get("pnl") or 0) * fx2
        avg, cur = h.get("avg") or (p or {}).get("entry"), h.get("last") or prices.get(s_)
        r = h.get("pnl_pct")
        if r is None:
            r = (cur / avg - 1) * 100 if avg and cur else 0.0
        px = (f"<div class=px2>산 값 <b>{usd(avg)}</b> → 지금 <b class={cls(r)}>{usd(cur)}</b></div>" if avg and cur else "")
        plan = ""
        if p and cur:
            plan = plan_bar(p["stop"], p["target"], avg or p["entry"], cur, usd)
            rv = (p.get("reviews") or [])[-1:]
            if rv:
                act = {"hold": "계속 보유", "sell_half": "절반 매도", "sell_all": "전부 매도"}.get(rv[0]["action"], rv[0]["action"])
                plan += (f"<div class=s style='margin-top:4px'>{datetime.fromisoformat(rv[0]['ts']).astimezone(KST):%m-%d %H:%M} "
                         f"목표 도달 → AI: <b>{e(act)}</b> · {e(rv[0]['reason'][:120])}</div>")
        return (f"<div class=hr><div class=it>{_logo(s_)}<div class=nm><div class=n>{e(h.get('name') or s_)}</div>"
                f"<div class=s>{h['qty']:,}주 · {e(s_)}{'' if p else ' · 직접'}</div></div>"
                f"<div class=r><div class=v>{usd(hv(h))}</div><div class='s {cls(pl)}'>{'+' if pl >= 0 else '-'}${abs(h.get('pnl') or 0):,.2f} ({r:+.1f}%)</div>"
                f"<div class=s>{v:,.0f}원</div></div></div>"
                f"{px}{plan}</div>")
    for h in sorted(holds, key=lambda h: -hv(h)):
        try:
            rows.append(hold_row(h))
        except Exception as ex:                       # 한 종목 자료가 이상해도 화면 전체는 보이게
            log.warning("보유 줄 오류 %s: %s", h.get("symbol"), ex)
            rows.append(f"<div class=hr><div class=it>{_logo(str(h.get('symbol', '?')))}<div class=nm><div class=n>{e(str(h.get('symbol', '?')))}</div>"
                        f"<div class=s>{e(str(h.get('qty', '')))}주</div></div></div></div>")
    note = ("<div class=legend style='border:0;padding-bottom:0'>AI 종목은 손절선 아래로 내려가면 팔아요. 값이 오르면 손절선도 따라 올라가고, 산 값 위로 올라오면 "
            "익절선이 돼요 (닿으면 이익 확정). 목표에 닿으면 AI 가 그때 뉴스·흐름을 보고 계속 보유 · 절반 매도 · 전부 매도를 정하고, "
            "들고 가면 다음 목표를 다시 정해요 (손절선은 최소 본전으로 올림).</div>"
            if any(h["symbol"] in st["positions"] for h in holds) else "")
    out.append(f"<h2>미국 주식 {len(rows)}<span class=h2r>${usd_stock:,.2f} · {usd_stock * fx2:,.0f}원</span></h2><section class='card tl'>"
               + ("".join(rows) or "<div class=it><span class=s>없음</span></div>") + "</section>")
    if kr.get("hold"):
        out.append(kr["hold"])
    legend = note

    # 주문 중 (+ 증권사에 들어갔는데 체결 확인이 안 된 주문)
    unsure = [x for x in st.get("sent", []) if x.get("res") == "uncertain"]
    held_now = {h["symbol"]: h for h in holds}
    liq = [] if discover.liquidate_state(lc).get("done") == getattr(lc, "liquidate_id", "") else \
        [held_now[x] for x in discover.liquidate_syms(lc) if x in held_now]
    if st["orders"] or unsure or liq:
        items = "".join(f"<div class=hr><div class=it>{_logo(o['symbol'])}<div class=nm><div class=n>{e(o['symbol'])}</div>"
                        + (f"<div class=s style='color:var(--warn)'>{e(o['err'])}</div>" if o.get("err") else
                           f"<div class=s>{e(o.get('theme', ''))}</div>")
                        + f"</div><div class=r><span class='bd wait'>${o['buy_below']:.2f} 이하</span></div></div>"
                        + order_bar(o["buy_below"], prices.get(o["symbol"]), o.get("stop"), o.get("target"), usd, o.get("err", "")) + "</div>"
                        for o in st["orders"])
        items += "".join(f"<div class=it>{_logo(x['symbol'])}<div class=nm><div class=n>{e(x['symbol'])}</div>"
                         f"<div class=s>{x['qty']}주 · 체결되면 AI가 관리</div></div>"
                         f"<div class=r><span class='bd wait'>체결 확인 중</span></div></div>" for x in unsure)
        items += "".join(f"<div class=it>{_logo(h['symbol'])}<div class=nm><div class=n>{e(h['symbol'])}</div>"
                         f"<div class=s>{h['qty']:,}주 전부 · 정규장 23:35(한국)부터</div></div>"
                         f"<div class=r><span class='bd loss'>정리 매도</span></div></div>" for h in liq)
        out.append(f"<h2>주문 중 · 미국</h2><section class='card tl'>{items}</section>")
    if kr.get("orders"):
        out.append(kr["orders"])

    # 판 것
    if sells:
        items = "".join(f"<div class=it>{_logo(t['symbol'])}<div class=nm><div class=n>{e(t['symbol'])} "
                        f"<span class='bd {FIRST.get(t['why'], ('', ''))[0]}'>{FIRST.get(t['why'], ('', e(t['why'])))[1]}</span></div>"
                        f"<div class=s>{sold_when(t)}{sold_qty(t)} · ${t['entry']:.2f} → ${t['price']:.2f}</div></div>"
                        f"<div class=r><div class='v {cls(t['pnl_pct'])}'>{won((t['price'] - t['entry']) * t['qty'] * fx)}</div>"
                        f"<div class='s {cls(t['pnl_pct'])}'>{t['pnl_pct']:+.1f}%</div></div></div>"
                        for t in sells[::-1])
        out.append(f"<h2>지난 매매 · 미국 · {sold_count(sells)}</h2><section class='card tl'>{items}</section>")
    elif lb:
        out.append("<h2>지난 매매 · 미국</h2><section class='card tl'><div class=it><span class=s>아직 없음</span></div></section>")
    if kr.get("sells"):
        out.append(kr["sells"])
    if view == "me" and legend:
        out.append(f"<details class=card style='margin-top:14px;padding:12px 16px'><summary class=s>손절선·목표 막대 보는 법</summary>{legend}</details>")

    # AI 추천 탭 (12/9 사용자: 의미 없는 건 빼고, 판단·근거·% 를 맥락 있게) — 추천 성적·장기 후보는 뺌
    if view == "picks":
        from . import discover_kr
        try:
            pk.append(decision_section("미국", folder, os.path.join(lc.data_dir, "discover_live"), lb is not None,
                                       lambda v: f"${v:,.2f}", discover.next_run_kst(now.astimezone(ET)), now, ET, discover.MIN_CONF))
        except Exception as ex:
            log.warning("미국 판단 화면 오류: %s", ex)
        try:
            pk.append(decision_section("국내", os.path.join(cfg.data_dir, "discover_kr"), os.path.join(lc.data_dir, "discover_kr_live"),
                                       discover_kr.enabled(lc), lambda v: f"{v:,.0f}원", discover_kr.next_run(now), now, KST,
                                       discover.MIN_CONF))
        except Exception as ex:
            log.warning("국내 판단 화면 오류: %s", ex)
    usd, n = discover.month_cost(folder, cfg.model)
    u2, n2 = discover.month_cost(os.path.join(cfg.data_dir, "discover_kr"), cfg.model)   # 국내 추천도 합산
    usd, n = usd + u2, n + n2
    pk.append(f"<div class=note style='text-align:center;margin-top:20px'>Claude 사용료 이번 달 약 ${usd:.2f} ({usd * fx:,.0f}원) · {n}회</div>")
    view = view if view in ("picks", "log", "me") else "home"
    if view == "home":                                # 12/12 사용자: 페이지 전면 교체 → 새 첫 화면
        from . import home
        try:
            pk = [home.render_home(lc, cache, st, discover.chart, activity_log(cfg.data_dir, 30), now)]
        except Exception as ex:
            log.exception("홈 화면 오류")
            pk = [f"<section class=card>홈 화면을 만들다 오류가 났어요: {e(type(ex).__name__)}: {e(str(ex))[:200]}</section>"]
    if view == "log":
        try:
            pk = [render_log(cfg, token)]
        except Exception as ex:
            log.warning("기록 화면 오류: %s", ex)
            pk = [f"<p>기록을 읽지 못했어요: {e(str(ex))}</p>"]
    from .home import HOME_CSS
    nav = "".join(f"<a{' class=on' if v == view else ''} href='/?k={e(token)}&view={v}'>{t}</a>"
                  for v, t in (("home", "홈"), ("me", "보유"), ("picks", "AI"), ("log", "기록")))
    return ("<!doctype html><html lang=ko><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<meta name=color-scheme content='light dark'><meta http-equiv=refresh content=120><meta name=referrer content=no-referrer>"
            "<title>오토스탁</title>"
            f"<style>{CSS}{AI_CSS}{DEC_CSS}{HOME_CSS}</style><main><header class=top><span class=brand>오토<i>스탁</i></span>"
            f"<span class=when>{now:%m/%d %H:%M}</span></header>"
            + f"<nav class=tabs>{nav}</nav>" + "".join(out if view == "me" else pk) + "</main>"
            + (REFRESH_JS if refresh and view in ("me", "home") else ""))


def _tail(path: str, n: int = 400) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except FileNotFoundError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def fomc_next(now):
    """다음 FOMC 발표 시각 (한국 시간): 결정일 14:00 ET."""
    from . import discover
    for d in sorted(discover.FOMC_DAYS):
        t = datetime.fromisoformat(d + "T14:00:00").replace(tzinfo=ET).astimezone(KST)
        if t > now:
            return t
    return None


def _news_row(add, mk, r, alerts_ok):
    if r.get("kind") == "event":
        add(r["ts"], mk, "속보 사건", f"{r.get('headline', '')[:90]} → 후보 {', '.join(r.get('picks') or []) or '없음'}"
            f" · 매수 {', '.join(r.get('bought') or []) or '안 함'}"
            + "".join(f" · {k} 안 산 이유: {v}" for k, v in (r.get("skip") or {}).items()), "win" if r.get("bought") else "")
    elif r.get("kind") == "sell_event":
        add(r["ts"], mk, "악재 사건", f"{r.get('headline', '')[:90]} → 보유 매도 {', '.join(r.get('sold') or [])}", "loss")
    elif r.get("kind") == "alert" and alerts_ok and r.get("is_event"):          # 12/8 사용자: 최근 활동엔 사건인 것만
        add(r["ts"], mk, "속보 판단", f"새 제목 {r.get('n_heads', 0)}개 → "
            + (f"사건 (확신 {r.get('confidence', 0):.0%}): {r.get('headline', '')[:70]}" if r.get("is_event") else "사건 아님")
            + (f" · {r['sec']:.0f}초" if r.get("sec") is not None else ""), "mut")


def activity_log(data_dir: str, n: int = 200) -> list[dict]:
    """미국·국내의 추천·속보 판단·주문·매수·매도·막힘을 한 줄씩 시간순(최신 먼저)으로. [{t, mk, kind, text, tone}]"""
    from . import discover
    rows = []

    def add(ts, mk, kind, text, tone=""):
        try:
            t = datetime.fromisoformat(ts) if isinstance(ts, str) else datetime.fromtimestamp(ts, KST)
        except (TypeError, ValueError):
            return
        rows.append({"t": t.astimezone(KST), "mk": mk, "kind": kind, "text": text, "tone": tone})
    for mk, sub in (("미국", "discover"), ("국내", "discover_kr")):
        for r in _tail(os.path.join(data_dir, sub, "picks.jsonl"), 60):
            if r.get("error"):
                add(r["ts"], mk, "추천 실패", r["error"][:160], "loss")
                continue
            ps = r.get("picks") or []
            cost = (r.get("usage") or {}).get("usd")
            mc = discover.FAST_MIN_CONF if str(r.get("note", "")).startswith("[속보]") else discover.MIN_CONF
            go, no = [], []
            for p in ps:
                w_ = live_skip(p, mc)
                (no if w_ else go).append(f"{p['symbol']} {p.get('confidence', 0):.0%}" + (f" — {w_}" if w_ else ""))
            add(r["ts"], mk, "AI 추천", f"후보 {len(ps)}개 · 실매수 대상 {len(go)}개 (" + ", ".join(go[:5]) + ")"
                + (" · 안 삼: " + ", ".join(no[:5]) if no else "")
                + (f" · 비용 ${cost:.3f}" if cost else "") + (f" · {str(r.get('note') or '')[:80]}" if r.get("note") else ""))
    for mk_, sub_ in (("미국", "discover"), ("국내", "discover_kr")):
        alerts = 0
        for r in reversed(_tail(os.path.join(data_dir, sub_, "news.jsonl"), 400)):
            _news_row(add, mk_, r, alerts < 40)
            alerts += r.get("kind") == "alert"
    K = {"queue": ("매수 대기", "", lambda r: f"{r['symbol']} 지금 가격 근처로 사기 대기 (확신 {r.get('confidence', 0):.0%}) {r.get('why', '')[:60]}"),
         "buy": ("매수", "win", lambda r: f"{r['symbol']} {r['qty']}주 @ {r['price']:,.2f}" + (f" ({r['note']})" if r.get("note") else "")),
         "sell": ("매도", "", lambda r: f"{r['symbol']} {r['qty']}주 @ {r['price']:,.2f} · {r.get('why', '')} · {r.get('pnl_pct', 0):+.1f}%"),
         "sell_part": ("일부 매도", "", lambda r: f"{r['symbol']} {r['qty']}주 @ {r['price']:,.2f} · {r.get('why') or r.get('note') or ''}"),
         "block": ("못 삼", "loss", lambda r: f"{r['symbol']} · {r.get('why', '')}"),
         "fail": ("주문 실패", "loss", lambda r: f"{r['symbol']} {r.get('qty', '')}주 · {r.get('why', '')}"),
         "skip": ("건너뜀", "mut", lambda r: f"{r['symbol']} · {r.get('why', '')}"),
         "give_up": ("포기", "mut", lambda r: f"{r['symbol']} · 3번 실패"),
         "expire": ("기한 끝", "mut", lambda r: f"{r['symbol']} 매수 대기 취소 (기한 지남)"),
         "review": ("목표 도달", "", lambda r: f"{r['symbol']} @ {r['price']:,.2f} → AI: "
                    + {"hold": "계속 보유", "sell_half": "절반 매도", "sell_all": "전부 매도"}.get(r.get("action"), r.get("action", ""))
                    + f" · {r.get('reason', '')[:80]}"),
         "review_fail": ("판단 실패", "loss", lambda r: f"{r['symbol']} · {r.get('err', '')}"),
         "pre_review": ("장전 점검", "", lambda r: f"{r['symbol']} → AI: "
                        + {"hold": "계속 보유", "sell_half": "개장 후 절반 매도", "sell_all": "개장 후 전부 매도"}.get(r.get("action"), r.get("action", ""))
                        + f" · {r.get('reason', '')[:80]}"),
         "news_sell": ("악재 매도", "loss", lambda r: f"{r['symbol']} 전부 매도 결정 · {r.get('reason', '')[:80]}")}
    for mk, sub in (("미국", "discover_live"), ("국내", "discover_kr_live")):
        for r in _tail(os.path.join(data_dir, sub, "trades.jsonl"), 300):
            k = K.get(r.get("kind"))
            if k:
                try:
                    add(r["ts"], mk, k[0], k[2](r), k[1])
                except (KeyError, TypeError, ValueError):
                    pass
    rows.sort(key=lambda x: x["t"], reverse=True)
    return rows[:n]


def render_log(cfg, token: str) -> str:
    """기록 탭: 지금 각 일꾼이 뭘 하는지(살아 있는지) + 일정 + 최근 활동 전부."""
    from . import discover, discover_kr
    e = html.escape
    now = datetime.now(KST)
    try:
        with open(os.path.join(cfg.data_dir, "discover", "heartbeat.json"), encoding="utf-8") as f:
            hb = json.load(f)
    except (FileNotFoundError, ValueError):
        hb = {}
    beats = ""
    for k, name in (("us", "미국 추천·매매"), ("news", "미국 속보 감시"), ("kr", "국내 추천·매매"), ("kr_news", "국내 속보 감시"),
                    ("filings", "공시 필터 (안 살 종목)"), ("adapt", "자기 점검 (성적 보고 금액 조절)")):
        b = hb.get(k)
        if not b:
            beats += f"<div class=it><div class=l><b>{name}</b><div class=s>아직 기록 없음 (서버가 새 버전으로 바뀌는 중일 수 있음)</div></div><div class=r><span class=bd>?</span></div></div>"
            continue
        age = time.time() - b["ts"]
        ok = age < (120 if "news" in k else 2400 if k in ("filings", "adapt") else 180)      # 공시 필터·자기 점검은 30분마다
        beats += (f"<div class=it><div class=l><b>{name}</b><div class=s>{e(b['msg'])}</div></div><div class=r>"
                  f"<span class='bd {'win' if ok else 'loss'}'>{'동작 중' if ok else '멈춤?'} · {int(age)}초 전</span></div></div>")
    nu, nk = discover.next_run_kst(market_hours.now_et()), discover_kr.next_run(now)
    sched = ("<div class=s style='line-height:1.7'>"
             "<b>미국 추천</b> (웹 검색, 하루 1번 · 개장 1시간 전): 한국 22:30 (여름 21:30) — 새로 살 종목 + 보유 종목 오늘 팔지 점검"
             + (f" → 다음 {nu:%m/%d %H:%M}" if nu else "") + "<br>"
             f"<b>미국 속보</b>: 한국 18:00 ~ 다음날 10:00, {discover.NEWS_EVERY}초마다 뉴스 제목 확인 → 호재면 매수, 보유 종목에 회사 자체의 큰 악재(확신 80%↑, 산 지 하루 지남)면 다음 정규장에 매도<br>"
             "<b>미국 매수·매도</b>: 프리·정규·애프터장(한국 18:00 ~ 다음날 10:00)에 바로. 손절·추적 매도는 정규장(23:30 ~ 06:00) 가격으로만<br>"
             + f"<b>FOMC</b>: 결과 나오자마자(3초마다 연준 확인) 성명서를 읽고 확신 {discover.FOMC_MIN_CONF:.0%} 이상이면 "
             f"완화→SOXL · 긴축→SOXS 에 주문 가능한 돈의 {discover.FOMC_CASH_FRAC:.0%} (반대쪽 보유는 매도)"
             + (f" → 다음 {fomc_next(now):%m/%d %H:%M}" if fomc_next(now) else "")
             + (f" · 마지막: {e(hb['fomc']['msg'])}" if hb.get("fomc") else "") + "<br>"
             "<b>국내 추천</b> (웹 검색, 하루 1번 · 개장 1시간 전): 08:00 — 새로 살 종목 + 보유 종목 오늘 팔지 점검"
             + (f" → 다음 {nk:%m/%d %H:%M}" if nk else "") + "<br>"
             f"<b>국내 속보</b>: 평일 07:30 ~ 20:00, {discover.NEWS_EVERY}초마다 DART 공시·경제 뉴스 제목 확인 → 호재면 매수, 보유 종목 악재면 매도<br>"
             "<b>국내 매수·매도</b>: 정규장 09:00 ~ 15:20 (시장가) + 넥스트레이드 08:00 ~ 08:50 · 15:30 ~ 20:00 (지정가, NXT 거래 종목만) 바로. "
             "손절·추적 매도는 정규장 가격으로만</div>")
    srcs = ""
    for mk, sub in (("미국", "discover"), ("국내", "discover_kr")):
        ns_ = discover.news_state(os.path.join(cfg.data_dir, sub))
        sv = ns_.get("sources") or {}
        rc_ = (ns_.get("recent") or [])[::-1]
        if rc_:
            srcs += (f"<details class=more><summary>{mk} 최근 읽은 제목 {len(rc_)}개 ▾</summary><section class='card lst'>"
                     + "".join(f"<div class=it><div class=l><div class=s>{datetime.fromtimestamp(r_['ts'], KST):%m/%d %H:%M} · {e(r_.get('p', ''))}</div>"
                               f"{e(r_['t'])}</div></div>" for r_ in rc_) + "</section></details>")
        if sv:
            okn = sum(1 for v in sv.values() if not v.get("err"))
            srcs += (f"<details class=more><summary>{mk} 뉴스 출처 {okn}/{len(sv)} 정상 ▾</summary><section class='card lst'>"
                     + "".join(f"<div class=it><div class=l><b>{e(n_)}</b></div><div class=r>"
                               + (f"<span class='bd loss'>안 됨 · {e(v['err'])}</span>" if v.get("err") else
                                  f"<span class=s>최근 {v.get('n', 0)}건 · 볼 것 {v.get('kept', 0)}건</span>") + "</div></div>"
                               for n_, v in sv.items()) + "</section></details>")
    rows = activity_log(cfg.data_dir)
    items, day = [], None
    for r in rows:
        d = r["t"].strftime("%m/%d (%a)")
        if d != day:
            day = d
            items.append(f"<div class=it><b>{d}</b></div>")
        items.append(f"<div class=it><div class=l><span class=s>{r['t']:%H:%M:%S}</span> <span class=bd>{r['mk']}</span> "
                     f"<span class='bd {r['tone']}'>{e(r['kind'])}</span><div class=s>{e(r['text'])}</div></div></div>")
    from . import adapt
    return (f"<h2>지금 상태</h2><section class='card lst'>{beats}</section>" + adapt.card_html(e) +
            f"<h2>일정</h2><section class=card>{sched}</section>{srcs}"
            f"<h2>최근 활동 {len(rows)}줄</h2><section class='card lst'>"
            + ("".join(items) or "<div class=it><span class=s>아직 기록 없음</span></div>") + "</section>")


def _logo_kr(code: str, name: str) -> str:
    """국내 종목: 같은 색 동그라미에 회사 이름 앞 두 글자 (코드 숫자보다 알아보기 쉬움)."""
    h = sum(ord(c) * (i + 7) for i, c in enumerate(code)) % 360
    return f"<span class=lg style='--h:{h}'>{html.escape((name or code)[:2])}</span>"


def render_kr(cfg, lc, view: str, parts: bool = False, cache: dict | None = None):
    """국내 주식 (AI 실매매). view=me: 보유·주문·판 것. parts=True 면 {hold, orders, sells, realized} 로 나눠 돌려줌
    (보유 탭이 미국 다음 자리에 하나씩 끼움). 잔고는 30초마다 받는 계좌 잔고(cache['kr_holdings'])가 있으면 그것, 없으면 장부의 마지막 잔고."""
    from . import discover_kr
    e = html.escape
    on = discover_kr.enabled(lc)
    w = lambda v: f"{v:,.0f}원"                       # noqa: E731
    sg = lambda v: f"{v:+,.0f}원"                     # noqa: E731
    cls = lambda v: "up" if (v or 0) > 0 else "dn" if (v or 0) < 0 else "mut"   # noqa: E731
    res = {"hold": "", "orders": "", "sells": "", "realized": 0.0}
    if view != "me" or not on:
        return res if parts else ""
    lb = discover_kr.live_book(lambda: lc)
    st = lb.s if lb else {"positions": {}, "orders": [], "prices": {}}
    prices = st.get("prices", {})
    snap = st.get("acct_snap") or {}
    fresh = (cache or {}).get("kr_holdings")
    src = fresh if fresh is not None else snap.get("holdings") or []
    holds = {h["symbol"]: h for h in src if h.get("qty", 0) > 0}
    for s_, p in st["positions"].items():
        holds.setdefault(s_, {"symbol": s_, "name": "", "qty": p["qty"], "avg": p["entry"], "last": prices.get(s_, p["entry"])})
    val = lambda h: h.get("value") or (h.get("last") or h.get("avg") or 0) * h["qty"]   # noqa: E731
    rows = []
    for h in sorted(holds.values(), key=lambda h: -val(h)):
        s_, p = h["symbol"], st["positions"].get(h["symbol"])
        avg, cur = h.get("avg") or (p or {}).get("entry"), h.get("last") or prices.get(s_)
        r = h.get("pnl_pct")
        if r is None:
            r = (cur / avg - 1) * 100 if avg and cur else 0.0
        pl = h.get("pnl") if h.get("pnl") is not None else ((cur - avg) * h["qty"] if avg and cur else 0.0)
        plan = ""
        if p:
            plan = plan_bar(p["stop"], p["target"], avg or p["entry"], cur or p["entry"], w)
            rv = (p.get("reviews") or [])[-1:]
            if rv:
                act = {"hold": "계속 보유", "sell_half": "절반 매도", "sell_all": "전부 매도"}.get(rv[0]["action"], rv[0]["action"])
                plan += f"<div class=s>목표 도달 → AI: <b>{e(act)}</b> · {e(rv[0]['reason'][:120])}</div>"
        rows.append(f"<div class=hr><div class=it>{_logo_kr(s_, h.get('name') or '')}<div class=nm><div class=n>{e(h.get('name') or s_)}</div>"
                    f"<div class=s>{h['qty']:,}주 · {e(s_)}{'' if p else ' · 직접'}</div></div>"
                    f"<div class=r><div class=v>{w(val(h))}</div><div class='s {cls(pl)}'>{sg(pl)} ({r:+.1f}%)</div></div></div>"
                    + (f"<div class=px2>산 값 <b>{w(avg)}</b> → 지금 <b class={cls(r)}>{w(cur)}</b></div>" if avg and cur else "")
                    + plan + "</div>")
    tot = sum(val(h) for h in holds.values())
    res["hold"] = (f"<h2>국내 주식 {len(rows)}<span class=h2r>{tot:,.0f}원</span></h2><section class='card tl'>"
                   + ("".join(rows) or "<div class=it><span class=s>없음 · 장중(09:00~15:20)에 AI가 사고팔아요</span></div>") + "</section>")
    if st["orders"]:
        items = "".join(f"<div class=hr><div class=it>{_logo_kr(o['symbol'], o.get('name') or '')}<div class=nm><div class=n>{e(o.get('name') or o['symbol'])}</div>"
                        + (f"<div class=s style='color:var(--warn)'>{e(o['err'])}</div>" if o.get("err") else f"<div class=s>{e(o.get('theme', ''))}</div>")
                        + f"</div><div class=r><span class='bd wait'>{w(o['buy_below'])} 이하</span></div></div>"
                        + order_bar(o["buy_below"], prices.get(o["symbol"]), o.get("stop"), o.get("target"), w, o.get("err", "")) + "</div>"
                        for o in st["orders"])
        res["orders"] = f"<h2>주문 중 · 국내</h2><section class='card tl'>{items}</section>"
    try:
        with open(lb.p("trades.jsonl"), encoding="utf-8") as f:
            sells = sold_rows([json.loads(x) for x in f if x.strip()])
    except (FileNotFoundError, AttributeError):
        sells = []
    if sells:
        res["realized"] = sum((t["price"] - t["entry"]) * t["qty"] for t in sells)
        items = "".join(f"<div class=it>{_logo_kr(t['symbol'], t.get('name') or '')}<div class=nm><div class=n>{e(t.get('name') or t['symbol'])} <span class=bd>{e(t.get('why', ''))}</span></div>"
                        f"<div class=s>{sold_when(t)}{sold_qty(t)} · {w(t['entry'])} → {w(t['price'])}</div></div>"
                        f"<div class=r><div class='v {cls(t['pnl_pct'])}'>{sg((t['price'] - t['entry']) * t['qty'])}</div>"
                        f"<div class='s {cls(t['pnl_pct'])}'>{t['pnl_pct']:+.1f}%</div></div></div>" for t in sells[::-1][:10])
        res["sells"] = f"<h2>지난 매매 · 국내 · {sold_count(sells)}</h2><section class='card tl'>{items}</section>"
    return res if parts else res["hold"] + res["orders"] + res["sells"]


def live_skip(p: dict, min_conf: float) -> str:
    """이 추천을 실계좌에서 안 사는 이유 ('' = 매수 대상). 가격 순서가 틀린 건 지금가 기준으로 다시 잡고 사므로 이유가 아님."""
    if not p.get("last") and "보유·대기" in str(p.get("why") or ""):
        return "예전 기록: 실제 계좌가 아니라 가상 장부 기준으로 잘못 막힘 (12/8 고침)"
    if p.get("hard") or not p.get("last"):
        return str(p.get("why") or "시세 없음")[:30]
    if (p.get("confidence") or 0) < min_conf:
        return f"확신 {p.get('confidence', 0):.0%} < 기준 {min_conf:.0%}"
    return ""


def pick_detail(p: dict, fmt, min_conf: float) -> str:
    """추천 한 줄 아래에 붙는 숫자: 확신(=목표 먼저 닿을 확률) vs 매수 기준, 근거 점수, 목표·손절 %, 손익비, 기대값."""
    c = float(p.get("confidence") or 0)
    base = p.get("last") or p.get("buy_below")
    out = [f"<b>확신 {c:.0%}</b> (기준 {min_conf:.0%} {'이상 ✓' if c >= min_conf else '미달 ✗'})"]
    sc = p.get("scores") or {}
    if sc:
        out.append(f"재료 {sc.get('catalyst', '–')} · 신선도 {sc.get('fresh', '–')} · 근거 {sc.get('evidence', '–')} · 위험 {sc.get('risk', '–')} (/10)")
    if base and p.get("target") and p.get("stop") and p["stop"] < base < p["target"]:
        up, dn = (p["target"] / base - 1) * 100, (1 - p["stop"] / base) * 100
        ev = c * up - (1 - c) * dn
        out.append(f"목표 +{up:.1f}% · 손절 −{dn:.1f}% · 손익비 1:{up / dn:.1f} · "
                   f"<span style='color:var({'--up' if ev > 0 else '--dn'})'>기대값 {ev:+.1f}%</span>")
    return "<div class=s>" + "<br>".join(out) + "</div>"


# ── AI 추천 탭: 'AI가 뭘 판단했고 왜, 몇 %인지' 를 시장별로 한눈에 (12/9 사용자 요청으로 다시 짬) ──
DEC_CSS = """
.dsum{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;text-align:center;padding:14px 10px}
.dsum .k{font-size:12px;color:var(--mut)}.dsum .v{font-size:24px;font-weight:800;font-variant-numeric:tabular-nums}
.dsub{font-size:12.5px;color:var(--mut);margin:-2px 4px 4px;line-height:1.6}
h3.dh{font-size:13.5px;color:var(--mut);margin:18px 4px 8px;font-weight:700}
.pc{padding:14px 16px}.pc+.pc{margin-top:8px}
.pc .top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.pc .nm{font-size:16.5px;font-weight:800}.pc .tm{font-size:12.5px;color:var(--mut)}
.pc .cf{display:flex;align-items:center;gap:10px;margin-top:10px}.pc .cf b{font-size:22px;font-variant-numeric:tabular-nums;min-width:56px}
.mt{position:relative;flex:1;height:8px;border-radius:4px;background:var(--track)}.mt i{position:absolute;left:0;top:0;bottom:0;border-radius:4px}
.mt u{position:absolute;top:-4px;width:2px;height:16px;margin-left:-1px;background:var(--fg);text-decoration:none;opacity:.55}
.pc .cl{font-size:11.5px;color:var(--mut);margin-top:2px}
.pc .nums{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:10px;font-size:13px;font-variant-numeric:tabular-nums}.pc .nums span{color:var(--mut)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.chips span{font-size:12px;padding:3px 8px;border-radius:8px;background:var(--track);font-variant-numeric:tabular-nums}
.pc .why{font-size:13.5px;line-height:1.55;margin-top:10px}
"""


def _jl(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except (FileNotFoundError, ValueError):
        return []


def _meter(c: float, base: float) -> str:
    col = "var(--up)" if c >= base else "var(--mut)"
    return (f"<div class=mt><i style='width:{min(max(c, 0), 1) * 100:.0f}%;background:{col}'></i>"
            f"<u style='left:{base * 100:.0f}%'></u></div>")


def sold_rows(trades: list[dict]) -> list[dict]:
    """지난 매매 목록: 전량 매도 + 일부 매도 (12/30 사용자: 증권사 알림엔 매도인데 기록이 없음 → 절반 매도가 목록·실현 손익에서 빠져 있었음).
    일부 매도 기록에는 산 가격이 없던 때가 있어 앞의 매수 기록에서 찾고, 없으면 수익률로 거꾸로 계산한다."""
    buys, out = {}, []
    for t in trades:
        k, sym = t.get("kind"), t.get("symbol")
        if k == "buy":
            buys[sym] = t
        elif k == "sell":
            out.append(t)
        elif k == "sell_part":
            b, t = buys.get(sym) or {}, dict(t)
            entry = t.get("entry") or b.get("price")
            if not entry and t.get("pnl_pct") is not None:
                entry = t["price"] / (1 + t["pnl_pct"] / 100)
            if not entry:
                continue
            t.update(entry=entry, why=t.get("why") or t.get("note") or "일부 매도", part=True)
            if t.get("pnl_pct") is None:
                t["pnl_pct"] = round((t["price"] / entry - 1) * 100, 2)
            if not t.get("entry_ts") and b.get("ts"):
                t["entry_ts"] = b["ts"]
            out.append(t)
    return out


def sold_count(sells: list[dict]) -> str:
    """이익 횟수는 끝난 거래(전량 매도)만 세고, 일부 매도는 따로 적는다."""
    full = [t for t in sells if not t.get("part")]
    k = len(sells) - len(full)
    return f"{len(full)}번 중 {sum(t['pnl_pct'] > 0 for t in full)}번 이익" + (f" · 일부 매도 {k}번" if k else "")


def sold_qty(t: dict) -> str:
    return f" · {t['qty']}주" + (" (일부)" if t.get("part") else "")


def sold_when(t: dict) -> str:
    """지난 매매 한 줄의 시각 (12/10 사용자: 판 시각을 시·분까지). 한국시간 '판 12/10 05:32', 산 시각이 있으면 보유 기간도."""
    try:
        sold = datetime.fromisoformat(t["ts"]).astimezone(KST)
    except (KeyError, ValueError):
        return html.escape(str(t.get("ts", ""))[5:16].replace("-", "/").replace("T", " "))
    out = f"판 {sold:%m/%d %H:%M}"
    try:
        held = sold - datetime.fromisoformat(t["entry_ts"]).astimezone(KST)
        h = held.total_seconds() / 3600
        out += f" · {h * 60:.0f}분 보유" if h < 1 else f" · {h:.0f}시간 보유" if h < 48 else f" · {h / 24:.0f}일 보유"
    except (KeyError, ValueError, TypeError):
        pass
    return out


def order_bar(buy: float, cur: float | None, stop: float | None, tgt: float | None, money, err: str = "") -> str:
    """매수 대기 종목 막대 (12/9 사용자: 매수가만 있고 지금가가 없음). 왼쪽 손절 ~ 오른쪽 목표, 초록 구간 = 매수가 이하(살 구간),
    세로 눈금 = 매수가, 점·말풍선 = 지금 가격 (살 구간이면 초록, 아직 위면 주황)."""
    if not cur:
        return "<div class=plan2 style='padding-top:4px'><div class=lbl2>지금 가격은 다음 점검(장 시간 1분마다) 때 표시</div></div>"
    lo = min(x for x in (stop, cur, buy) if x)
    hi = max(x for x in (tgt, cur, buy) if x)
    span = (hi - lo) or 1e-9
    at = lambda x: max(0.0, min(100.0, (x - lo) / span * 100))   # noqa: E731
    b, c = at(buy), at(cur)
    gap = (buy / cur - 1) * 100
    ok = cur <= buy * 1.01
    k = "ok" if ok and not err else "wt"
    note = ("<b style='color:var(--warn)'>살 구간이지만 대기 — 위 이유</b>" if ok and err else
            "살 구간 — 다음 점검(1분 안)에 주문" if ok else f"{-gap:.1f}% 더 내려오면 삼")
    return (f"<div class=plan2><div class=bar2><span class=zb style='width:{b:.1f}%'></span>"
            f"<u style='left:{b:.1f}%'></u><i class={k} style='left:{c:.1f}%'></i>"
            f"<b class='nowt {k}' style='left:clamp(58px,{c:.1f}%,calc(100% - 58px))'><span>{money(cur)} · 매수가 {(cur / buy - 1) * 100:+.1f}%</span></b></div>"
            + (f"<div class=lbl><span class=dn>손절 {money(stop)}</span><span class=up>목표 {money(tgt)}</span></div>" if stop and tgt else "")
            + f"<div class=lbl2>{note} · │ 매수가 {money(buy)}</div></div>")


def plan_bar(stop: float, tgt: float, base: float, cur: float, money) -> str:
    """보유 종목 손절~목표 막대. 왼쪽 끝 = 손절가, 오른쪽 끝 = 목표가 (양 끝 글자와 위치가 딱 맞게).
    세로 눈금 = 산 값, 점 = 지금 가격. 산 값 왼쪽은 손실 구간(파랑), 오른쪽은 이익 구간(빨강)."""
    lock = stop > base                                 # 손절선이 산 값 위로 올라옴 → 닿아도 이익(익절선)
    span = (tgt - stop) or 1e-9
    at = lambda x: max(0.0, min(100.0, (x - stop) / span * 100))   # noqa: E731
    b, c = (0.0 if lock else at(base)), at(cur)
    out = "" if stop <= cur <= tgt else (" · <b class=dn>손절가 아래</b>" if cur < stop else " · <b class=up>목표가 넘음</b>")
    k = "up" if cur >= base else "dn"                  # 지금 가격 표시: 이익이면 빨강, 손실이면 파랑 (12/9 사용자: 검정 점은 잘 안 보임)
    return (f"<div class=plan2><div class=bar2><span class=zl style='width:{b:.1f}%'></span>"
            f"<span class=zg style='left:{b:.1f}%;width:{100 - b:.1f}%'></span>"
            + ("" if lock else f"<u style='left:{b:.1f}%'></u>") + f"<i class={k} style='left:{c:.1f}%'></i>"
            f"<b class='nowt {k}' style='left:clamp(58px,{c:.1f}%,calc(100% - 58px))'><span>{money(cur)} · {(cur / base - 1) * 100:+.1f}%</span></b></div>"
            f"<div class=lbl><span class={'up' if lock else 'dn'}><span class='bd buy'>AI</span>"
            f"{'익절선' if lock else '손절'} {money(stop)} ({(stop / base - 1) * 100:+.1f}%)</span>"
            f"<span class=up>목표 {money(tgt)} ({(tgt / base - 1) * 100:+.1f}%)</span></div>"
            f"<div class=lbl2>{'익절선' if lock else '손절'}까지 {(stop / cur - 1) * 100:+.1f}% · 목표까지 {(tgt / cur - 1) * 100:+.1f}%"
            + ("" if lock else " · │ 산 값") + out + "</div></div>")


def _pick_status(p: dict, tr: list[dict], since: str, live_on: bool, min_conf: float, held: set, waiting) -> tuple[str, str]:
    """(배지 class, 글) — 이 추천이 실계좌에서 어떻게 됐는지."""
    sym = p["symbol"]
    mine = [t for t in tr if t.get("symbol") == sym and t["ts"] >= since]
    if any(t["kind"] == "buy" for t in mine) or sym in held:
        return "buy", "매수함"
    if sym in waiting:                                 # 12/11: 지금 주문이 살아 있으면 지난 기록(예: 풀린 한도)이 아니라 지금 상태로
        o = waiting[sym] if isinstance(waiting, dict) else {}
        err = str(o.get("err") or "")
        return ("loss", "대기 · " + err[:40]) if err else ("wait", "주문 대기 · 매수가 이하로 오면 삼")
    bad = next((t for t in mine[::-1] if t["kind"] in ("block", "fail", "skip", "give_up", "expire")), None)
    if bad:
        return "loss", "못 삼 · " + str(bad.get("why") or {"give_up": "3번 실패", "expire": "기한 지남"}.get(bad["kind"], ""))[:40]
    if sym in waiting or any(t["kind"] == "queue" for t in mine):
        return "wait", "개장하면 삼" if not any(t["kind"] == "buy" for t in mine) else "주문 중"
    why = live_skip(p, min_conf)
    if why:
        return "", why
    return "", "실매매 꺼짐" if not live_on else "한 번에 3개까지라 순서 밀림"


def decision_section(mk: str, folder: str, live_dir: str, live_on: bool, money, nxt, now: datetime, tz, min_conf: float) -> str:
    from . import discover
    e = html.escape
    tr = _jl(os.path.join(live_dir, "trades.jsonl"))
    try:
        with open(os.path.join(live_dir, "state.json"), encoding="utf-8") as f:
            lst = json.load(f)
    except (FileNotFoundError, ValueError):
        lst = {"positions": {}, "orders": []}
    held = set(lst.get("positions") or {}); waiting = {o["symbol"]: o for o in lst.get("orders") or []}
    day0 = (now - timedelta(hours=24)).isoformat()
    runs = [r for r in _jl(os.path.join(folder, "picks.jsonl")) if not str(r.get("note", "")).startswith("[속보]")]
    last = runs[-1] if runs else None
    news = _jl(os.path.join(folder, "news.jsonl"))
    evs = [x for x in news if x.get("kind") == "event" and x["ts"] >= day0]
    near = sorted((x for x in news[-3000:] if x.get("kind") == "alert" and x["ts"] >= day0 and x.get("headline") and not x.get("is_event")),
                  key=lambda x: -(x.get("confidence") or 0))[:3]
    holdd = [t for t in tr if t["ts"] >= day0 and t.get("kind") in ("pre_review", "review", "news_sell", "review_fail")]
    nst = discover.news_state(folder)
    ds = nst.get("today") or {}

    # 이번 장전 판단: 살 것 / 안 살 것
    buy, skip = [], []
    if last and not last.get("error"):
        for p in sorted(last.get("picks") or [], key=lambda x: -(x.get("confidence") or 0)):
            cls_, txt = _pick_status(p, tr, last["ts"], live_on, min_conf, held, waiting)
            (buy if cls_ in ("buy", "wait", "loss") else skip).append((p, cls_, txt))
    # 지금 실제 보유: AI 장부 종목 중 증권사 잔고(최근 조회)에도 있는 것 (직접 판 종목·장부에만 남은 종목은 뺌)
    snap = {x["symbol"] for x in (lst.get("acct_snap") or {}).get("holdings") or [] if x.get("qty", 0) > 0}
    cur_pos = {s_: p_ for s_, p_ in (lst.get("positions") or {}).items() if not snap or s_ in snap}
    sells = {}
    for t in holdd:
        if t["symbol"] in cur_pos:
            sells[t["symbol"]] = t
    n_sell = sum(1 for t in sells.values() if t.get("kind") != "review_fail" and t.get("action", "sell_all") != "hold")   # 판 종목은 보유 판단에 안 보임 (지난 매매는 '내 현황')
    when = f"{datetime.fromisoformat(last['ts']).astimezone(KST):%m/%d %H:%M} 장전 판단" if last else "장전 판단 아직 없음"
    h = [f"<h2>{mk} · {when}</h2>"]
    h.append(f"<section class='card dsum'><div><div class=k>사기로 함</div><div class=v>{len(buy)}</div></div>"
             f"<div><div class=k>안 삼</div><div class=v>{len(skip)}</div></div>"
             f"<div><div class=k>보유 중 팔기로 함</div><div class=v>{n_sell}</div></div></section>")
    h.append(f"<p class=dsub>기준: 확신(목표가에 손절가보다 먼저 닿을 확률) <b>{min_conf:.0%}</b> 이상이면 높은 순으로 3개까지 삼"
             + (f" · 다음 판단 {nxt:%m/%d %H:%M}" if nxt else "")
             + (f"<br>속보 감시: 오늘 제목 {ds.get('heads', 0)}개 읽음 → AI 판단 {ds.get('judged', 0)}번 → 사건 {len(evs)}건" if ds else "")
             + "</p>")
    if last and last.get("error"):
        h.append(f"<section class='card note'>장전 판단 실패: {e(last['error'][:160])}</section>")
    elif last and not last.get("picks"):
        h.append(f"<section class='card note'>AI가 후보를 못 냈습니다 · 메모: {e(str(last.get('note') or '없음')[:600])}</section>")
    elif last and last.get("note"):                    # 12/11 사용자: 거시(FOMC 등)를 반영한 오늘 계획이 보이게
        h.append(f"<section class='card note'><b>오늘 시장 판단</b> · {e(str(last['note'])[:600])}</section>")

    def card(p, cls_, txt):
        c = float(p.get("confidence") or 0)
        nm = (p.get("name") or p["symbol"]) if p["symbol"].isdigit() else p["symbol"]
        base = p.get("last") or p.get("buy_below")
        nums = []
        if base:
            nums.append(f"<span>지금</span> {money(base)}")
        if base and p.get("target") and p.get("stop") and p["stop"] < base < p["target"]:
            up, dn = (p["target"] / base - 1) * 100, (1 - p["stop"] / base) * 100
            ev = c * up - (1 - c) * dn
            nums += [f"<span>목표</span> <b class=up>+{up:.0f}%</b>", f"<span>손절</span> <b class=dn>−{dn:.0f}%</b>",
                     f"<span>기대값</span> <b class={'up' if ev > 0 else 'dn'}>{ev:+.1f}%</b>"]
        sc = p.get("scores") or {}
        chips = ("<div class=chips>" + "".join(f"<span>{k_} {sc.get(f_, '–')}/10</span>" for k_, f_ in
                                                (("재료", "catalyst"), ("신선도", "fresh"), ("근거", "evidence"), ("위험", "risk")))
                 + "</div>") if sc else ""
        return (f"<section class='card pc'><div class=top><div><div class=nm>{e(nm)}</div>"
                f"<div class=tm>{e(' · '.join(x for x in (p['symbol'] if p['symbol'].isdigit() else (p.get('name') if p.get('name') != p['symbol'] else ''), p.get('theme', '')) if x))}</div></div>"
                f"<span class='bd {cls_}'>{e(txt)}</span></div>"
                f"<div class=cf><b>{c:.0%}</b>{_meter(c, min_conf)}</div><div class=cl>확신 · 세로선 = 매수 기준 {min_conf:.0%}</div>"
                f"<div class=nums>{''.join(f'<div>{x}</div>' for x in nums)}</div>{chips}<div class=why>{e(p.get('thesis', ''))}</div></section>")

    if buy:
        h.append("<h3 class=dh>사기로 한 종목</h3>" + "".join(card(*x) for x in buy))
    if skip:
        rows = "".join(f"<div class=it><div class=l><b>{e((p.get('name') or p['symbol']) if p['symbol'].isdigit() else p['symbol'])}</b>"
                       f" <span class=s>{(p.get('confidence') or 0):.0%}</span><div class=s>{e(txt)}</div>"
                       f"<div class=th2>{e(p.get('thesis', '')[:140])}</div></div></div>" for p, _, txt in skip)
        h.append(f"<details class=more><summary>안 산 후보 {len(skip)}개와 이유 ▾</summary><section class='card lst'>{rows}</section></details>")
    # 보유 종목 판단: 지금 실제로 갖고 있는 AI 종목만 (증권사 잔고와 대조). 오늘 판단이 없으면 지키는 손절·목표를 보여줌.
    lab = {"hold": "계속 보유", "sell_half": "절반 매도", "sell_all": "전부 매도"}
    src = {"pre_review": "장전 점검", "review": "목표 도달", "news_sell": "속보 악재"}
    rows = ""
    for s_, pos in cur_pos.items():
        t = sells.get(s_)
        nm = e(s_)
        if t and t.get("kind") == "review_fail":
            rows += (f"<div class=it><div class=l><b>{nm}</b> <span class=s>장전 점검 실패 · "
                     f"{datetime.fromisoformat(t['ts']).astimezone(KST):%H:%M}</span><div class=th2>{e(str(t.get('err') or '')[:160])} — "
                     f"손절 {money(pos['stop'])} · 목표 {money(pos['target'])} 는 계속 지킴</div></div>"
                     f"<div class=r><span class=bd>보유</span></div></div>")
        elif t:
            rows += (f"<div class=it><div class=l><b>{nm}</b> <span class=s>{src.get(t['kind'], '')} · "
                     f"{datetime.fromisoformat(t['ts']).astimezone(KST):%H:%M}</span><div class=th2>{e(str(t.get('reason') or '')[:160])}</div></div>"
                     f"<div class=r><span class='bd {'' if t.get('action') == 'hold' else 'loss'}'>{lab.get(t.get('action', 'sell_all'))}</span></div></div>")
        else:
            after = bool(last and pos.get("ts") and datetime.fromisoformat(pos["ts"]) > datetime.fromisoformat(last["ts"]))          # 장전 판단 뒤(속보 등)에 산 종목
            why_ = (f"장전 판단 뒤에 삼 · 다음 점검 {nxt:%m/%d %H:%M}" if after and nxt else
                    "장전 판단 뒤에 삼" if after else "오늘 따로 판단 없음")
            rows += (f"<div class=it><div class=l><b>{nm}</b> <span class=s>{why_}</span>"
                     f"<div class=th2>손절 {money(pos['stop'])} · 목표 {money(pos['target'])} 에서 자동으로 지킴</div></div>"
                     f"<div class=r><span class=bd>보유</span></div></div>")
    if rows:
        h.append(f"<h3 class=dh>보유 종목 판단</h3><section class='card lst'>{rows}</section>")
    ev_rows = ""
    for x in evs[::-1][:5]:
        conf = x.get("conf") or {}
        res = ", ".join(f"{k} {conf[k]:.0%}" if conf.get(k) is not None else k for k in x.get("bought") or [])
        ev_rows += (f"<div class=it><div class=l><b>{e(x['headline'][:90])}</b><div class=s>{datetime.fromisoformat(x['ts']).astimezone(KST):%H:%M}"
                    + (f" · 매수 {e(res)}" if res else "") + "</div>"
                    + "".join(f"<div class=s>{e(k)}" + (f" {conf[k]:.0%}" if conf.get(k) is not None else "") + f" → 안 삼: {e(v)}</div>"
                              for k, v in (x.get("skip") or {}).items()) + "</div>"
                    + f"<div class=r><span class='bd {'buy' if x.get('bought') else ''}'>{'매수' if x.get('bought') else '안 삼'}</span></div></div>")
    near_rows = "".join(f"<div class=it><div class=l><div class=s>{datetime.fromisoformat(x['ts']).astimezone(KST):%H:%M} · 사건 확신 "
                        f"{(x.get('confidence') or 0):.0%} (기준 55%)</div>{e(x['headline'][:100])}</div></div>" for x in near)
    if ev_rows or near_rows:
        h.append("<h3 class=dh>속보 (최근 24시간)</h3><section class='card lst'>"
                 + (ev_rows or "<div class=it><span class=s>살 만한 사건 없음 · 아래는 가장 가까웠던 뉴스</span></div>" + near_rows) + "</section>")
    rec_ = (nst.get("recent") or [])[::-1]
    srcs = nst.get("sources") or {}
    if rec_ or srcs:
        okn = sum(1 for v in srcs.values() if not v.get("err"))
        h.append(f"<details class=more><summary>읽은 제목 {len(rec_)}개 · 뉴스 출처 {okn}/{len(srcs)} 정상 ▾</summary><section class='card lst'>"
                 + "".join(f"<div class=it><div class=l><b>{e(n_)}</b></div><div class=r>"
                           + (f"<span class='bd loss'>안 됨 · {e(v['err'])}</span>" if v.get("err") else
                              f"<span class=s>{v.get('n', 0)}건 · 볼 것 {v.get('kept', 0)}건</span>") + "</div></div>" for n_, v in srcs.items())
                 + "".join(f"<div class=it><div class=l><div class=s>{datetime.fromtimestamp(r_['ts'], KST):%m/%d %H:%M} · {e(r_.get('p', ''))}</div>"
                           f"{e(r_['t'])}</div></div>" for r_ in rec_) + "</section></details>")
    return "".join(h)


def book_last(folder: str, n: int = 5) -> list[dict]:
    try:
        with open(os.path.join(folder, "picks.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
    except (FileNotFoundError, ValueError):
        return []
    return rows[-n:][::-1]


def render_board(cfg, token: str, now: datetime | None = None) -> str:
    """차트 탭: 봉 차트(분봉~일봉, 드래그·확대축소), 지지·저항·박스·추천 구간, 호가창. 주문 기능 없음."""
    e = html.escape
    now = now or datetime.now(KST)
    syms = "".join(f"<button data-bsym='{s_}'>{s_}</button>" for s_ in board.SYMBOLS)
    tfs = "".join(f"<button data-btf='{k}'>{v}</button>" for k, v in board.TFLABEL.items())
    return ("<!doctype html><html lang=ko><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<meta name=referrer content=no-referrer><title>autostock 차트</title>"
            f"<style>{CSS}</style><main><header><h1>차트 · 계획</h1><span class=pill>{now:%m-%d %H:%M}</span></header>"
            f"<nav>{_nav(token, 'board', cfg.modes)}</nav>"
            f"<section class=card><div class=seg>{syms}</div><div class=seg>{tfs}<span class=sp></span>"
            "<button data-bzoom=out>－</button><button data-bzoom=in>＋</button></div>"
            "<canvas id=bc></canvas><div id=bmsg class=note>불러오는 중…</div><div id=bfc class=note></div></section>"
            "<h2>계획 (AI 추천)</h2><section class=card><div id=bplan></div>"
            "<button id=bask class=tgl style='margin-top:10px'>AI 계획 받기</button>"
            "<div class=note>누를 때만 Claude 를 부릅니다 (한 번에 몇 원). 지금 보고 있는 종목·봉 단위 기준입니다.</div></section>"
            "<footer>계획은 이 차트의 지지·저항대, 박스, 예상선(과거 방향 적중률), 지지·저항 근처 과거 반등률, 장기 추세(50·200일 평균, "
            "1년 고점 대비, 레버리지 감가)를 Claude 가 종합해, 'AI 계획 받기'를 누를 때 세웁니다. 참고용이며 수익을 보장하지 않습니다. "
            "봉은 야후 시세(시간외 포함)와 한국투자증권 최근 분봉입니다.</footer></main>"
            f"{_appv()}<script>{CHART_CORE}</script><script>{BOARD_JS}</script>")


def render_ext(cfg, token: str, now: datetime | None = None) -> str:
    """시간외(프리·애프터·주간거래) 직접 매매 탭. 봇은 주문하지 않고, 박스와 과거 확률만 보여 준다."""
    e = html.escape
    now = now or datetime.now(KST)
    sess = extbox.session(now)
    if sess:
        dot, label = "ok", f"{extbox.SLABEL[sess[0]]} · {sess[2].astimezone(KST):%H:%M} 종료"
    else:
        nxt = extbox.next_session(now)
        o = nxt[1].astimezone(KST) if nxt else None
        dot, label = "", f"다음 {extbox.SLABEL[nxt[0]]} {'월화수목금토일'[o.weekday()]} {o:%H:%M}" if nxt else "닫힘"
    return ("<!doctype html><html lang=ko><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<meta http-equiv=refresh content=600><meta name=referrer content=no-referrer><title>autostock 시간외</title>"
            f"<style>{CSS}</style><main><header><h1>{e(cfg.bull)} / {e(cfg.bear)} 시간외 직접 매매</h1>"
            f"<span class=pill><span class='dot {dot}'></span>{e(label)}</span></header><nav>{_nav(token, 'ext', cfg.modes)}</nav>"
            "<div class='card note'>이 탭은 주문하지 않습니다. 주간거래(한국시간 10:00~17:15)·프리마켓(18:00~23:30)·애프터마켓(06:00~10:00, "
            "서머타임에는 프리·애프터가 1시간 빠름)에 "
            f"{e(cfg.bull)}·{e(cfg.bear)} 각자의 박스(위·아래 경계에 2번 이상 닿은 옆걸음 구간, 뚫릴 때까지 고정)를 그리고, {e(cfg.bull)} 가 박스 아래쪽이면 {e(cfg.bull)}, 위쪽이면 {e(cfg.bear)} 매수를 권하며 "
            "매수·매도·손절가를 알려 줍니다. 주문은 한국투자증권 앱에서 직접 하세요.</div>"
            "<h2>지금 판단 (10초마다 갱신)</h2>"
            "<section class=card id=adv><div class=note>불러오는 중…</div></section>"
            "<h2>가격 차트 (1분봉)</h2><section class=card><div class=seg>"
            + "".join(f"<button data-sym='{e(s_)}'{' class=on' if s_ == cfg.bull else ''}>{e(s_)}</button>" for s_ in (cfg.bull, cfg.bear))
            + "</div><div class=spans>"
            + "".join(f"<button data-span='{v}'>{t}</button>" for v, t in ((60, "1시간"), (120, "2시간"), (240, "4시간"), (0, "이번 시간대")))
            + "</div><div class=legend><span><i class='lg-line rng'></i>박스</span>"
              f"<span><i class='lg-band bl'></i>{e(cfg.bull)} 매수 구간</span><span><i class='lg-band bs'></i>{e(cfg.bear)} 매수 구간</span>"
              "<span><i class='lg-line tkp'></i>매도 목표</span><span><i class='lg-line stp'></i>손절</span></div>"
              "<span class=sp></span><button data-czoom=out class=zb>－</button><button data-czoom=in class=zb>＋</button>"
              f"</div><canvas id=chart data-mode='ext' data-sym='{e(cfg.bull)}'></canvas>"
              "<div id=cmsg class=note>불러오는 중…</div></section>"
              + EXT_RESEARCH +
              f"<footer>{now:%m-%d %H:%M:%S} 기준 · 매도 목표·손절선은 권장 종목 차트에만 그립니다 · "
              "참고용 통계이며 수익을 보장하지 않습니다</footer></main>"
              f"{_appv()}<script>{EXT_JS}</script><script>{CHART_CORE}</script><script>{CHART_JS}</script>")


def _news_outcome(cfg, ts_iso: str):
    """뉴스 판단 시각의 SOXL 가격 → 그다음 정규장 종가 변화(%). 야후 5분봉 기록으로 계산, 아직이면 None."""
    from . import extbox
    _, rows = extbox._load(webdata.ext_hist_path(cfg))
    if not rows:
        return None
    try:
        t0 = datetime.fromisoformat(ts_iso).timestamp()
    except ValueError:
        return None
    start = next((r for r in rows if r[0] >= t0), None)
    end = next((r for r in rows if r[0] > t0 and datetime.fromtimestamp(r[0], ET).strftime("%H:%M") == "15:55"), None)
    return (end[4] / start[4] - 1) * 100 if start and end else None


def _news_card(cfg) -> str:
    """뉴스 호재·악재 판단: 지금 고른 종목, 근거, 지난 판단의 적중 여부."""
    from . import news
    e = html.escape
    hist = news.history(os.path.join(cfg.data_dir, "news_picks.jsonl"))
    out = ["<h2>뉴스 판단 (주간거래·프리마켓 시작 때 Claude 가 SOXL/SOXS 고름)</h2><section class=card>"]
    if not hist:
        out.append("<div class=note>아직 판단이 없습니다. 다음 주간거래(한국 10:00)나 프리마켓(18:00) 시작 때 처음 고릅니다.</div></section>")
        return "".join(out)
    last = hist[-1]
    cls_ = "up" if last["pick"] == cfg.bull else "dn" if last["pick"] == (cfg.bear or "") else "mut"
    word = {cfg.bull: "오를 쪽", (cfg.bear or "-"): "내릴 쪽"}.get(last["pick"], "중립")
    out.append(f"<div class=sub>{_kst(last['ts'], '%m-%d %H:%M')} 판단 · 세기 {last['strength']:.2f}</div>"
               f"<div class='big2 {cls_}'>{e(last['pick'])} 추천 ({word})</div><div class=note>{e(last['reason'])}</div>")
    if last.get("headlines"):
        out.append("<details><summary>읽은 기사 제목</summary><div class=note>" +
                   "<br>".join(e(h) for h in last["headlines"]) + "</div></details>")
    rows, hit, n = [], 0, 0
    for x in reversed(hist):
        ch = _news_outcome(cfg, x["ts"]) if x["pick"] != "NEUTRAL" else None
        res = "-"
        if ch is not None:
            ok = (ch > 0) == (x["pick"] == cfg.bull)
            hit, n = hit + ok, n + 1
            res = f"<span class={'up' if ok else 'dn'}>{'맞음' if ok else '틀림'}</span>"
        rows.append(f"<tr><td>{_kst(x['ts'], '%m-%d %H:%M')}</td><td>{e(x['pick'])}</td>"
                    f"<td class=r>{'-' if ch is None else f'{ch:+.1f}%'}</td><td class=r>{res}</td></tr>")
    out.append(f"<h3>지난 판단 · 적중 {hit}/{n}{f' ({hit / n * 100:.0f}%)' if n else ''}</h3><table>"
               f"<tr><th>판단 시각</th><th>추천</th><th class=r>{e(cfg.bull)} → 정규장 종가</th><th class=r>결과</th></tr>"
               + "".join(rows[:12]) + "</table><div class=note>결과는 판단 시각 가격에서 그다음 정규장 종가까지 SOXL 이 오르면 SOXL 맞음, 내리면 SOXS 맞음.</div></section>")
    return "".join(out)


def _ext_toggle(cfg, mode: str, token: str) -> str:
    """장외(프리·애프터·주간거래) 매매 켜기/끄기. 켜면 정규장 밖에서는 시간외 고정 박스 규칙으로 매매."""
    e = html.escape
    if getattr(cfg, "regular_only", False):
        return ("<section class='card' style='margin:10px 0;padding:12px 16px'><b>정규장만 매매</b> "
                "<span class=mut>장외 거래는 설정으로 꺼 둠 (REGULAR_ONLY)</span></section>")
    on = any(x in cfg.sessions for x in config.EXT_SESSIONS)
    nxt = "off" if on else "on"
    msg = ("정규장 밖에서도 실제 돈으로 매매합니다. 시간외에는 꾸준히 이긴 규칙이 없었고 호가 차이가 넓습니다. 켤까요?"
           if not on else "장외 매매를 끕니다. 보유 중이면 그 포지션이 정리된 뒤 꺼집니다.")
    return (f"<section class='card' style='margin:10px 0;padding:12px 16px'><div class=trow>"
            f"<div><b>장외 거래 (프리·애프터·주간거래)</b> <span class={'up' if on else 'mut'}>{'켜짐' if on else '꺼짐'}</span></div>"
            f"<form method=post action='/toggle?k={e(token)}&mode={e(mode)}&ext={nxt}' onsubmit=\"return confirm('{e(msg)}')\" style='margin:0'>"
            f"<button class=tgl type=submit>{'끄기' if on else '켜기'}</button></form></div></section>")


_ver: list = [0.0, ""]


def _tag(data):
    """화면 데이터에 서버 코드 버전을 붙인다. 화면은 버전이 바뀌면 스스로 새로고침해 옛 스크립트로 새 데이터를 읽지 않는다."""
    if isinstance(data, dict):
        data["v"] = _code_version()
    return data


def _appv() -> str:
    return f"<script>window.APPV={json.dumps(_code_version())};</script>"


def _code_version() -> str:
    """서버에 깔린 코드 버전 (자동 업데이트가 적용됐는지 화면에서 확인용). 1분 동안 재사용."""
    if time.time() - _ver[0] < 60:
        return _ver[1]
    _ver[:] = [time.time(), _code_version0()]
    return _ver[1]


def _code_version0() -> str:
    import subprocess
    try:
        r = subprocess.run(["git", "log", "-1", "--format=%h (%cd 한국시간)", "--date=format-local:%m-%d %H:%M"],
                           capture_output=True, text=True, timeout=3, env={**os.environ, "TZ": "Asia/Seoul"},
                           cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return r.stdout.strip() or "?"
    except (OSError, subprocess.SubprocessError):
        return "?"


def _test_status(cfg, mode: str, events: list, live) -> str:
    """주문 테스트(첫 1주 매수) 상태와 서버에 실제 적용된 설정. 터미널 없이 왜 안 샀는지 보이게."""
    e = html.escape
    sym = cfg.order_test_symbol or cfg.bull
    tests = [x for x in events if x.get("kind") == "ordertest"]
    passed = []
    for ss in ("regular", "day"):
        fn = os.path.join(cfg.data_dir, f"ordertest_{mode}{'' if ss == 'regular' else '_' + ss}.ok")
        try:
            with open(fn, encoding="utf-8") as f:
                parts = f.read().split()
            if len(parts) > 1 and parts[1] == sym:
                passed.append(("정규장·프리·애프터" if ss == "regular" else "주간거래") + f" {_kst(parts[0], '%m-%d %H:%M')}")
        except FileNotFoundError:
            pass
    last = tests[-1] if tests else None
    if passed:
        head = f"<b class=up>{e(sym)} 주문 테스트 통과</b> · " + " · ".join(e(p) for p in passed)
    elif last and not last.get("ok"):
        head = f"<b class=dn>{e(sym)} 주문 테스트 실패</b> ({_kst(last['ts'], '%m-%d %H:%M')}): {e(str(last.get('detail', ''))[-160:])}"
    else:
        head = (f"<b>{e(sym)} 주문 테스트 아직 안 함</b> · 봇이 켜는 거래 시간({e(', '.join(market_hours.LABEL.get(x, x) for x in cfg.sessions))})이 "
                "열리고 2분 뒤 1주를 사서 보유합니다")
    halted = ((live or {}).get("halted") or "")
    st = (live or {}).get("status")
    return (f"<section class='card note' style='margin-top:10px'>{head}"
            f"{'<br>봇 상태: ' + e(st) if st else ''}{' · 멈춘 이유: ' + e(halted) if halted else ''}"
            f"<br>서버에 적용된 설정: {e(cfg.bull)}/{e(cfg.bear or '-')} · 세션 {e(','.join(cfg.sessions))} · "
            f"운용금 {cfg.capital_krw:,.0f}원 · 코드 {e(_code_version())}</section>")


def _account_card(cfg, mode: str) -> str:
    """증권사 계좌 전체 자산 (봇 장부가 아니라 실제 잔고). 30초마다 백그라운드에서 조회한 값."""
    e = html.escape
    acct = webdata._acct_cache.get(mode) or {}
    sm = acct.get("summary") or {}
    if not acct:
        return "<section class='card acct'><div class=note>계좌를 불러오는 중… (30초마다 갱신)</div></section>"
    if acct.get("error") or sm.get("error") or sm.get("total_krw") is None:
        return f"<section class='card acct'><div class=note>계좌 자산을 불러오지 못했습니다: {e(acct.get('error') or sm.get('error') or '총자산 값 없음')}</div></section>"
    rate = sm.get("usd_rate") or cfg.usdkrw
    usd = sm.get("usd_cash")
    pnl = sm.get("pnl_krw")
    chips = [("원화", f"{sm['cash_krw'] / 1e4:,.0f}만" if sm.get("cash_krw") is not None else None),
             ("달러", f"${usd:,.0f}" if usd is not None else None),
             ("주식", f"{sm['stock_krw'] / 1e4:,.1f}만" if sm.get("stock_krw") is not None else None),
             ("평가손익", f"<span class={'up' if (pnl or 0) > 0 else 'dn' if (pnl or 0) < 0 else 'mut'}>{pnl:+,.0f}원</span>" if pnl is not None else None)]
    real = webdata._realized_cache.get(mode) or {}
    pl_line = ""
    if real.get("total_krw") is not None and not real.get("error"):
        rk, uk = real["total_krw"], pnl or 0
        tot = rk + uk
        start = real.get("start", "")
        since = f"{start[4:6]}/{start[6:8]}" if len(start) == 8 else ""
        base = getattr(cfg, "start_krw", 0) or 0
        vs = (f" · 입금 {base / 1e4:,.0f}만 대비 <b class={'up' if sm['total_krw'] >= base else 'dn'}>{sm['total_krw'] - base:+,.0f}원 "
              f"({(sm['total_krw'] / base - 1) * 100:+.1f}%)</b>") if base else ""
        pl_line = (f"<div class=k style='font-size:12px;color:var(--mut);margin-top:8px'>누적 손익 (증권사 계산, {since}부터 · 실현 + 지금 보유 평가)</div>"
                   f"<div class='big {'up' if tot > 0 else 'dn' if tot < 0 else ''}'>{tot:+,.0f}원</div>"
                   f"<div class=note>실현 {rk:+,.0f}원 · 보유 평가 {uk:+,.0f}원 · 총자산 대비 {tot / sm['total_krw'] * 100:+.2f}%{vs}</div>")
    elif real.get("error"):
        pl_line = f"<div class=note>누적 손익을 불러오지 못했습니다: {e(real['error'])}</div>"
    return (f"<section class='card acct'>{pl_line}<div class=k style='font-size:12px;color:var(--mut);margin-top:8px'>총 평가금액 (증권사 API)</div>"
            f"<div class=big>{sm['total_krw']:,.0f}원</div>"
            f"<div class=chips>{''.join(f'<span class=chip>{k} <b>{v}</b></span>' for k, v in chips if v)}</div>"
            f"<div class=note>봇 운용금 {cfg.capital_krw / 1e4:,.0f}만원 · 달러 ≈ {usd * rate / 1e4:,.0f}만원 · "
            f"{datetime.fromtimestamp(acct['at'], KST):%H:%M} 기준</div></section>"
            if usd is not None else
            f"<section class='card acct'><div class=big>{sm['total_krw']:,.0f}원</div><div class=note>봇은 이 중 운용금 {cfg.capital_krw:,.0f}원만 씁니다</div></section>")


def _equity_svg(pts: list[float], fx: float) -> str:
    """거래마다의 누적 실현손익(원) 선 그래프."""
    W, H, pl, pr, pt, pb = 360, 140, 4, 70, 10, 18
    vals = [0.0] + [p * fx for p in pts]
    lo, hi = min(vals + [0]), max(vals + [0])
    if hi - lo < 1:
        hi, lo = hi + 1, lo - 1
    X = lambda i: pl + i / max(len(vals) - 1, 1) * (W - pl - pr)   # noqa: E731
    Y = lambda v: pt + (hi - v) / (hi - lo) * (H - pt - pb)          # noqa: E731
    path = " ".join(f"{'M' if i == 0 else 'L'}{X(i):.1f} {Y(v):.1f}" for i, v in enumerate(vals))
    last = vals[-1]
    col = "var(--up)" if last > 0 else "var(--dn)" if last < 0 else "var(--mut)"
    dots = "".join(f"<circle cx='{X(i):.1f}' cy='{Y(v):.1f}' r='3' fill='{'var(--up)' if v >= vals[i - 1] else 'var(--dn)'}' "
                   f"stroke='var(--card)' stroke-width='1.5'><title>{i}번째 거래 후 {v:+,.0f}원</title></circle>"
                   for i, v in enumerate(vals) if i and len(vals) <= 80)
    return (f"<svg viewBox='0 0 {W} {H}' width='100%' role=img aria-label='누적 실현손익'>"
            f"<line x1='{pl}' x2='{W - pr}' y1='{Y(0):.1f}' y2='{Y(0):.1f}' stroke='var(--mut)' stroke-dasharray='3 3'/>"
            f"<text x='{W - pr + 6}' y='{Y(0) + 4:.1f}' font-size='12' fill='var(--mut)'>0원</text>"
            f"<text x='{W - pr + 6}' y='{min(max(Y(last) + 4, 14), H - pb):.1f}' font-size='12' font-weight='700' fill='{col}'>{last / 1e4:+,.1f}만원</text>"
            f"<path d='{path}' fill='none' stroke='{col}' stroke-width='2' stroke-linejoin='round'/>{dots}"
            f"<text x='{pl}' y='{H - 4}' font-size='11' fill='var(--mut)'>첫 거래</text>"
            f"<text x='{W - pr}' y='{H - 4}' font-size='11' fill='var(--mut)' text-anchor='end'>최근 ({len(vals) - 1}건)</text></svg>")


def make_handler(token: str):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path not in ("/", "/data") or not hmac.compare_digest(q.get("k", [""])[0], token):
                self.send_error(404)
                return
            load_dotenv(override=True)   # 실행 중에 .env 가 바뀌어도 최신 설정으로 보여준다
            cfg = config.load()
            mode = q.get("mode", ["ai"])[0]               # 첫 화면은 AI 발굴
            if mode not in MODES and mode not in ("ext", "board", "ai"):
                mode = cfg.mode
            cfg = config.load("paper" if mode in ("ext", "board", "ai") else mode)   # 탭마다 그 모드의 자금·종목 설정으로 보여준다
            if u.path == "/":                              # 어떤 주소(예전 mode=paper 등)로 와도 새 화면: 내 현황 / AI 추천
                view = q.get("view", ["home"])[0]
                ev = webdata.refresh_async("live") if view in ("me", "home") else None   # 잔고는 뒤에서 새로 받고, 화면은 바로 보냄
                if ev is not None and q.get("wait"):
                    ev.wait(8)                                # 화면이 뒤이어 부른 요청: 새 잔고를 조금 기다렸다가
                    ev = None
                try:
                    body = render_ai(config.load("paper"), token, view=view, refresh=ev is not None)
                except Exception as ex:                      # 오류가 나도 흰 화면 대신 무엇이 잘못됐는지 보여준다
                    log.exception("화면 오류")
                    body = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                            "<body style='font-family:system-ui,sans-serif;padding:24px;line-height:1.5'><h3>화면을 만들다 오류가 났어요</h3>"
                            f"<p>{html.escape(type(ex).__name__)}: {html.escape(str(ex))[:300]}</p>"
                            f"<p><a href='/?k={html.escape(token)}&view=picks'>AI 추천 탭</a> · <a href='/?k={html.escape(token)}'>다시 시도</a></p>")
                self._send(body.encode(), "text/html; charset=utf-8")
                return
            if mode == "board":
                if u.path == "/data":
                    sym = q.get("sym", ["SOXL"])[0]
                    sym = sym if sym in board.SYMBOLS else "SOXL"
                    if q.get("what", [""])[0] == "book":
                        data = webdata.board_book(cfg, sym)
                    elif q.get("what", [""])[0] == "plan":
                        tf = q.get("tf", ["5m"])[0]
                        tf = tf if tf in board.TF else "5m"
                        if q.get("ask", [""])[0] != "1":           # 버튼을 누르기 전에는 Claude 를 부르지 않는다
                            data = board.cached_plan(sym, tf) or {"none": True}
                            body, ctype = json.dumps(_tag(data)).encode(), "application/json"
                            self._send(body, ctype)
                            return
                        try:
                            extra = webdata.board_recent(cfg, STORE, sym) if STORE is not None else []
                            data = board.plan(sym, tf, board.analyze(sym, tf, extra), cfg.model)
                        except Exception as ex:
                            data = {"error": f"{type(ex).__name__}: {ex}"[:160]}
                    elif q.get("what", [""])[0] == "long":
                        try:
                            data = board.longterm(sym)
                        except Exception as ex:
                            data = {"error": f"{type(ex).__name__}: {ex}"[:160]}
                    else:
                        tf = q.get("tf", ["5m"])[0]
                        try:
                            extra = webdata.board_recent(cfg, STORE, sym) if STORE is not None else []
                            data = board.analyze(sym, tf if tf in board.TF else "5m", extra)
                        except Exception as ex:
                            data = {"error": f"{type(ex).__name__}: {ex}"[:160], "bars": []}
                    body, ctype = json.dumps(_tag(data)).encode(), "application/json"
                else:
                    body, ctype = render_board(cfg, token).encode(), "text/html; charset=utf-8"
            elif mode == "ext":
                if u.path == "/data":
                    try:
                        span, x = int(q.get("span", ["120"])[0]), float(q.get("x", ["1"])[0])
                    except ValueError:
                        span, x = 120, 1.0
                    data = webdata.ext_chart(cfg, q.get("sym", [cfg.bull])[0], span, STORE, x)
                    adv = data.pop("advice", None)
                    data["advice_html"] = ext_card(adv, cfg) if adv else ""
                    body, ctype = json.dumps(_tag(data)).encode(), "application/json"
                else:
                    body, ctype = render_ext(cfg, token).encode(), "text/html; charset=utf-8"
            elif u.path == "/data":
                state, events, live = webdata.read(cfg, mode)
                try:
                    span = int(q.get("span", ["120"])[0])
                except ValueError:
                    span = 120
                data = webdata.chart(cfg, mode, q.get("sym", [cfg.bull])[0], span, STORE, state, live, events,
                                     q.get("tf", ["1m"])[0])
                body = json.dumps(_tag(data)).encode()
                ctype = "application/json"
            else:
                body = render(cfg, mode, token).encode()
                ctype = "text/html; charset=utf-8"
            self._send(body, ctype)

        def _send(self, body: bytes, ctype: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            """결과 페이지에서 바꿀 수 있는 유일한 설정: 실계좌 장외 거래 켜기/끄기."""
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path != "/toggle" or not hmac.compare_digest(q.get("k", [""])[0], token):
                self.send_error(404)
                return
            mode, ext = q.get("mode", [""])[0], q.get("ext", [""])[0]
            if mode != "live" or ext not in ("on", "off"):
                self.send_error(400)
                return
            load_dotenv(override=True)
            cfg = config.load(mode)
            config.write_override(cfg.data_dir, mode, "ext_trading", ext == "on")
            self.send_response(303)
            self.send_header("Location", f"/?k={token}&mode={mode}")
            self.end_headers()

        def log_message(self, *a):       # 주소에 토큰이 있으므로 접근 로그를 남기지 않는다
            pass
    return H


def main() -> int:
    config.load()
    token = os.getenv("WEB_TOKEN", "").strip()
    if len(token) < 16:
        print("WEB_TOKEN 이 없습니다. './bot web' 으로 설정하세요.")
        return 2
    port = int(os.getenv("WEB_PORT") or 8080)
    global STORE
    import threading
    STORE = webdata.BarStore(os.path.join(config.load().data_dir, "bars_cache.json"))
    base = config.load()
    # 12/9 점검: SOXL/SOXS 엔진이 모든 모드에서 꺼져 있으면, 그 시절 화면(차트·호가·시간외 박스·신호 기록)용 수집 스레드는 안 돌린다.
    # (5초마다 증권사 호가 조회 등 — 쓰지 않는 데이터에 API·CPU 를 쓰고, 실매매 조회와 증권사 연결을 나눠 씀)
    soxl = any(not config.load(m).engine_off for m in base.modes)
    if soxl:
        threading.Thread(target=webdata.collector, args=(STORE, threading.Event()), daemon=True).start()
        threading.Thread(target=webdata.book_recorder, args=(threading.Event(),), daemon=True).start()
    threading.Thread(target=webdata.account_refresher, args=(threading.Event(),), daemon=True).start()
    from . import discover
    threading.Thread(target=discover.loop, args=(lambda: config.load("paper"), threading.Event(), 60, lambda: config.load("live")),
                     daemon=True).start()
    threading.Thread(target=discover.news_loop, args=(lambda: config.load("paper"), threading.Event(), lambda: config.load("live")),
                     daemon=True).start()
    threading.Thread(target=discover.fomc_loop, args=(lambda: config.load("paper"), threading.Event(), lambda: config.load("live")),
                     daemon=True).start()
    from . import discover_kr
    threading.Thread(target=discover_kr.loop, args=(lambda: config.load("paper"), threading.Event(), 60, lambda: config.load("live")),
                     daemon=True).start()
    threading.Thread(target=discover_kr.news_loop, args=(lambda: config.load("paper"), threading.Event(), lambda: config.load("live")),
                     daemon=True).start()
    from . import filings          # 12/24: 나쁜 공시 종목 목록 하루 한 번 (국내 유상증자·CB, 미국 실적 쇼크)
    threading.Thread(target=filings.loop, args=(lambda: config.load("paper"), threading.Event()), daemon=True).start()
    from . import adapt            # 12/24: 자기 점검 — 끝난 거래 성적으로 방식별 금액 배수 조절 + AI 에 지난 성적 보여 줌
    threading.Thread(target=adapt.loop, args=(lambda: config.load("paper"), threading.Event()), daemon=True).start()
    board.REC = board.Recorder(config.load("paper").data_dir)
    if soxl:
        from . import signals as sigbook
        threading.Thread(target=sigbook.labeler, args=(STORE, lambda: config.load().modes, config.load, threading.Event()),
                         daemon=True).start()
        threading.Thread(target=board.REC.loop, args=(threading.Event(), lambda s_: webdata.board_recent(config.load("paper"), STORE, s_)),
                         daemon=True).start()
        threading.Thread(target=board.warmer, args=(threading.Event(), lambda s_: webdata.board_recent(config.load("paper"), STORE, s_)),
                         daemon=True).start()
        pc = config.load("paper")
        threading.Thread(target=extbox.history_refresher, args=(pc.bull, webdata.ext_hist_path(pc), threading.Event()),
                         daemon=True).start()
    print(f"결과 페이지: 포트 {port}")
    ThreadingHTTPServer(("0.0.0.0", port), make_handler(token)).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
