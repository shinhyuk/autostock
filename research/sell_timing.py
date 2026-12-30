"""가설 (12/30 매일 점검): 장전 점검 매도를 개장 무렵에 하면 그날 종가에 파는 것보다 손해인가?
지금 상장된 미국 종목 일봉(2016~2026), 하루 거래대금 $5백만 이상, 20일 변동성 하루 3% 이상(AI 가 고르는 종류).
시가 → 당일 종가 수익 (+ 면 기다리는 게 이득). 파는 비용은 어느 쪽이든 같아(편도 0.25% 한 번) 차이에서 빠짐.
날짜별 평균을 낸 뒤 t값. 장전 체결가 대신 시가를 씀(장전 호가 차이는 못 잼). 상장폐지 종목은 빠져 있어 기다리는 쪽이 좋게 보일 수 있음.
사용: python research/sell_timing.py <미국 일봉 폴더>"""
import os, sys
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import pandas as pd

GAPS = (("갭 -5% 이하", -1, -.05), ("갭 -5~-2%", -.05, -.02), ("갭 -2~+2%", -.02, .02), ("갭 +2~+5%", .02, .05), ("갭 +5% 이상", .05, 9))


def one(p):
    if os.path.getsize(p) == 0:
        return None
    z = np.load(p)
    d = pd.DataFrame({k: z[k] for k in ("d", "o", "c", "v", "raw")})
    d = d[(d.o > 0) & (d.c > 0)]
    r = d.c.pct_change()
    d["vol"], d["dv"] = r.rolling(20).std().shift(1), (d.raw * d.v).rolling(20).mean().shift(1)
    d["gap"], d["oc"] = d.o / d.c.shift(1) - 1, d.c / d.o - 1
    d = d[(d.d >= pd.Timestamp("2016-01-01").toordinal()) & (d.vol >= .03) & (d.dv >= 5e6) & (d.gap.abs() < 1) & (d.oc.abs() < 1)]
    return d[["d", "gap", "oc"]]


if __name__ == "__main__":
    f = [os.path.join(sys.argv[1], x) for x in sorted(os.listdir(sys.argv[1]))]
    with ProcessPoolExecutor() as ex:
        t = pd.concat([x for x in ex.map(one, f, chunksize=100) if x is not None and len(x)])
    cut = pd.Timestamp("2021-01-01").toordinal()
    for per, x in (("2016~2020", t[t.d < cut]), ("2021~2026", t[t.d >= cut])):
        print(f"[{per}] 시가→종가")
        for lab, a, b in GAPS:
            y = x[(x.gap > a) & (x.gap <= b)]
            g = y.groupby("d").oc.agg(["mean", "size"])
            m = g[g["size"] >= 5]["mean"]
            print(f"  {lab:<11} n{len(y):>7} · 날짜 평균 {m.mean()*100:+.2f}% (t {m.mean()/m.std()*len(m)**.5:+.1f}) · 종목 평균 {y.oc.mean()*100:+.2f}% · 중앙값 {y.oc.median()*100:+.2f}%")
