"""가설 (12/31 매일 점검): 전일보다 올라서 시작한 종목은 개장 때 사지 말고 종가에 사는 게 나은가?
대상은 research/sell_timing.py 와 같음 (지금 상장된 미국 종목, 하루 변동 3% 이상, 거래대금 $5백만 이상).
A) 시가→당일 종가: 음수면 종가에 사는 게 쌈 (사는 비용은 양쪽이 같아 빠짐). 종목·날 한 건씩의 평균, t 는 날짜로 묶어 계산(같은 날 종목끼리 같이 움직임).
B) 시가에 사서 20거래일 뒤 종가, 편도 0.25%, IWM 대비.
사용: python research/gap_entry.py <미국 일봉 폴더>"""
import os, sys
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import pandas as pd

H, COST = 20, .0025
GAPS = ((-.02, .02), (.02, .05), (.05, .10), (.10, .15), (.15, .25), (.25, .30))


def load(p):
    z = np.load(p)
    d = pd.DataFrame({k: z[k] for k in ("d", "o", "c", "v", "raw")})
    return d[(d.o > 0) & (d.c > 0)].reset_index(drop=True)


def one(p):
    if os.path.getsize(p) == 0:
        return None
    d = load(p)
    d["vol"], d["dv"] = d.c.pct_change().rolling(20).std().shift(1), (d.raw * d.v).rolling(20).mean().shift(1)
    d["gap"], d["oc"] = d.o / d.c.shift(1) - 1, d.c / d.o - 1
    d["r"], d["d2"] = d.c.shift(-H + 1) * (1 - COST) / (d.o * (1 + COST)) - 1, d.d.shift(-H + 1)
    d = d[(d.d >= pd.Timestamp("2016-01-01").toordinal()) & (d.vol >= .03) & (d.dv >= 5e6) & d.gap.between(-.02, .3) & (d.oc.abs() < 1)]
    return d[["d", "d2", "gap", "oc", "r"]]


def ct(x, col):
    """종목·날 평균과 날짜로 묶은 t."""
    x = x.dropna(subset=[col])
    m = x[col].mean()
    s = (x[col] - m).groupby(x.d).sum()
    return m * 100, m / (np.sqrt((s ** 2).sum()) / len(x)), x[col].median() * 100, len(x)


if __name__ == "__main__":
    f = [os.path.join(sys.argv[1], x) for x in sorted(os.listdir(sys.argv[1]))]
    with ProcessPoolExecutor() as ex:
        t = pd.concat([x for x in ex.map(one, f, chunksize=100) if x is not None and len(x)])
    b = load(os.path.join(sys.argv[1], "IWM.npz")).set_index("d")
    t["x"] = t.r - (t.d2.map(b.c) / t.d.map(b.o) - 1)
    t.loc[t.x.abs() > 3, "x"] = np.nan
    e = [pd.Timestamp(s).toordinal() for s in ("2016-01-01", "2019-01-01", "2021-01-01", "2024-01-01", "2027-01-01")]
    for lab, a, z in zip(("2016~18", "2019~20", "2021~23", "2024~26"), e, e[1:]):
        print(f"[{lab}]")
        for lo, hi in GAPS:
            y = t[(t.d >= a) & (t.d < z) & (t.gap > lo) & (t.gap <= hi)]
            (m, s, md, n), (m2, s2, md2, _) = ct(y, "oc"), ct(y, "x")
            print(f"  갭 {lo*100:+3.0f}~{hi*100:+3.0f}% n{n:>6} · 시가→종가 {m:+.2f}% (t {s:+.1f}, 중앙 {md:+.2f}%) · 20일 IWM 대비 {m2:+.2f}% (t {s2:+.1f}, 중앙 {md2:+.2f}%)")
