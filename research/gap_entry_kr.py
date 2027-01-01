"""가설 (2027-01-01 매일 점검): 미국처럼 국내도 전일보다 크게 올라 시작한 종목은 개장 때 사면 손해인가? (12/31 gap_entry.py 의 국내판)
국내 상장 종목 일봉 2016~2026, 하루 거래대금 20억원 이상, 하루 변동 3% 이상. 상장폐지 종목은 빠짐.
시가→당일 종가 (비용은 양쪽 같아 빠짐), 시가 매수 20거래일 (filings_bt 비용·세금) 지수 대비. t 는 날짜로 묶음.
사용: python research/gap_entry_kr.py <한국 일봉 폴더>"""
import os, sys
from concurrent.futures import ProcessPoolExecutor
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F
from gap_entry import load, ct

CB, CS = F.COST["KR"]
H = 20
GAPS = ((-.02, .02), (.02, .05), (.05, .10), (.10, .15), (.15, .20), (.20, .25), (.15, .25), (.25, .30))


def one(p):
    if os.path.getsize(p) == 0 or "^" in p:
        return None
    d = load(p)
    d["vol"], d["dv"] = d.c.pct_change().rolling(20).std().shift(1), (d.raw * d.v).rolling(20).mean().shift(1)
    d["gap"], d["oc"] = d.o / d.c.shift(1) - 1, d.c / d.o - 1
    d["r"], d["d2"] = d.c.shift(-H + 1) * (1 - CS) / (d.o * (1 + CB)) - 1, d.d.shift(-H + 1)
    d = d[(d.d >= pd.Timestamp("2016-01-01").toordinal()) & (d.vol >= .03) & (d.dv >= 2e9) & d.gap.between(-.02, .3) & (d.oc.abs() < .9)].copy()
    d["mkt"] = "KQ" if p.endswith(".KQ.npz") else "KS"
    return d[["d", "d2", "gap", "oc", "r", "mkt"]]


if __name__ == "__main__":
    P = sys.argv[1]
    f = [os.path.join(P, x) for x in sorted(os.listdir(P))]
    with ProcessPoolExecutor() as ex:
        t = pd.concat([x for x in ex.map(one, f, chunksize=100) if x is not None and len(x)], ignore_index=True)
    t["x"] = np.nan
    for m, s in (("KS", "^KS11"), ("KQ", "^KQ11")):
        b, k = load(os.path.join(P, s + ".npz")).set_index("d"), t.mkt == m
        t.loc[k, "x"] = t.r[k] - (t.d2[k].map(b.c) / t.d[k].map(b.o) - 1)
    t.loc[t.x.abs() > 3, "x"] = np.nan
    e = [pd.Timestamp(s).toordinal() for s in ("2016-01-01", "2019-01-01", "2021-01-01", "2024-01-01", "2027-01-01")]
    for lab, a, z in zip(("2016~18", "2019~20", "2021~23", "2024~26"), e, e[1:]):
        print(f"[{lab}]")
        for lo, hi in GAPS:
            y = t[(t.d >= a) & (t.d < z) & (t.gap > lo) & (t.gap <= hi)]
            (m, s, md, n), (m2, s2, md2, _) = ct(y, "oc"), ct(y, "x")
            print(f"  갭 {lo*100:+3.0f}~{hi*100:+3.0f}% n{n:>6} · 시가→종가 {m:+.2f}% (t {s:+.1f}, 중앙 {md:+.2f}%) · 20일 지수 대비 {m2:+.2f}% (t {s2:+.1f}, 중앙 {md2:+.2f}%)")
