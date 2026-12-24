"""world_bt.py 에서 핵심 규칙을 이긴 후보들이 진짜인지 확인 (12/24).
  - 기간을 1994 ~ 2026 으로 늘림: QQQ 상장(1999-03) 전은 나스닥100 지수(^NDX, 배당 빠짐) 수익률로 이어 붙임 → 닷컴 거품·붕괴 포함.
  - TQQQ 상장 전은 3 × QQQ − 2 × 단기금리 − 연 0.95% (빌린 돈 이자 + 보수. 금리 5% 인 90년대엔 연 11% 비용).
  - 구간: 94~06 / 07~16 / 17~26 따로. 비용 0.1%·0.3%, 하루 늦게.
  - 값 바꿔 보기: 이동평균 길이, 골든크로스 길이, 변동성 목표, 안전 자산.
사용: python research/world_core.py <일봉 폴더>"""
import sys, os, math
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import world_bt as W

T0 = pd.Timestamp("1994-01-03")
CUTS = [("94~06", "1994-01-01", "2007-01-01"), ("07~16", "2007-01-01", "2017-01-01"), ("17~26", "2017-01-01", "2027-01-01")]


def long_series(C, R, cash):
    """QQQ·TQQQ 를 1993 부터 이어 붙인 수익률."""
    q = R["QQQ"].where(C["QQQ"].notna() & C["QQQ"].shift().notna(), R["^NDX"])
    t_syn = 3 * q - 2 * cash - 0.0095 / 252
    t = R["TQQQ"].where(C["TQQQ"].notna() & C["TQQQ"].shift().notna(), t_syn)
    R2 = R.copy()
    R2["QQQ"], R2["TQQQ"] = q.fillna(0), t.fillna(0)
    px = (1 + R2["QQQ"]).cumprod()
    return R2, px


def vt_rule(px, trend="sma", n=200, fast=50, target=0.35, cap=3.0, step=0.3, vwin=20, band=0.0, safe=None, C=None, lb=126):
    """core.signal 과 같은 계산을 추세 조건만 바꿔서. trend: sma(가격>n일선) / gc(fast일선>n일선) / both / none.
    safe: 추세 아래일 때 들 자산 후보 (lb 일 수익 1등, 0 이하면 현금)."""
    p = px.values
    sma = px.rolling(n).mean().values
    f = px.rolling(fast).mean().values
    r = px.pct_change().values
    vol = pd.Series(r).rolling(vwin).std(ddof=0).values * math.sqrt(252)
    cols = ["QQQ", "TQQQ"] + (safe or [])
    Wt = pd.DataFrame(np.nan, px.index, cols)
    e, last, up = 0.0, None, False
    for i in range(max(n, vwin) + 1, len(p)):
        if trend == "sma":
            up = p[i] > sma[i] * (1 + band) if not up else p[i] > sma[i] * (1 - band)
        elif trend == "gc":
            up = f[i] > sma[i]
        elif trend == "both":
            up = p[i] > sma[i] and f[i] > sma[i]
        else:
            up = True
        raw = min(cap, target / max(vol[i], 1e-3)) if up else 0.0
        if not (up and e > 0 and abs(raw - e) <= step):
            e = raw
        if e <= 0:
            row = {}
        elif e <= 1:
            row = {"QQQ": round(e, 4)}
        else:
            t = (e - 1) / 2
            row = {"TQQQ": round(t, 4), "QQQ": round(1 - t, 4)}
        if safe and e <= 0:
            row = W.risk_off_pick(C, i, safe, lb)
        if row != last:
            Wt.iloc[i] = [row.get(c, 0.0) for c in cols]
            last = row
    return Wt


def binary(px, s, trend="gc", n=200, fast=50):
    sma, f = px.rolling(n).mean(), px.rolling(fast).mean()
    up = (f > sma) if trend == "gc" else (px > sma)
    return W._daily(up.astype(float).values, px.index, s)


