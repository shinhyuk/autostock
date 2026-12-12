"""분할 매수·분할 매도가 지금 실계좌 규칙보다 나은가 (12/12 사용자 요청).
자료·이벤트는 exits.py 와 같음: 미국 일봉 2015~2026, 전일 +5% & 거래량 2.5배 & $2 이상인 날.
진입: 다음 날 시가. 비용: 사고팔 때마다 거래 금액의 0.25% (왕복 0.5%).
기본 규칙 = 지금 봇: 첫 손절 3×ATR(8~25%), 최고 종가 - 4×ATR 추적 매도, 최대 84거래일.
수익률은 '그 종목에 배정한 돈 전체' 기준 (분할 매수에서 안 산 절반은 현금으로 0%).
같은 날 손절·목표가 둘 다 닿으면 손절 먼저(보수적). 생존 편향 있음(망한 종목 빠짐).
포트폴리오: 날마다 현금·보유를 따라가며, 새 이벤트마다 자산의 10%(현금 있는 만큼, 최대 약 10종목 동시) 배정, 평가액 기준 최대 낙폭.
사용: python scale_exits.py <일봉 폴더>"""
import os, sys, datetime as dt
import numpy as np
sys.path.insert(0, os.path.dirname(__file__))
from exits import events

K, S0, DAYS, SMIN, SMAX, FEE = 4.0, 3.0, 84, 0.08, 0.25, 0.25


def sim(e, buy="once", X=None, sell="trail", T=None, be=False):
    """buy: once | confirm(절반 → 종가가 +X% 넘으면 나머지 절반, 10일 안) | dip(절반 → -X% 내려오면 나머지 절반, 10일 안)
    sell: trail | half(+T% 에서 절반 팔고 나머지 추적; be=True 면 남은 절반 손절을 본전으로)."""
    r, i = e["r"], e["i"]
    j0 = i + 1
    if j0 >= len(r):
        return None
    px = r[j0][1]
    a = e["atr"] * px
    sp = min(max(S0 * e["atr"], SMIN), SMAX)
    stop = px * (1 - sp)
    held = 1.0 if buy == "once" else 0.5                  # 산 비중 (배정 금액 대비)
    cost = held * px                                      # 산 돈 합계 (배정 금액 1 = px 기준)
    cash = 1.0 - held                                     # 배정 금액 중 남은 현금 (px 단위 비율)
    out = -held * FEE / 100                               # 실현 손익 (배정 금액 대비 비율)
    hi, part, add_done = px, False, buy == "once"
    path = []                                             # (날짜, 배정 금액 대비 가치) — 포트폴리오 계산용
    for d, j in enumerate(range(j0, min(j0 + DAYS, len(r)))):
        o, h, l, c = r[j][1], r[j][2], r[j][3], r[j][4]
        if j == j0:
            o = px
        # 손절
        if o <= stop or l <= stop:
            fill = o if o <= stop else stop
            out += held * (fill / px) - cost / px - held * (fill / px) * FEE / 100
            path.append((r[j][0], 1 + out))
            return out * 100, d + 1, path
        # 분할 매도: 목표 닿으면 절반
        if sell == "half" and not part and h >= px * (1 + T / 100):
            fill = max(o, px * (1 + T / 100))
            q = held / 2
            avg = cost / held
            out += q * fill / px - q * avg / px - q * fill / px * FEE / 100
            cost -= q * avg; held -= q; part = True
            if be:
                stop = max(stop, avg)
        # 추적
        hi = max(hi, c)
        stop = max(stop, hi - K * a)
        # 분할 매수 (종가에)
        if not add_done and d < 10:
            if (buy == "confirm" and c >= px * (1 + X / 100)) or (buy == "dip" and c <= px * (1 - X / 100) and c > stop):
                q = cash
                held += q; cost += q * c; cash = 0.0; add_done = True
                out -= q * (c / px) * FEE / 100
                if buy == "dip":
                    pass                                  # 손절은 첫 매수 기준 그대로
        if not add_done and d >= 10:
            add_done = True                               # 10일 안에 조건 안 오면 나머지는 안 삼
        path.append((r[j][0], 1 + out + held * c / px - cost / px))
    jl = min(j0 + DAYS, len(r)) - 1
    c = r[jl][4]
    out += held * c / px - cost / px - held * c / px * FEE / 100
    path.append((r[jl][0], 1 + out))
    return out * 100, DAYS, path


