"""종목을 넓힌 월 1회 리밸런싱 전략들 (2008-01 ~ 2026-11, 금융위기·2022 포함).
월말 종가로 비중 결정 → 다음 달 보유. 비용: 바꾼 비중 × 편도 0.3%. 레버리지 ETF 상장 전은 1배 ×3 − 연 3% 로 이어 붙임.
사용: python universe.py <univ 폴더> <daily 폴더(SOXL 일봉 규칙용)>"""
import json, sys, datetime, math
import numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
COST = 0.003
SECT = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB"]
BIG = ["AAPL", "MSFT", "AMZN", "GOOGL", "META", "NVDA", "TSLA"]
LEV = {"TQQQ": "QQQ", "UPRO": "SPY", "SOXL": "SOXX", "TECL": "XLK"}

def daily(folder, s):
    j = json.load(open(f"{folder}/{s}.json"))["chart"]["result"][0]
    a = j["indicators"]["adjclose"][0]["adjclose"]
    return {datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date(): v for t, v in zip(j["timestamp"], a) if v}

def load_all(folder):
    P = {}
    for s in ["SPY", "QQQ", "IWM", "EFA", "TLT", "IEF", "SHY", "GLD", "SOXX"] + SECT + BIG + list(LEV):
        P[s] = daily(folder, s)
    for lv, base in LEV.items():                     # 상장 전 가상 레버리지
        b = P[base]; real = P[lv]; ds = sorted(b); out = {}; v = 1.0
        first = min(real)
        for x, y in zip(ds, ds[1:]):
            if y >= first: break
            v *= 1 + 3 * (b[y] / b[x] - 1) - 0.03 / 252; out[y] = v
        k = real[first] / v if out else 1
        P[lv] = {**{d: x * k for d, x in out.items()}, **real}
    return P

def monthly(P, start=datetime.date(2006, 1, 1)):
    spy = sorted(d for d in P["SPY"] if d >= start)
    ends = [d for d, n in zip(spy, spy[1:]) if n.month != d.month] + [spy[-1]]
    M = {}
    for s, ser in P.items():
        ds = sorted(ser); arr = []
        j = 0
        for e in ends:
            while j + 1 < len(ds) and ds[j + 1] <= e: j += 1
            arr.append(ser[ds[j]] if ds[j] <= e and ds[0] <= e else np.nan)
        M[s] = np.array(arr, float)
    return ends, M

def mom(M, s, i, k): return M[s][i] / M[s][i - k] - 1 if i - k >= 0 and np.isfinite(M[s][i - k]) else np.nan
def sma(M, s, i, k): return np.nanmean(M[s][max(0, i - k + 1):i + 1])

def run(ends, M, wfn, i0):
    """wfn(i) → 비중 dict (i 월말 정보로), i+1 월 수익."""
    r, prev = [], {}
    for i in range(i0, len(ends) - 1):
        w = wfn(i)
        # 지난달 비중이 한 달 움직인 뒤의 비중
        drift = {}
        if prev:
            g = {s: M[s][i] / M[s][i - 1] for s in prev}; tot = sum(prev[s] * g[s] for s in prev) + (1 - sum(prev.values()))
            drift = {s: prev[s] * g[s] / tot for s in prev}
        turn = sum(abs(w.get(s, 0) - drift.get(s, 0)) for s in set(w) | set(drift))
        ret = sum(wt * (M[s][i + 1] / M[s][i] - 1) for s, wt in w.items())
        r.append(ret - COST * turn); prev = w
    return np.array(r)

def stats(r, ends, i0):
    eq = np.cumprod(1 + r); ny = len(r) / 12
    yrs = {}
    for k, x in enumerate(r): yrs.setdefault(ends[i0 + 1 + k].year, []).append(x)
    yv = {y: np.prod(1 + np.array(v)) - 1 for y, v in yrs.items()}
    return {"cagr": eq[-1] ** (1 / ny) - 1, "mdd": (eq / np.maximum.accumulate(eq) - 1).min(), "eq": eq, "yr": yv,
            "pos": sum(v > 0 for v in yv.values()), "ny": len(yv)}

