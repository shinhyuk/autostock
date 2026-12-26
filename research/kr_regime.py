"""가설 (12/26 매일 점검): 코스피가 하락 추세(50일선 < 200일선)일 때 국내 종목을 호재 공시 뒤 사면 성적이 더 나쁜가?
지금 코스피 5246 (5월 고점 8229 대비 -36%), 50일선 5299 < 200일선 6482 → 국내 AI 매매가 하락장 한가운데서 사는 중.
자료: research/filings_kr.py 가 만든 kr_table.csv (공시 다음 거래일 시가 매수, 비용·세금 뺀 수익 r, 지수 대비 x).
추세는 공시 날까지의 지수(코스피 종목 ^KS11, 코스닥 종목 ^KQ11) 50/200일선. 기간 2016~2021 / 2022~2026 따로.
사용: python research/kr_regime.py <kr_table.csv> <한국 일봉 폴더>"""
import sys, os
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F

t = pd.read_csv(sys.argv[1], dtype={"code": str})
t["filed"] = pd.to_datetime(t.filed)
px = F.PX(sys.argv[2])
reg = {}
for k, s in (("KS", "^KS11"), ("KQ", "^KQ11")):
    d = px.get(s)
    c = pd.Series(d["c"], pd.to_datetime([pd.Timestamp.fromordinal(int(x)) for x in d["d"]])) if isinstance(d, dict) else d
    reg[k] = (c.rolling(50).mean() > c.rolling(200).mean())
def up(row_mkt, day):
    s = reg[row_mkt]
    s = s[s.index <= day]
    return bool(s.iloc[-1]) if len(s) else np.nan
t["up"] = [up(m, d) for m, d in zip(t.mkt, t.filed)]
good = {"호재 공시 전체 (자사주·소각·공급계약·실적 흑자전환/+50%)":
            t.type.isin(["자사주 취득 결정", "주식 소각 결정", "공급계약 체결"]) | t.perf.isin(["흑자 전환", "흑자 · +50% 이상"]),
        "공시 전체": t.type.notna()}
for name, m in good.items():
    print(f"\n== {name} ==")
    for per, a, b in (("2016~2021", "2016-01-01", "2021-12-31"), ("2022~2026", "2022-01-01", "2026-12-31")):
        x = t[m & (t.filed >= a) & (t.filed <= b)]
        for lab, y in (("지수 상승 추세", x[x.up == True]), ("지수 하락 추세", x[x.up == False])):
            out = []
            for h in (5, 20):
                r, xr = y[f"r{h}"].dropna(), y[f"x{h}"].dropna()
                out.append(f"{h}일 수익 {r.mean()*100:+5.2f}% (이긴 비율 {(r>0).mean()*100:3.0f}%, 지수 대비 {xr.mean()*100:+5.2f}%)")
            print(f"  [{per}] {lab:<10} n{len(y):>6} · " + " · ".join(out))