def main(folder):
    C, O, R, cash = W.load(folder)
    R2, px = long_series(C, R, cash)
    rows = []

    def run(name, Wt, start=T0):
        s, to = W.simulate(R2, cash, Wt, start)
        s1, _ = W.simulate(R2, cash, Wt, start, lag=2)
        s3, _ = W.simulate(R2, cash, Wt, start, cost=0.003)
        st = W.stats(s)
        cuts = []
        for _, a, b in CUTS:
            x = s[(s.index >= a) & (s.index < b)]
            cuts.append(W.stats(x / x.iloc[0])["cagr"] if len(x) > 100 else float("nan"))
        rows.append((name, st, cuts, W.stats(s1)["cagr"], W.stats(s3)["cagr"], to))
        print(f"  {name}: {st['cagr'] * 100:+.1f}%", file=sys.stderr)

    # 확인: 같은 계산이 core_rule(실제 봇 코드)과 같은지 (2007~)
    a, _ = W.simulate(R2, cash, vt_rule(px), W.START)
    C2 = C.copy()
    C2["QQQ"] = px
    b, _ = W.simulate(R2, cash, W.core_rule(C2), W.START)
    print(f"검산: vt_rule {W.stats(a)['cagr'] * 100:+.2f}% vs core_rule {W.stats(b)['cagr'] * 100:+.2f}%", file=sys.stderr)
    a, _ = W.simulate(R2, cash, vt_rule(px, "gc"), W.START)
    b, _ = W.simulate(R2, cash, W.core_rule(C2, fast=50), W.START)
    print(f"검산 (12/24 봇 골든크로스): vt_rule {W.stats(a)['cagr'] * 100:+.2f}% vs core_rule {W.stats(b)['cagr'] * 100:+.2f}%", file=sys.stderr)

    run("QQQ 그냥 보유", W.hold(C, {"QQQ": 1}, "Y"))
    run("★ 지금 핵심 규칙 (가격>200일선, 변동성 35%)", vt_rule(px))
    for n in (100, 150, 250):
        run(f"  핵심 규칙 · 가격>{n}일선", vt_rule(px, n=n))
    run("  핵심 규칙 · 가격>200일선 ±3% 밴드", vt_rule(px, band=0.03))
    for t in (0.25, 0.30, 0.40, 0.45):
        run(f"  핵심 규칙 · 변동성 {int(t * 100)}%", vt_rule(px, target=t))
    run("핵심 규칙 · 추세 = 골든크로스 50/200", vt_rule(px, "gc"))
    for fa, n in ((20, 100), (30, 150), (50, 150), (50, 250), (100, 200), (20, 200)):
        run(f"  핵심 규칙 · 골든크로스 {fa}/{n}", vt_rule(px, "gc", n=n, fast=fa))
    run("핵심 규칙 · 가격>200일선 그리고 골든크로스", vt_rule(px, "both"))
    run("골든크로스 50/200 → TQQQ 100%", binary(px, "TQQQ"))
    for fa, n in ((20, 100), (30, 150), (50, 150), (50, 250), (100, 200)):
        run(f"  골든크로스 {fa}/{n} → TQQQ 100%", binary(px, "TQQQ", n=n, fast=fa))
    run("가격>200일선 → TQQQ 100%", binary(px, "TQQQ", "sma"))
    run("골든크로스 50/200 → QQQ 100%", binary(px, "QQQ"))
    for lb in (63, 126, 252):
        run(f"핵심 규칙 + 하락 땐 TLT·GLD ({lb}일 수익 1등)", vt_rule(px, safe=["TLT", "GLD"], C=C, lb=lb))
    run("핵심 규칙 + 하락 땐 TLT 만 (오를 때)", vt_rule(px, safe=["TLT"], C=C))
    run("핵심 규칙 + 하락 땐 GLD 만 (오를 때)", vt_rule(px, safe=["GLD"], C=C))
    run("핵심 규칙 + 하락 땐 IEF·GLD", vt_rule(px, safe=["IEF", "GLD"], C=C))
    run("핵심 규칙 · 골든크로스 + 하락 땐 TLT·GLD", vt_rule(px, "gc", safe=["TLT", "GLD"], C=C))

    print(f"\n기간 1994-01 ~ 2026-12 · QQQ 상장 전은 나스닥100 지수 · TQQQ 상장 전은 3배 − 2×금리 − 0.95% · 편도 0.1%\n")
    print(f"{'전략':<44}{'연수익':>7}{'최대낙폭':>8}{'샤프':>6}{'최악해':>7} |" + "".join(f"{c[0]:>7}" for c in CUTS) + f" |{'늦게':>7}{'비용↑':>7}{'회전':>6}")
    for name, st, cuts, late, c3, to in rows:
        print(f"{name:<44}{st['cagr'] * 100:+6.1f}%{st['mdd'] * 100:7.0f}%{st['sharpe']:6.2f}{st['worst'] * 100:6.0f}% |"
              + "".join(f"{x * 100:+7.1f}" for x in cuts) + f" |{late * 100:+7.1f}{c3 * 100:+7.1f}{to:6.1f}")


if __name__ == "__main__":
    main(sys.argv[1])
