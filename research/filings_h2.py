"""H2-미국 실적 서프라이즈 뒤 표류 (8-K 실적발표 접수 시각 + 10-Q XBRL EPS).
사용: python research/filings_h2.py <pead_events.csv> <미국 일봉 폴더>
SUE = (이번 분기 EPS − 1년 전 같은 분기) ÷ 지난 8분기 변화의 표준편차. 8-K 접수가 09:30 ET 전이면 그날 시가, 아니면 다음 거래일 시가에 산다.
'시가 갭 확인' = 산 날 시가가 전날 종가보다 높을 때만 (시장도 좋게 받아들였는지 시가를 보고 판단, 실제로 가능)."""
import sys, os
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F
from filings_h1 import show, TRAIN, TEST


def main(csv_path, pxdir):
    px = F.PX(pxdir)
    ev = pd.read_csv(csv_path)
    ev = ev[ev.sue.notna()].copy()
    ev["sym"] = ev.ticker
    ev["when"] = ev.ann
    ev["filed"] = pd.to_datetime(ev.ann.str[:10])
    t = F.event_table(ev, px, "US", bench={"main": px.get("IWM")})
    print(f"사건 {len(ev):,} → 주가·거래 조건 맞는 것 {len(t):,} (종목 {t.sym.nunique():,})")
    t["filed"] = pd.to_datetime(t.filed)
    sets = {
        "전체": lambda x: x.sue == x.sue,
        "SUE 2 이상 (크게 좋음)": lambda x: x.sue >= 2,
        "SUE 1~2": lambda x: (x.sue >= 1) & (x.sue < 2),
        "SUE -1~1": lambda x: x.sue.abs() < 1,
        "SUE -2 이하 (크게 나쁨)": lambda x: x.sue <= -2,
        "SUE 2 이상 + 시가 갭 +": lambda x: (x.sue >= 2) & (x.gap > 0),
        "SUE 2 이상 + 시가 갭 +2~10%": lambda x: (x.sue >= 2) & (x.gap > 0.02) & (x.gap < 0.10),
        "SUE 2 이상 + 시가 갭 -": lambda x: (x.sue >= 2) & (x.gap < 0),
        "SUE 2 이상 · 8-K 로 먼저 나온 것": lambda x: (x.sue >= 2) & (x.src == "8-K"),
        "SUE 2 이상 · 10-Q 로만 (늦게 앎)": lambda x: (x.sue >= 2) & (x.src == "10-Q"),
    }
    for per, (a, b) in (("앞 기간 2010~2018 (규칙 고르기)", TRAIN), ("뒤 기간 2019~2026 (확인)", TEST)):
        for h in (5, 20, 60):
            print(f"\n== {per} · {h}거래일 보유 · 비용 뺀 수익, IWM 대비 ==")
            rows = []
            for name, f in sets.items():
                x = t[(t.filed >= a) & (t.filed <= b)]
                rows.append(F.summarize(x[f(x)], name, h))
            show(rows, h)
    print("\n발표 뒤 첫 시가 갭 평균: SUE≥2 %.2f%% · SUE≤-2 %.2f%%" % (t[t.sue >= 2].gap.mean() * 100, t[t.sue <= -2].gap.mean() * 100))
    t.to_csv(os.path.join(os.path.dirname(csv_path), "h2_table.csv"), index=False)
    return t, px


if __name__ == "__main__":
    main(*sys.argv[1:3])
