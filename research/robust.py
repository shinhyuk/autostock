"""며칠~몇 주 보유 전략을 SOXL 16년 일봉(2010~2026)으로 시험. 신호는 SOXX(1배, 2001~) 와 VIX 로, 매매는 SOXL/SOXS 실제 수정주가로.
신호는 그날 종가로 계산 → 다음 날 시가에 매매(현실적). 비용 편도 0.3%(수수료 0.25 + 미끄러짐 0.05).
연도별 손익·최대 낙폭·이익 난 해 수·앞 8년/뒤 8년으로 일관성을 본다. 사용: python robust.py <daily 폴더>"""
import json, sys, datetime, math
import numpy as np
COST = 0.003

def load(folder, s):
    j = json.load(open(f"{folder}/{s}.json"))["chart"]["result"][0]
    q = j["indicators"]["quote"][0]; adj = j["indicators"]["adjclose"][0]["adjclose"]
    out = {}
    for i, t in enumerate(j["timestamp"]):
        c, o, a = q["close"][i], q["open"][i], adj[i]
        if c and o and a:
            out[datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date()] = (o * a / c, a)     # 수정 시가, 수정 종가
    return out

def rsi(x, n):
    d = np.diff(x, prepend=x[0]); up = np.where(d > 0, d, 0.0); dn = np.where(d < 0, -d, 0.0)
    au, ad = np.zeros_like(x), np.zeros_like(x)
    for i in range(1, len(x)):
        au[i] = (au[i - 1] * (n - 1) + up[i]) / n; ad[i] = (ad[i - 1] * (n - 1) + dn[i]) / n
    return 100 - 100 / (1 + au / np.maximum(ad, 1e-12))

def ma(x, n):
    c = np.cumsum(np.insert(x, 0, 0.0)); out = np.full_like(x, np.nan)
    out[n - 1:] = (c[n:] - c[:-n]) / n
    return out

def backtest(dates, L, S, pos):
    """pos[i] ∈ {-1,0,1}: i 날 종가 기준 신호 → i+1 날 시가부터 보유 (1=SOXL, -1=SOXS).
    일별 수익: 시가 진입일은 시가→종가, 이후 종가→종가, 청산일은 종가→시가."""
    eq = [1.0]; cur = 0; trades = 0; rets = []
    for i in range(1, len(dates)):
        want = pos[i - 1]
        r = 0.0
        if cur != 0:                                   # 어제 종가 → 오늘 시가 (들고 있던 것)
            H = L if cur > 0 else S
            r += H[i][0] / H[i - 1][1] - 1
        if want != cur:
            if cur != 0: r -= COST; trades += 1
            if want != 0: r -= COST
            cur = want
        if cur != 0:                                   # 오늘 시가 → 종가
            H = L if cur > 0 else S
            r = (1 + r) * (H[i][1] / H[i][0]) - 1
        rets.append(r); eq.append(eq[-1] * (1 + r))
    return np.array(eq), np.array(rets), trades

def report(name, dates, eq, rets, trades):
    years = sorted({d.year for d in dates[1:]})
    yr = {}
    for y in years:
        idx = [i for i, d in enumerate(dates[1:]) if d.year == y]
        yr[y] = (np.prod(1 + rets[idx]) - 1) * 100
    peak = np.maximum.accumulate(eq); mdd = (eq / peak - 1).min() * 100
    n_years = (dates[-1] - dates[0]).days / 365.25
    cagr = (eq[-1] ** (1 / n_years) - 1) * 100
    h = len(dates) // 2
    a = (eq[h] / eq[0]) ** (1 / (n_years / 2)) - 1; b = (eq[-1] / eq[h]) ** (1 / (n_years / 2)) - 1
    pos_y = sum(v > 0 for v in yr.values())
    print(f"  {name:<44} 연 {cagr:+6.1f}% 낙폭 {mdd:6.1f}% 이익 해 {pos_y:2d}/{len(yr)} 앞8년 {a * 100:+6.1f}% 뒤8년 {b * 100:+6.1f}% 매매 {trades / n_years:4.1f}/년")
    return yr

