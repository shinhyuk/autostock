"""가설 (12/29 매일 점검): 국내 잠정실적이 적자·급감(-30% 이하)이면 그 뒤 며칠~몇 주 뒤에 사도 대조군보다 약한가? (막을 기간 정하기)
12/23 연구: 다음 날 시가에 사서 60일 들면 적자 -8.1% (t -5.6), -30% 이하 -4.7% (지수 대비). 본문 숫자는 2024~2026 만 읽음.
방법은 research/kr_lagged.py 와 같음 (L 번째 거래일 시가 매수 → 20거래일, 비용·세금, 지수 대비, 대조군 뺌). 기간 2024~2025 / 2026.
사용: python research/kr_perf_lagged.py <kr_table.csv> <한국 일봉 폴더>"""
import sys, os, math
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
exec(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kr_lagged.py"), encoding="utf-8").read().split("rng = np.random")[0])

rng = np.random.default_rng(11)
x0 = t[(t.type == "잠정실적 (영업이익)") & t.perf.notna()].drop_duplicates(["sym", "filed"])
print("잠정실적 L 번째 거래일 시가 매수 → 20거래일 · 지수 대비에서 대조군 뺀 값 (t값, 중앙값)")
for per, a, b in (("2024~2025", "2024-01-01", "2025-12-31"), ("2026", "2026-01-01", "2026-12-31")):
    print(f"\n[{per}]")
    for cat in ("적자", "흑자 · -30% 이하", "흑자 · -30~+50%", "흑자 · +50% 이상", "흑자 전환"):
        ev = x0[(x0.perf == cat) & (x0.filed >= a) & (x0.filed <= b)]
        pl = []
        for s, m, f in zip(ev.sym, ev.mkt, ev.filed):
            for _ in range(3):
                pl.append(excess(s, m, (pd.Timestamp(f.year, 1, 1) + pd.Timedelta(days=int(rng.integers(0, 365)))).toordinal(), 1))
        pl = np.array(pl); pl = pl[~np.isnan(pl)]
        out = []
        for L in (1, 10, 30, 60):
            e = np.array([excess(s, m, f.toordinal(), L) for s, m, f in zip(ev.sym, ev.mkt, ev.filed)]); e = e[~np.isnan(e)]
            if len(e) < 15:
                out.append(f"L{L} -"); continue
            d = e.mean() - pl.mean(); se = math.sqrt(e.var(ddof=1) / len(e) + pl.var(ddof=1) / len(pl))
            out.append(f"L{L} {d * 100:+6.2f}% (t {d / se:+5.1f}, {np.median(e) * 100:+5.1f}%)")
        print(f"  {cat:<14} n{len(ev):>4} · " + " · ".join(out))
