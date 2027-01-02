"""가설 (2027-01-02 매일 점검): 전날 크게 오른 종목을 다음 날 개장에 사면(장전 추천 매수) 손해인가?
대상: 지금 상장 종목, 하루 변동 3% 이상, 거래대금 미국 $5백만·국내 20억원 이상 (전날까지 값으로 계산). 전날 등락률(종가/종가)로 나눔.
시가 매수 → 20·60거래일 뒤 종가, 비용 뺌(미국 편도 0.25%, 국내 filings_bt 비용·세금), 지수(IWM / 코스피·코스닥) 대비. t 는 날짜로 묶음.
'차이' = 같은 기간 전날 -2~+2% 였던 종목과의 평균 차이 (그 시기 변동성 큰 종목 전체가 약했던 몫을 뺌).
사용: python research/prevday_entry.py us|kr <일봉 폴더>"""
import os, sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F
from gap_entry import load, ct

B = ((-.02, .02), (.05, .10), (.10, .15), (.15, .25), (.25, 2))


def one(mk, p):
    if os.path.getsize(p) == 0 or "^" in p:
        return None
    cb, cs = (.0025, .0025) if mk == "us" else F.COST["KR"]
    d = load(p)
    r1 = d.c.pct_change()
    d["vol"], d["dv"], d["up"] = r1.shift(1).rolling(20).std().shift(1), (d.raw * d.v).rolling(20).mean().shift(2), r1.shift(1)
    for h in (20, 60):
        d[f"r{h}"], d[f"e{h}"] = d.c.shift(-h + 1) * (1 - cs) / (d.o * (1 + cb)) - 1, d.d.shift(-h + 1)
    d = d[(d.d >= pd.Timestamp("2016-01-01").toordinal()) & (d.vol >= .03) & (d.dv >= (5e6 if mk == "us" else 2e9)) & (d.up >= -.02) & (d.up < 2)].copy()
    d["mkt"] = "IWM" if mk == "us" else "^KQ11" if p.endswith(".KQ.npz") else "^KS11"
    return d[["d", "up", "r20", "e20", "r60", "e60", "mkt"]]


if __name__ == "__main__":
    mk, P = sys.argv[1:3]
    f = [os.path.join(P, x) for x in sorted(os.listdir(P))]
    with ProcessPoolExecutor(2) as ex:
        t = pd.concat([x for x in ex.map(partial(one, mk), f, chunksize=100) if x is not None and len(x)], ignore_index=True)
    for h in (20, 60):
        t[f"x{h}"] = np.nan
        for m in t.mkt.unique():
            b, k = load(os.path.join(P, m + ".npz")).set_index("d"), t.mkt == m
            t.loc[k, f"x{h}"] = t.loc[k, f"r{h}"] - (t.loc[k, f"e{h}"].map(b.c) / t.loc[k, "d"].map(b.o) - 1)
        t.loc[t[f"x{h}"].abs() > 4, f"x{h}"] = np.nan
    e = [pd.Timestamp(s).toordinal() for s in ("2016-01-01", "2019-01-01", "2021-01-01", "2024-01-01", "2027-01-01")]
    for lab, a, z in zip(("2016~18", "2019~20", "2021~23", "2024~26"), e, e[1:]):
        print(f"[{mk} {lab}]")
        base = {}
        for lo, hi in B:
            y = t[(t.d >= a) & (t.d < z) & (t.up > lo) & (t.up <= hi)]
            out = []
            for h in (20, 60):
                m, s, md, n = ct(y, f"x{h}")
                base.setdefault(h, m)
                out.append(f"{h}일 {m:+6.2f}% (t {s:+.1f}, 중앙 {md:+.1f}%, 차이 {m - base[h]:+.2f})")
            print(f"  전날 {lo*100:+3.0f}~{hi*100:+4.0f}% n{len(y):>6} · " + " · ".join(out))