if __name__ == "__main__":
    f = sys.argv[1]
    Ld, Sd, Xd, Vd = load(f, "SOXL"), load(f, "SOXS"), load(f, "SOXX"), load(f, "^VIX")
    dates = sorted(d for d in Ld if d in Sd and d in Xd and d in Vd)
    L = [Ld[d] for d in dates]; S = [Sd[d] for d in dates]
    # SOXX 신호는 2001년부터의 긴 이력으로 계산한 뒤 날짜를 맞춤
    xd = sorted(Xd); xc = np.array([Xd[d][1] for d in xd]); xi = {d: i for i, d in enumerate(xd)}
    X = {"c": xc, "ma20": ma(xc, 20), "ma50": ma(xc, 50), "ma100": ma(xc, 100), "ma200": ma(xc, 200),
         "rsi2": rsi(xc, 2), "r3": np.r_[np.full(3, np.nan), xc[3:] / xc[:-3] - 1], "r63": np.r_[np.full(63, np.nan), xc[63:] / xc[:-63] - 1],
         "vol20": np.r_[np.full(21, np.nan), [np.std(np.diff(np.log(xc[i - 21:i + 1]))) * math.sqrt(252) for i in range(21, len(xc))]]}
    g = lambda k, d: X[k][xi[d]]
    V = np.array([Vd[d][1] for d in dates])
    print(f"SOXL {dates[0]} ~ {dates[-1]} ({len(dates)}일), 신호 SOXX·VIX, 다음 날 시가 체결, 편도 비용 0.3%")
    res = {}
    def run(name, fn):
        pos = np.array([fn(i, d) for i, d in enumerate(dates)])
        eq, r, t = backtest(dates, L, S, pos); res[name] = report(name, dates, eq, r, t)
    print("\n[기준]")
    run("SOXL 계속 보유", lambda i, d: 1)
    print("\n[추세 따라가기: SOXX 가 이동평균 위면 SOXL, 아래면 현금]")
    for n in (20, 50, 100, 200):
        run(f"SOXX > {n}일선 → SOXL", lambda i, d, n=n: 1 if g("c", d) > g(f"ma{n}", d) else 0)
    run("SOXX > 200일선 → SOXL, 아래면 SOXS", lambda i, d: 1 if g("c", d) > g("ma200", d) else -1)
    run("SOXX 3개월 수익 > 0 → SOXL", lambda i, d: 1 if g("r63", d) > 0 else 0)
    run("SOXX > 50일선 & VIX < 25 → SOXL", lambda i, d: 1 if g("c", d) > g("ma50", d) and V[i] < 25 else 0)
    print("\n[되돌림: 단기 급락 후 매수]")
    def rsi_dip(lo, hi, trend, maxd=5):
        st = {"in": 0, "k": 0}
        def fn(i, d):
            r = g("rsi2", d)
            if st["in"]:
                st["k"] += 1
                if r > hi or st["k"] >= maxd: st["in"] = 0
            elif r < lo and (not trend or g("c", d) > g("ma200", d)):
                st["in"], st["k"] = 1, 0
            return st["in"]
        return fn
    run("SOXX RSI2<10 → SOXL, RSI2>70 또는 5일 뒤 팔기", rsi_dip(10, 70, False))
    run("  + SOXX 200일선 위에서만", rsi_dip(10, 70, True))
    run("SOXX RSI2<5 → SOXL (200일선 위에서만)", rsi_dip(5, 70, True))
    def drop(th, k, trend):
        st = {"left": 0}
        def fn(i, d):
            if st["left"]: st["left"] -= 1; return 1
            if g("r3", d) < -th and (not trend or g("c", d) > g("ma200", d)): st["left"] = k - 1; return 1
            return 0
        return fn
    run("SOXX 3일 -5% → SOXL 3일 보유", drop(0.05, 3, False))
    run("SOXX 3일 -5% → SOXL 3일 (200일선 위)", drop(0.05, 3, True))
    print("\n[추세 + 변동성 조절: 변동이 크면 비중 줄임 — 반쯤 들고 반 현금은 SOXL 절반 보유로 근사]")
    run("SOXX > 100일선 & SOXX 20일 변동성 < 35%", lambda i, d: 1 if g("c", d) > g("ma100", d) and g("vol20", d) < 0.35 else 0)
    run("SOXX > 200일선 & 변동성 < 35%", lambda i, d: 1 if g("c", d) > g("ma200", d) and g("vol20", d) < 0.35 else 0)
    print("\n연도별 (%):")
    names = list(res)
    ys = sorted(res[names[0]])
    print("  " + "".join(f"{y:>7}" for y in ys))
    for n in names:
        print("  " + "".join(f"{res[n][y]:7.0f}" for y in ys) + "  " + n.strip())
