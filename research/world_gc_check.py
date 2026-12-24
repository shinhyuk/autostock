"""골든크로스(50/200) vs 가격>200일선: 60개 자산·S&P판 핵심 규칙·연도별 비교. 사용: python research/world_gc_check.py <일봉 폴더>"""
import sys, math, numpy as np, pandas as pd
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import world_bt as W, world_core as K
C, O, R, cash = W.load(sys.argv[1])
R2, px = K.long_series(C, R, cash)
# 1) 다른 자산에서도 골든크로스가 가격>200일선보다 나은가 (1배, 변동성 맞춤 없이 / 있게)
assets = [a for a in C.columns if not a.startswith("^") and a not in ("TQQQ","UPRO","SSO","QLD","TMF","UGL","SVXY","BIL","SHY","UUP","FXE","FXY")] + ["^GSPC", "^NDX", "^KS11"]
res = []
for a in assets:
    p = C[a].dropna()
    if len(p) < 252 * 8:
        continue
    r = p.pct_change().fillna(0)
    c = cash.reindex(p.index).fillna(0)
    out = {}
    for name, up in (("sma", p > p.rolling(200).mean()), ("gc", p.rolling(50).mean() > p.rolling(200).mean())):
        pos = up.astype(float).shift(1).fillna(0)          # 오늘 종가 신호 → 내일 수익
        t = pos.diff().abs().fillna(0)
        ret = pos * r + (1 - pos) * c - 0.001 * t
        ret = ret.iloc[220:]
        eq = (1 + ret).cumprod()
        y = len(ret) / 252
        out[name] = (eq.iloc[-1] ** (1 / y) - 1, ret.mean() / ret.std() * math.sqrt(252), (eq / eq.cummax() - 1).min(), t.sum() / y)
    res.append((a, out, p.index[0].year))
w_c = sum(o["gc"][0] > o["sma"][0] for _, o, _ in res); w_s = sum(o["gc"][1] > o["sma"][1] for _, o, _ in res)
print(f"자산 {len(res)}개: 골든크로스가 연수익 더 높음 {w_c}개, 샤프 더 높음 {w_s}개")
print(f"평균 연수익 가격>200일선 {np.mean([o['sma'][0] for _,o,_ in res])*100:+.2f}% / 골든크로스 {np.mean([o['gc'][0] for _,o,_ in res])*100:+.2f}%")
print(f"평균 샤프 {np.mean([o['sma'][1] for _,o,_ in res]):.3f} / {np.mean([o['gc'][1] for _,o,_ in res]):.3f} · 평균 회전 {np.mean([o['sma'][3] for _,o,_ in res]):.1f} / {np.mean([o['gc'][3] for _,o,_ in res]):.1f}")
for a, o, y0 in sorted(res, key=lambda x: x[1]["gc"][0] - x[1]["sma"][0]):
    print(f"  {a:<10}{y0} sma {o['sma'][0]*100:+5.1f}% (샤프 {o['sma'][1]:.2f}, 낙폭 {o['sma'][2]*100:.0f}%)  gc {o['gc'][0]*100:+5.1f}% ({o['gc'][1]:.2f}, {o['gc'][2]*100:.0f}%)")
# 2) S&P500 판 핵심 규칙 (SPY~UPRO)
Rs = R2.copy()
sp = R["SPY"].where(C["SPY"].notna() & C["SPY"].shift().notna(), R["^GSPC"]).fillna(0)
Rs["QQQ"] = sp; Rs["TQQQ"] = R["UPRO"].where(C["UPRO"].notna() & C["UPRO"].shift().notna(), 3 * sp - 2 * cash - 0.0095 / 252).fillna(0)
pxs = (1 + sp).cumprod()
for nm, Wt in (("S&P판 핵심 (가격>200)", K.vt_rule(pxs)), ("S&P판 핵심 (골든크로스)", K.vt_rule(pxs, "gc"))):
    s, _ = W.simulate(Rs, cash, Wt, K.T0); st = W.stats(s)
    cuts = [W.stats(s[(s.index >= a) & (s.index < b)] / s[(s.index >= a) & (s.index < b)].iloc[0])["cagr"] for _, a, b in K.CUTS]
    print(f"{nm}: {st['cagr']*100:+.1f}% 낙폭 {st['mdd']*100:.0f}% 샤프 {st['sharpe']:.2f} | " + " ".join(f"{x*100:+.1f}" for x in cuts))
# 3) 연도별: 지금 규칙 vs 골든크로스
a, _ = W.simulate(R2, cash, K.vt_rule(px), K.T0); b, _ = W.simulate(R2, cash, K.vt_rule(px, "gc"), K.T0)
q, _ = W.simulate(R2, cash, W.hold(C.assign(QQQ=px), {"QQQ": 1}, "Y"), K.T0)
ya, yb, yq = [x.groupby(x.index.year).last() / x.groupby(x.index.year).last().shift().fillna(1) - 1 for x in (a, b, q)]
print("\n연도   QQQ   지금규칙  골든크로스  차이")
for y in ya.index:
    print(f"{y} {yq[y]*100:+6.0f}% {ya[y]*100:+7.0f}% {yb[y]*100:+8.0f}% {(yb[y]-ya[y])*100:+7.0f}")
d = (yb - ya)
print(f"골든크로스가 나은 해 {int((d>0).sum())} / {len(d)} · 차이 중앙값 {d.median()*100:+.1f}%p · 가장 큰 차이 3개 빼면 평균 {d.sort_values().iloc[:-3].mean()*100:+.1f}%p")