def portfolio(paths, frac=0.10):
    """날마다: 끝난 거래 정리 → 새 이벤트에 자산의 frac(현금 있는 만큼) 배정 → 평가액. 연 수익률·최대 낙폭(평가 기준)."""
    day = lambda t: t // 86400
    start = {}
    for k, p in enumerate(paths):
        start.setdefault(day(p[0][0]), []).append(k)
    days = sorted({day(t) for p in paths for t, _ in p})
    cash, open_, eq_hist = 1.0, {}, []
    idx = {k: {day(t): v for t, v in p} for k, p in enumerate(paths)}
    last = {}
    for d in days:
        for k in start.get(d, []):                        # 진입 (그날 시가) — 평가액은 전날 기준
            eq = cash + sum(a * last.get(k2, 1.0) for k2, a in open_.items())
            a = min(frac * eq, cash)
            if a > eq * 0.01:
                open_[k] = a; cash -= a
        for k in list(open_):
            if d in idx[k]:
                last[k] = idx[k][d]
            if d >= day(paths[k][-1][0]):                 # 끝
                cash += open_.pop(k) * last.get(k, 1.0)
        eq_hist.append(cash + sum(a * last.get(k, 1.0) for k, a in open_.items()))
    eq = np.array(eq_hist)
    mdd = (eq / np.maximum.accumulate(eq) - 1).min() * 100
    yrs = (days[-1] - days[0]) / 365.25
    return eq[-1], mdd, (eq[-1] ** (1 / yrs) - 1) * 100


def main(folder):
    E = [e for e in events(folder) if e["i"] + 1 < len(e["r"])]
    early = [k for k, e in enumerate(E) if e["year"] <= 2020]
    late = [k for k, e in enumerate(E) if e["year"] >= 2021]
    print(f"이벤트 {len(E)}개 · {len({e['sym'] for e in E})}종목 · 다음 날 시가 진입 · 첫 손절 3×ATR · 추적 4×ATR · 최대 84일\n")
    print(f"{'규칙':<40} {'승률':>4} {'평균':>7} {'중간':>7} {'하위10%':>7} {'상위10%':>7} {'편차':>5} {'평균/편차':>7} {'보유':>5} | "
          f"{'15~20':>6} {'21~26':>6} | 10%씩 복리: 연 {'':>1} 최대낙폭")
    rows = [("지금 규칙 (한 번에 사고 추적 매도)", {}),
            ("분할 매수: 절반 → +3% 확인 뒤 절반", dict(buy="confirm", X=3)),
            ("분할 매수: 절반 → +5% 확인 뒤 절반", dict(buy="confirm", X=5)),
            ("분할 매수: 절반 → -5% 내리면 절반(물타기)", dict(buy="dip", X=5)),
            ("분할 매수: 절반 → -10% 내리면 절반(물타기)", dict(buy="dip", X=10)),
            ("분할 매도: +10% 에서 절반", dict(sell="half", T=10)),
            ("분할 매도: +15% 에서 절반", dict(sell="half", T=15)),
            ("분할 매도: +20% 에서 절반", dict(sell="half", T=20)),
            ("분할 매도: +30% 에서 절반", dict(sell="half", T=30)),
            ("분할 매도: +15% 절반 + 나머지 본전 손절", dict(sell="half", T=15, be=True)),
            ("둘 다: +3% 확인 매수 + +15% 절반 매도", dict(buy="confirm", X=3, sell="half", T=15)),
            ("둘 다: +3% 확인 + +15% 절반 + 본전 손절", dict(buy="confirm", X=3, sell="half", T=15, be=True))]
    for name, kw in rows:
        out = [sim(e, **kw) for e in E]
        v = np.array([x[0] for x in out]); days = np.mean([x[1] for x in out])
        eq, mdd, cagr = portfolio([x[2] for x in out])
        print(f"{name:<40} {np.mean(v > 0) * 100:3.0f}% {v.mean():+6.2f}% {np.median(v):+6.2f}% {np.percentile(v, 10):+6.1f}% "
              f"{np.percentile(v, 90):+6.1f}% {v.std():5.1f} {v.mean() / v.std():7.3f} {days:4.0f}일 | "
              f"{v[early].mean():+5.2f} {v[late].mean():+5.2f} | {cagr:+5.1f}% {mdd:6.1f}%")


if __name__ == "__main__":
    main(sys.argv[1])
