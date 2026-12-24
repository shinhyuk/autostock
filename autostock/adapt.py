"""봇 자기 점검·적응 (12/24 사용자: '매일 보면서 전략을 다듬고 개선해 나가도록 해. 내가 별도로 지시하지 않더라도').

30분마다 실계좌 AI 매매 기록(data/discover_live, data/discover_kr_live 의 trades.jsonl)을 다시 읽어, 바뀐 게 있으면:
  1. 성적표: 최근 90일 끝난 거래를 시장(미국·국내) × 방식(장전 추천 · 속보 매수)으로 나눠 이긴 비율·평균·t값.
  2. 금액 배수 (근거가 쌓일 때만, 정해진 세 단계 안에서):
       거래 MIN_N(12)번 이상이고 평균이 확실히 나쁘면(t ≤ -1.0) 0.5배 · 확실히 좋으면(t ≥ 1.5, 평균 +1% 이상) 1.25배 · 아니면 1배.
       몇 번 운 좋게/나쁘게 끝난 것으로 흔들리지 않도록 표본 수와 t값을 같이 봄. 0배(끄기)는 하지 않음 — 끄기는 사람이 정함.
  3. AI 가 다음 추천 때 보는 '최근 내 성적' (방식별 성적, 크게 이긴·진 거래와 이유) → 같은 실수를 덜 하게.
  4. 바뀐 날은 data/adapt/log.jsonl 에 남기고 화면 '봇 자기 점검' 카드에 보여 줌.
FOLDER 가 None 이면(서버 밖·시험) 모두 1배, 요약 없음.
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from datetime import datetime, timedelta

log = logging.getLogger("adapt")
FOLDER: str | None = None
BOOKS = {"us": "discover_live", "kr": "discover_kr_live"}
DAYS, MIN_N = 90, 12
LOW, HIGH = 0.5, 1.25
SRC = {"pick": "장전 추천", "news": "속보 매수"}
MKT = {"us": "미국", "kr": "국내"}


def source(thesis: str | None) -> str:
    return "news" if (thesis or "").startswith("[속보") else "pick"


def _read(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
    except (FileNotFoundError, ValueError):
        return []


def closed(data_dir: str, market: str, now: datetime, days: int = DAYS) -> list[dict]:
    """끝난 거래 [{symbol, pnl, src, conf, why, entry_ts, ts}] (최근 days 일). 예전 기록(이유 없음)은 바로 앞 'queue' 기록에서 찾음."""
    rows = _read(os.path.join(data_dir, BOOKS[market], "trades.jsonl"))
    cut = now - timedelta(days=days)
    last_q: dict[str, dict] = {}
    out = []
    for r in rows:
        if r.get("kind") == "queue":
            last_q[r.get("symbol")] = r
        if r.get("kind") != "sell" or r.get("pnl_pct") is None:
            continue
        try:
            ts = datetime.fromisoformat(r["ts"])
        except (KeyError, ValueError):
            continue
        if ts.tzinfo and now.tzinfo and ts < cut:
            continue
        q = last_q.get(r.get("symbol")) or {}
        thesis = r.get("thesis") if r.get("thesis") is not None else q.get("why")
        out.append({"symbol": r.get("symbol"), "pnl": float(r["pnl_pct"]), "src": source(thesis),
                    "conf": r.get("conf", q.get("confidence")), "why": r.get("why", ""), "thesis": (thesis or "")[:60],
                    "entry_ts": r.get("entry_ts"), "ts": r["ts"]})
    return out


def grade(trades: list[dict]) -> dict:
    n = len(trades)
    if not n:
        return {"n": 0, "win": 0, "avg": 0.0, "t": 0.0, "mult": 1.0, "why": "아직 끝난 거래 없음"}
    x = [t["pnl"] for t in trades]
    avg = sum(x) / n
    sd = math.sqrt(sum((v - avg) ** 2 for v in x) / (n - 1)) if n > 1 else 0.0
    t = avg / (sd / math.sqrt(n)) if sd > 0 else 0.0
    win = sum(v > 0 for v in x)
    if n < MIN_N:
        mult, why = 1.0, f"거래 {n}번 · {MIN_N}번 쌓이기 전에는 그대로"
    elif t <= -1.0:
        mult, why = LOW, f"{n}번 평균 {avg:+.1f}% (t {t:.1f}) → 확실히 나쁨 → 금액 절반"
    elif t >= 1.5 and avg >= 1.0:
        mult, why = HIGH, f"{n}번 평균 {avg:+.1f}% (t {t:.1f}) → 확실히 좋음 → 금액 1.25배"
    else:
        mult, why = 1.0, f"{n}번 평균 {avg:+.1f}% (t {t:.1f}) → 아직 판단 보류"
    return {"n": n, "win": win, "avg": round(avg, 2), "t": round(t, 2), "mult": mult, "why": why}


def review(data_dir: str, now: datetime) -> dict:
    st = {"updated": now.isoformat(), "seg": {}, "brief": {}}
    for m in BOOKS:
        tr = closed(data_dir, m, now)
        lines = []
        for s in SRC:
            g = grade([t for t in tr if t["src"] == s])
            st["seg"][f"{m}:{s}"] = g
            if g["n"]:
                lines.append(f"- {SRC[s]}: {g['n']}번 중 {g['win']}번 이익, 평균 {g['avg']:+.1f}% → {g['why'].split('→')[-1].strip()}")
        if tr:
            best = sorted(tr, key=lambda t: -t["pnl"])[:3]
            worst = sorted(tr, key=lambda t: t["pnl"])[:3]
            fmt = lambda t: f"{t['symbol']} {t['pnl']:+.1f}% ({t['why'][:20]}; 산 이유: {t['thesis'][:40]})"   # noqa: E731
            st["brief"][m] = (f"[최근 {DAYS}일 이 봇의 실계좌 {MKT[m]} AI 매매 성적 — 같은 실수를 반복하지 말 것]\n" + "\n".join(lines)
                              + "\n- 크게 진 거래: " + " / ".join(fmt(t) for t in worst if t["pnl"] < 0)
                              + "\n- 크게 이긴 거래: " + " / ".join(fmt(t) for t in best if t["pnl"] > 0) + "\n")
    return st


def _path(name: str) -> str | None:
    return os.path.join(FOLDER, name) if FOLDER else None


def state() -> dict:
    p = _path("state.json")
    if not p:
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def mult(market: str, thesis: str | None) -> float:
    """실계좌 매수 금액에 곱할 배수 (자료 없으면 1)."""
    g = (state().get("seg") or {}).get(f"{market}:{source(thesis)}") or {}
    try:
        return min(max(float(g.get("mult", 1.0)), LOW), HIGH)
    except (TypeError, ValueError):
        return 1.0


def brief(market: str) -> str:
    return (state().get("brief") or {}).get(market, "")


def save(st: dict) -> list[str]:
    """저장하고, 배수가 바뀐 구간을 돌려줌 (기록용)."""
    old = state()
    changed = [f"{MKT[k.split(':')[0]]} {SRC[k.split(':')[1]]}: {(old.get('seg') or {}).get(k, {}).get('mult', 1.0)}배 → {g['mult']}배 ({g['why']})"
               for k, g in st["seg"].items() if (old.get("seg") or {}).get(k, {}).get("mult", 1.0) != g["mult"]]
    os.makedirs(FOLDER, exist_ok=True)
    tmp = _path("state.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, _path("state.json"))
    if changed:
        with open(_path("log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": st["updated"], "changed": changed}, ensure_ascii=False) + "\n")
    return changed


def history(n: int = 10) -> list[dict]:
    p = _path("log.jsonl")
    return _read(p)[-n:] if p else []


def card_html(e) -> str:
    """화면 '봇 자기 점검' 카드: 방식별 성적·금액 배수, 최근에 스스로 바꾼 것."""
    st = state()
    if not st:
        return ""
    rows = ""
    for k, g in (st.get("seg") or {}).items():
        m, s_ = k.split(":")
        tone = "loss" if g["mult"] < 1 else "win" if g["mult"] > 1 else ""
        rows += (f"<div class=it><div class=l><b>{MKT[m]} · {SRC[s_]}</b><div class=s>{e(g['why'])}"
                 + (f" · 이긴 비율 {g['win']}/{g['n']}" if g["n"] else "") + "</div></div>"
                 f"<div class=r><span class='bd {tone}'>금액 {g['mult']}배</span></div></div>")
    hist = "".join(f"<div class=s>{e(h['ts'][:10])} · {e(c)}</div>" for h in reversed(history(5)) for c in h.get("changed", []))
    return ("<h2>봇 자기 점검</h2><section class='card lst'>"
            f"<div class=it><div class=s>최근 {DAYS}일 실계좌 AI 매매의 끝난 거래를 방식별로 채점해, 확실히 나쁜 방식은 금액을 줄이고 "
            f"좋은 방식은 늘림 ({MIN_N}번 이상 쌓인 뒤에만). AI 는 추천할 때 이 성적과 크게 진 거래를 같이 봄.</div></div>"
            + rows + (f"<div class=it><div class=l><b>최근에 스스로 바꾼 것</b>{hist}</div></div>" if hist else "") + "</section>")


def loop(cfg_fn, stop, every: int = 1800):
    global FOLDER
    from . import discover as us
    from .market_hours import KST
    sig = None
    while not stop.is_set():
        try:
            cfg = cfg_fn()
            FOLDER = os.path.join(cfg.data_dir, "adapt")
            files = [os.path.join(cfg.data_dir, b, "trades.jsonl") for b in BOOKS.values()]
            now = datetime.now(KST)
            new_sig = (now.date().isoformat(), tuple(os.path.getmtime(f) if os.path.exists(f) else 0 for f in files))
            if new_sig != sig:
                st = review(cfg.data_dir, now)
                changed = save(st)
                sig = new_sig
                for c in changed:
                    log.info("자기 점검: %s", c)
            seg = state().get("seg") or {}
            n = sum(g.get("n", 0) for g in seg.values())
            odd = [f"{MKT[k.split(':')[0]]} {SRC[k.split(':')[1]]} {g['mult']}배" for k, g in seg.items() if g.get("mult", 1) != 1]
            us.beat(cfg.data_dir, "adapt", f"최근 {DAYS}일 끝난 거래 {n}번 점검 · " + (", ".join(odd) if odd else "금액 배수 모두 1배"))
        except Exception as e:
            log.warning("자기 점검 실패: %s", e)
        stop.wait(every)
