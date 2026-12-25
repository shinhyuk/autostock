"""가설 (12/25): 골든크로스 규칙은 급락 뒤 빠른 반등에 늦게 들어감 (2025 -16%p).
가격이 200일선보다 k% 넘게 위면 골든크로스 전이라도 들어가면 나아지나? k 는 3·5·8% 셋 다 봄 (고르지 않음)."""
import sys, math, numpy as np, pandas as pd
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import world_bt as W, world_core as K
C, O, R, cash = W.load(sys.argv[1])
R2, px = K.long_series(C, R, cash)

def rule(px, k, n=200, fast=50, target=0.35, cap=3.0, step=0.3):
    p = px.values; sma = px.rolling(n).mean().values; f = px.rolling(fast).mean().values
    vol = pd.Series(px.pct_change().values).rolling(20).std(ddof=0).values * math.sqrt(252)
    Wt = pd.DataFrame(np.nan, px.index, ["QQQ", "TQQQ"]); e, last = 0.0, None
    for i in range(n + 1, len(p)):
        up = f[i] > sma[i] or (k is not None and p[i] > sma[i] * (1 + k))
        raw = min(cap, target / max(vol[i], 1e-3)) if up else 0.0
        if not (up and e > 0 and abs(raw - e) <= step):
            e = raw
        row = {} if e <= 0 else {"QQQ": round(e, 4)} if e <= 1 else {"TQQQ": round((e - 1) / 2, 4), "QQQ": round(1 - (e - 1) / 2, 4)}
        if row != last:
            Wt.iloc[i] = [row.get(c, 0.0) for c in Wt.columns]; last = row
    return Wt

print(f"{'규칙':<34}{'연수익':>8}{'낙폭':>6}{'샤프':>6} | {'94~06':>6}{'07~16':>7}{'17~26':>7} | 2025")
for name, k in (("지금 (골든크로스만)", None), ("+ 가격>200일선+3% 이면 들어감", .03), ("+ 가격>200일선+5%", .05), ("+ 가격>200일선+8%", .08)):
    Wt = rule(px, k)
    s, _ = W.simulate(R2, cash, Wt, K.T0, cost=0.0025); st = W.stats(s)
    cuts = []
    for _, a, b in K.CUTS:
        x = s[(s.index >= a) & (s.index < b)]; cuts.append(W.stats(x / x.iloc[0])["cagr"])
    y = s.groupby(s.index.year).last(); y = y / y.shift() - 1
    print(f"{name:<34}{st['cagr']*100:+7.1f}%{st['mdd']*100:5.0f}%{st['sharpe']:6.2f} | " + " ".join(f"{c*100:+6.1f}" for c in cuts) + f" | {y[2025]*100:+.0f}%")

# 다른 자산에서도 (1배, 비용 0.1%)
res = {k: [] for k in (None, .03, .05, .08)}
for a in [c for c in C.columns if not c.startswith("^") and c not in ("TQQQ","UPRO","SSO","QLD","TMF","UGL","SVXY","BIL","SHY","UUP","FXE","FXY","BTC-USD")]:
    p = C[a].dropna()
    if len(p) < 252 * 8: continue
    r = p.pct_change().fillna(0); c = cash.reindex(p.index).fillna(0)
    s200, s50 = p.rolling(200).mean(), p.rolling(50).mean()
    for k in res:
        up = (s50 > s200) | ((p > s200 * (1 + k)) if k is not None else False)
        pos = up.astype(float).shift(1).fillna(0); t = pos.diff().abs().fillna(0)
        ret = (pos * r + (1 - pos) * c - 0.001 * t).iloc[220:]
        res[k].append(((1 + ret).prod() ** (252 / len(ret)) - 1, ret.mean() / ret.std() * math.sqrt(252)))
base = res[None]
for k in (.03, .05, .08):
    w = sum(x[0] > b[0] for x, b in zip(res[k], base)); ws = sum(x[1] > b[1] for x, b in zip(res[k], base))
    print(f"다른 자산 {len(base)}개, +{k*100:.0f}% 예외: 연수익 나아짐 {w}개 · 샤프 나아짐 {ws}개 · 평균 연수익 {np.mean([x[0] for x in res[k]])*100:+.2f}% (골든크로스만 {np.mean([b[0] for b in base])*100:+.2f}%)")
