"""라오어 무한매수법 백테스트 (12/15 사용자: '라오어의 무한매수법 적용해봐').

규칙 (원조 V1 + 소진 시 두 가지 처리):
  - 사이클 시작 때 가진 돈을 40등분 (1회분 u).
  - 첫날: u 를 종가에 삼.
  - 매일 종가에: 0.5u 는 '큰수 LOC'(사실상 종가에 항상 체결), 0.5u 는 '평단 LOC'(종가 ≤ 평단일 때만).
  - 매일 장중: 평단 × 1.10 지정가로 전량 매도 (시가가 이미 위면 시가에 체결). 팔면 그날 종가에 새 사이클.
  - 40회분을 다 쓰면(소진):
      hold    — 더 사지 않고 +10% 매도만 기다림
      quarter — 쿼터손절: 보유의 1/4 을 종가에 팔고, 그 돈을 10등분해 계속 매수 (평단 유지)
  - 수수료·환전 제외 편도 0.25% (한국투자증권 온라인 기본 수수료 수준).
비교: 같은 종목 그냥 보유, QQQ 보유, 지금 봇의 핵심 ETF 전략 (autostock/core.py 규칙 그대로, SGOV 대신 SHY).
기간: (가) 상장 후 실제 가격 2010~2026-12, (나) 상장 전을 1배 × 3 − 연 3% 로 이어 붙인 2000~2026 (닷컴 붕괴 포함).
실행: python research/infinite_buy.py <ohlc 폴더>
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from autostock import core  # noqa: E402

FEE = 0.0025


def load(folder, sym):
    return {d: (o, h, lo, c) for d, o, h, lo, c in json.load(open(os.path.join(folder, f"ohlc_{sym}.json")))}


def synth(lev: dict, base: dict, days: list[str], k=3.0, drag=0.03):
    """상장 전은 기초지수 일간 등락 × 3 − 연 drag 로 만든 OHLC, 상장 후는 실제."""
    out, prev_c = {}, None
    first = min(lev)
    bd = [d for d in days if d in base]
    for i, d in enumerate(bd):
        if d >= first:
            if prev_c is not None and d == first:
                f = prev_c / lev[d][3] if False else 1.0
            out[d] = lev[d]
            continue
        if i == 0:
            prev_c = 100.0
            out[d] = (prev_c,) * 4
            continue
        pb = base[bd[i - 1]][3]
        o, h, lo, c = base[d]
        m = lambda x: prev_c * (1 + k * (x / pb - 1) - drag / 252)   # noqa: E731
        out[d] = (m(o), max(m(h), m(o), m(c)), min(m(lo), m(o), m(c)), m(c))
        prev_c = out[d][3]
    # 상장일에 이어 붙이기: 상장 전 가격을 상장 첫날 종가에 맞춰 비율 조정
    pre = [d for d in out if d < first]
    if pre:
        lastpre = out[pre[-1]][3]
        f = lev[first][0] / lastpre
        for d in pre:
            out[d] = tuple(x * f for x in out[d])
    return out


def infinite(P: dict, days: list[str], n=40, tgt=0.10, mode="quarter"):
    cash, sh, basis = 1.0, 0.0, 0.0
    C = u = spent = 0.0
    eq, cycles, start_i, exhausted, in_mkt = [], [], None, 0, 0
    exh_flag = False
    for i, d in enumerate(days):
        o, h, lo, c = P[d]
        if sh > 0:
            avg = basis / sh
            t = avg * (1 + tgt)
            if h >= t:
                px = max(o, t)
                cash += sh * px * (1 - FEE)
                cycles.append({"days": i - start_i, "ret": sh * px * (1 - FEE) / basis - 1, "exh": exh_flag})
                sh = basis = 0.0
        if sh == 0:                                       # 새 사이클
            C, spent, exh_flag = cash, 0.0, False
            u = C / n
            b = min(u, cash)
            sh, basis, cash, spent, start_i = b * (1 - FEE) / c, b, cash - b, b, i
        else:
            avg = basis / sh
            if spent < C - 1e-12 and cash > 1e-12:
                b = 0.5 * u + (0.5 * u if c <= avg else 0.0)
                b = min(b, C - spent, cash)
                sh += b * (1 - FEE) / c
                basis += b
                cash -= b
                spent += b
            else:
                if not exh_flag:
                    exhausted += 1
                    exh_flag = True
                if mode == "quarter":
                    q = sh / 4
                    cash += q * c * (1 - FEE)
                    basis *= 0.75
                    sh -= q
                    C, spent, u = spent + cash, spent, cash / 10
        in_mkt += sh > 0
        eq.append(cash + sh * c)
    return np.array(eq), {"cycles": len(cycles), "avg_days": float(np.mean([x["days"] for x in cycles])) if cycles else 0,
                          "max_days": max([x["days"] for x in cycles] + [0]), "exhausted": exhausted,
                          "loss_cycles": sum(x["ret"] < 0 for x in cycles), "in_mkt": in_mkt / len(days)}


def hold(P, days):
    c0 = P[days[0]][3]
    return np.array([P[d][3] / c0 for d in days])


def core_strategy(Q, L, S, days, warm):
    """autostock/core.py 규칙 그대로: 종가 신호 → 그 종가에 비중 조정, 바뀐 비중 × 편도 0.1%."""
    eq, v, w, e = [], 1.0, {"SGOV": 1.0}, 0.0
    qc = [Q[d][3] for d in warm]
    for i, d in enumerate(days):
        if i:
            p = days[i - 1]
            r = {"QQQ": Q[d][3] / Q[p][3] - 1, "TQQQ": L[d][3] / L[p][3] - 1,
                 "SGOV": (S[d][3] / S[p][3] - 1) if d in S and p in S else 0.0}
            v *= 1 + sum(w.get(k, 0) * r[k] for k in r)
        qc.append(Q[d][3])
        sig = core.signal(qc[-260:], e)
        e = sig["e"]
        nw = core.weights(e)
        turn = sum(abs(nw.get(k, 0) - w.get(k, 0)) for k in set(nw) | set(w))
        v *= 1 - turn * 0.001
        w = nw
        eq.append(v)
    return np.array(eq)


def stats(eq, days):
    yrs = (np.datetime64(days[-1]) - np.datetime64(days[0])).astype(int) / 365.25
    peak = np.maximum.accumulate(eq)
    return {"cagr": (eq[-1] / eq[0]) ** (1 / yrs) - 1, "mdd": float((eq / peak - 1).min()), "x": eq[-1] / eq[0]}


def yearly(eq, days):
    out, prev = {}, eq[0]
    for y in sorted({d[:4] for d in days}):
        idx = [i for i, d in enumerate(days) if d[:4] == y]
        out[y] = eq[idx[-1]] / prev - 1
        prev = eq[idx[-1]]
    return out


if __name__ == "__main__":
    F = sys.argv[1]
    Q, T, X, SX, SH = (load(F, s) for s in ("QQQ", "TQQQ", "SOXL", "SOXX", "SHY"))
    allq = sorted(Q)
    out = {}
    for label, start in (("2010~2026 (실제 가격)", "2010-03-11"), ("2000~2026 (닷컴 붕괴 포함, 상장 전 합성)", "2001-07-16")):
        Ts = synth(T, Q, allq)
        Xs = synth(X, SX, allq)
        days = [d for d in allq if d >= start and d in Ts and d in Xs]
        warm = [d for d in allq if d < start][-260:]
        res = {}
        for sym, P in (("TQQQ", Ts), ("SOXL", Xs)):
            for mode in ("quarter", "hold"):
                eq, info = infinite(P, days, mode=mode)
                res[f"무한매수 {sym} ({'쿼터손절' if mode == 'quarter' else '소진 후 보유'})"] = (eq, info)
            res[f"{sym} 그냥 보유"] = (hold(P, days), None)
        res["QQQ 그냥 보유"] = (hold(Q, days), None)
        res["핵심 ETF 전략 (지금 봇)"] = (core_strategy(Q, Ts, SH, days, warm), None)
        print(f"\n== {label}: {days[0]} ~ {days[-1]}")
        out[label] = {"days": days[::5] + [days[-1]], "rows": {}}
        for k, (eq, info) in res.items():
            s = stats(eq, days)
            extra = (f"  사이클 {info['cycles']}번(평균 {info['avg_days']:.0f}일, 최장 {info['max_days']}일) 소진 {info['exhausted']}번 "
                     f"손실사이클 {info['loss_cycles']} 투자중 {info['in_mkt']*100:.0f}%" if info else "")
            print(f"{k:28s} 연 {s['cagr']*100:+6.1f}%  최대낙폭 {s['mdd']*100:6.1f}%  {s['x']:8.1f}배{extra}")
            out[label]["rows"][k] = {**s, "info": info, "eq": [float(x) for x in eq[::5]] + [float(eq[-1])],
                                     "yearly": yearly(eq, days)}
    json.dump(out, open(os.path.join(F, "infinite_out.json"), "w"), ensure_ascii=False)