if __name__ == "__main__":
    P = load_all(sys.argv[1]); ends, M = monthly(P)
    i0 = next(i for i, e in enumerate(ends) if e >= datetime.date(2007, 12, 1))
    S = {}
    one = lambda s: (lambda i: {s: 1.0})
    S["SPY(S&P500) 보유"] = one("SPY"); S["QQQ(나스닥) 보유"] = one("QQQ"); S["SOXX(반도체) 보유"] = one("SOXX")
    S["TQQQ 보유"] = one("TQQQ"); S["SOXL 보유"] = one("SOXL")
    S["60/40 (SPY 60·IEF 40)"] = lambda i: {"SPY": .6, "IEF": .4}
    S["빅테크 7 균등"] = lambda i: {s: 1 / len([b for b in BIG if np.isfinite(M[b][i])]) for s in BIG if np.isfinite(M[s][i])}
    def gem(i):                                   # 듀얼 모멘텀
        if mom(M, "SPY", i, 12) > mom(M, "SHY", i, 12):
            return {"SPY": 1.0} if mom(M, "SPY", i, 12) >= mom(M, "EFA", i, 12) else {"EFA": 1.0}
        return {"IEF": 1.0}
    S["듀얼 모멘텀 (SPY/해외/채권)"] = gem
    def sect(k, n=3):
        def f(i):
            if M["SPY"][i] < sma(M, "SPY", i, 10): return {"IEF": 1.0}
            top = sorted(SECT, key=lambda s: -mom(M, s, i, k))[:n]; return {s: 1 / n for s in top}
        return f
    S["업종 순환 (6개월 상위 3, 하락장 채권)"] = sect(6); S["업종 순환 (12개월 상위 3)"] = sect(12); S["업종 순환 (3개월 상위 3)"] = sect(3)
    def bigmom(i):
        if M["QQQ"][i] < sma(M, "QQQ", i, 10): return {"IEF": 1.0}
        c = [b for b in BIG if np.isfinite(mom(M, b, i, 6))]; top = sorted(c, key=lambda s: -mom(M, s, i, 6))[:3]
        return {s: 1 / 3 for s in top}
    S["빅테크 모멘텀 (6개월 상위 3, 하락장 채권)"] = bigmom
    def levrot(i, frac=0.5):
        if M["QQQ"][i] < sma(M, "QQQ", i, 10): return {"IEF": 1.0}
        best = max(LEV, key=lambda s: mom(M, s, i, 6)); return {best: frac, "SHY": 1 - frac}
    S["레버리지 순환 50% (TQQQ/UPRO/SOXL/TECL)"] = levrot
    S["QQQ 10개월선 위면 TQQQ 50%·나머지 단기채"] = lambda i: {"TQQQ": .5, "SHY": .5} if M["QQQ"][i] > sma(M, "QQQ", i, 10) else {"IEF": 1.0}
    def rp(i):                                    # 위험 균형: 변동성 반비례
        v = {}
        for s in ("SPY", "TLT", "GLD"):
            x = M[s][max(0, i - 6):i + 1]; v[s] = np.std(np.diff(np.log(x))) or 1e-3
        tot = sum(1 / x for x in v.values()); return {s: (1 / v[s]) / tot for s in v}
    S["위험 균형 (주식·장기채·금)"] = rp
    R = {k: run(ends, M, f, i0) for k, f in S.items()}
    # 앞서 찾은 SOXL 일봉 규칙(⑤)을 월 수익으로
    import wf as W
    xd, xo, xc, lo, lc, real = W.series(sys.argv[2]); F = W.build_feats(xc)
    dr = W.daily_returns(W.exposure(F, xc, "없음", 0.40, 0.33, False), lo, lc)
    m5 = []
    for a, b in zip(ends[i0:], ends[i0 + 1:]):
        m = [k for k, d in enumerate(xd) if a < d <= b]; m5.append(np.prod(1 + dr[m]) - 1)
    R["⑤ 변동<40% 일 때 SOXL 33% (이전 추천)"] = np.array(m5)
    R["조합: 듀얼모멘텀 ⅓ + 위험균형 ⅓ + ⑤ ⅓"] = (R["듀얼 모멘텀 (SPY/해외/채권)"] + R["위험 균형 (주식·장기채·금)"] + R["⑤ 변동<40% 일 때 SOXL 33% (이전 추천)"]) / 3
    R["조합: 업종순환 ½ + 레버리지순환 ½"] = (R["업종 순환 (6개월 상위 3, 하락장 채권)"] + R["레버리지 순환 50% (TQQQ/UPRO/SOXL/TECL)"]) / 2
    ST = {k: stats(r, ends, i0) for k, r in R.items()}
    n = len(next(iter(R.values()))); per = [("최근1년", 12), ("3년", 36), ("5년", 60), ("10년", 120), ("전체", n)]
    print(f"기간 {ends[i0]} ~ {ends[-1]} ({n}개월). 1천만원 → (만원)")
    print(f"  {'전략':<38}{'연수익':>7}{'낙폭':>6}{'이익해':>7}" + "".join(f"{p:>9}" for p, _ in per) + "   2008   2022   2025")
    for k in sorted(R, key=lambda k: -ST[k]["cagr"] / abs(ST[k]["mdd"])):
        st = ST[k]; r = R[k]
        line = f"  {k:<38}{st['cagr'] * 100:+6.1f}%{st['mdd'] * 100:5.0f}%{st['pos']:4d}/{st['ny']:<2}"
        for _, m in per: line += f"{1000 * np.prod(1 + r[-m:]):8,.0f}"
        line += "".join(f"{st['yr'].get(y, np.nan) * 100:+7.0f}" for y in (2008, 2022, 2025))
        print(line)
    # 3구간 일관성
    print("\n  구간별 연수익 (2008-13 / 2014-19 / 2020-26):")
    cuts = [(2008, 2013), (2014, 2019), (2020, 2026)]
    for k in sorted(R, key=lambda k: -ST[k]["cagr"] / abs(ST[k]["mdd"]))[:10]:
        seg = []
        for a, b in cuts:
            m = [x for kk, x in enumerate(R[k]) if a <= ends[i0 + 1 + kk].year <= b]; seg.append(np.prod(1 + np.array(m)) ** (12 / len(m)) - 1)
        print(f"  {k:<38}" + " ".join(f"{x * 100:+6.1f}%" for x in seg))
    print("  ※ 빅테크 7 은 2026년 기준 승자(엔비디아·테슬라·메타 등)를 2008년부터 들고 있었다고 가정 — 그때는 알 수 없었으므로 결과가 크게 부풀려짐")
    # 워크포워드: 매년 1월, 그 전까지 '연수익÷낙폭' 1위 전략을 그 해에 사용
    names = [k for k in R if not k.startswith("조합") and "빅테크" not in k]      # 빅테크 7 은 지금 승자를 미리 고른 것(사후 편향)이라 제외
    yrs = sorted({e.year for e in ends[i0 + 1:]}); wfr = np.zeros(n); log = []
    for y in yrs:
        idx = [kk for kk in range(n) if ends[i0 + 1 + kk].year == y]
        if y < 2011: best = "60/40 (SPY 60·IEF 40)"
        else:
            past = [kk for kk in range(n) if ends[i0 + 1 + kk].year < y]
            def score(k):
                e = np.cumprod(1 + R[k][past]); c = e[-1] ** (12 / len(past)) - 1; d = (e / np.maximum.accumulate(e) - 1).min()
                return c / abs(d) if d < 0 else 0
            best = max(names, key=score)
        wfr[idx] = R[best][idx]; log.append(f"{y}:{best.split(' (')[0]}")
    s = stats(wfr, ends, i0)
    print(f"\n  워크포워드 (빅테크 제외, 매년 그 전 성적 1위 전략으로 갈아탐): 연 {s['cagr'] * 100:+.1f}% 낙폭 {s['mdd'] * 100:.0f}% 1천만원 → {1000 * s['eq'][-1]:,.0f}만")
    print("   " + " · ".join(log))
    # 국회의원 매매 추종 ETF
    nanc = daily(sys.argv[1], "NANC"); spy = P["SPY"]; ds = sorted(d for d in nanc if d in spy)
    a, b = ds[0], ds[-1]
    print(f"\n  국회의원(민주당) 매매 추종 NANC {a}~{b}: {(nanc[b] / nanc[a] - 1) * 100:+.1f}% vs 같은 기간 SPY {(spy[b] / spy[a] - 1) * 100:+.1f}%")
