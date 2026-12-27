"""가설 (12/27 매일 점검): 공시 필터는 공시 뒤 90일 동안 사지 않게 막는다. 그러면 '공시 바로 다음 날'이 아니라
'공시 10·30·60거래일 뒤에 사서 20일 들고 있기'도 대조군(같은 종목 같은 해 아무 날)보다 나쁜지가 중요하다.
대상: 이미 막는 유상증자·전환사채(확인용) + 아직 안 막는 무상증자·주식 소각.
수익 = 시가 매수 → 20거래일 뒤 종가, 비용·세금 뺌, 같은 기간 지수(코스피 ^KS11 / 코스닥 ^KQ11) 빼기. 기간 2016~2021 / 2022~2026.
사용: python research/kr_lagged.py <kr_table.csv> <한국 일봉 폴더>"""
import sys, os, math
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F

CB, CS = F.COST["KR"]
H = 20
t = pd.read_csv(sys.argv[1], dtype={"code": str})
t["filed"] = pd.to_datetime(t.filed)
px = F.PX(sys.argv[2])
IDX = {"KS": px.get("^KS11"), "KQ": px.get("^KQ11")}


def ret(d, start_ord, lag):
    """start_ord 다음 거래일을 1일째로, lag 번째 거래일 시가에 사서 H 거래일째 종가에 팜."""
    i0 = int(np.searchsorted(d["d"], start_ord, side="right"))
    j = i0 + lag - 1
    if j + H - 1 >= len(d["d"]):
        return None, None
    return d["o"][j], (d["d"][j], d["d"][j + H - 1], d["c"][j + H - 1])


def excess(sym, mkt, start_ord, lag):
    d = px.get(sym)
    b = IDX[mkt]
    if d is None or b is None:
        return np.nan
    o, w = ret(d, start_ord, lag)
    if o is None or not o > 0:
        return np.nan
    r = w[2] * (1 - CS) / (o * (1 + CB)) - 1
    bi, bj = np.searchsorted(b["d"], w[0]), np.searchsorted(b["d"], w[1])
    if bj >= len(b["d"]) or b["d"][bi] != w[0] or b["d"][bj] != w[1]:
        return np.nan
    return r - (b["c"][bj] / b["o"][bi] - 1)


rng = np.random.default_rng(7)
types = ["유상증자 결정", "전환사채 발행 결정", "무상증자 결정", "주식 소각 결정"]
LAGS = (1, 10, 30, 60)
print(f"공시 뒤 L 번째 거래일 시가에 사서 {H}거래일 보유 · 지수 대비 수익에서 대조군(같은 종목 아무 날)을 뺀 값 (t값)")
for per, a, b in (("2016~2021", "2016-01-01", "2021-12-31"), ("2022~2026", "2022-01-01", "2026-12-31")):
    print(f"\n[{per}]")
    for ty in types:
        ev = t[(t.type == ty) & (t.filed >= a) & (t.filed <= b)].drop_duplicates(["sym", "filed"])
        out = []
        for L in LAGS:
            e = np.array([excess(s, m, f.toordinal(), L) for s, m, f in zip(ev.sym, ev.mkt, ev.filed)])
            pl = []
            for s, m, f in zip(ev.sym, ev.mkt, ev.filed):
                for _ in range(3):
                    day = pd.Timestamp(f.year, 1, 1) + pd.Timedelta(days=int(rng.integers(0, 365)))
                    pl.append(excess(s, m, day.toordinal(), 1))
            e, pl = e[~np.isnan(e)], np.array(pl)[~np.isnan(pl)]
            diff = e.mean() - pl.mean()
            se = math.sqrt(e.var(ddof=1) / len(e) + pl.var(ddof=1) / len(pl)) if len(e) > 2 else float("nan")
            out.append(f"L{L:>2} {diff * 100:+6.2f}% (t {diff / se:+5.1f})")
        print(f"  {ty:<12} n{len(ev):>4} · " + " · ".join(out))
