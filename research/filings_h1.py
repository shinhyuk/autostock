"""H1 내부자 장내 매수 (미국 Form 4, 거래코드 P).
사용: python research/filings_h1.py <insider_buys.csv> <미국 일봉 폴더>
사건 = 같은 회사·같은 제출일의 장내 매수 Form 4 묶음. 제출 시각 자료가 없어 다음 거래일 시가에 산다고 봄.
특징: 30일 안에 산 내부자 수(무리 매수), 금액, CEO·CFO 여부, 보유 증가율, '정기 매수'(지난 3년 같은 달마다 산 사람) 여부.
대조군: 같은 종목의 같은 해 아무 날 (생존 편향·종목 성격 효과를 빼려고)."""
import sys, os, re
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F

TRAIN = (pd.Timestamp("2010-01-01"), pd.Timestamp("2018-12-31"))
TEST = (pd.Timestamp("2019-01-01"), pd.Timestamp("2026-12-31"))


def build(path):
    d = pd.read_csv(path, parse_dates=["filed", "tdate"], dtype={"plan": str, "cik": str, "owner": str}, low_memory=False)
    d = d[d.ticker.str.match(r"^[A-Z]{1,5}$", na=False) & d.filed.notna()]
    d = d[(d.filed - d.tdate).dt.days.between(0, 10)]
    d = d[d.rel.fillna("").str.contains("D|O")]                       # 10% 주주만인 경우 제외 (펀드 매매)
    d["exec"] = d.title.fillna("").str.contains(r"CEO|Chief Executive|President|CFO|Chief Financial", case=False, regex=True)
    # 정기 매수: 그 사람이 지난 3년 모두 같은 달에 산 적 있음 (Cohen·Malloy·Pomorski 2012)
    d["ym"] = d.filed.dt.year * 12 + d.filed.dt.month
    have = set(zip(d.owner, d.filed.dt.year, d.filed.dt.month))
    d["routine"] = [all((o, y - k, m) in have for k in (1, 2, 3)) for o, y, m in zip(d.owner, d.filed.dt.year, d.filed.dt.month)]
    d = d.sort_values("filed")
    g = d.groupby(["ticker", "filed"]).agg(value=("value", "sum"), n_day=("owner", "nunique"), exec_=("exec", "max"),
                                           routine=("routine", "min"), pct=("pct", "max"), plan=("plan", "first"),
                                           cik=("cik", "first")).reset_index()
    # 30일 안의 서로 다른 내부자 수와 금액 (그날까지)
    out = []
    for tk, gg in d.groupby("ticker"):
        fs, ow, vv = gg.filed.values, gg.owner.values, gg.value.values
        for f in np.unique(fs):
            m = (fs <= f) & (fs > f - np.timedelta64(30, "D"))
            out.append((tk, pd.Timestamp(f), len(set(ow[m])), vv[m].sum()))
    c = pd.DataFrame(out, columns=["ticker", "filed", "n30", "v30"])
    g = g.merge(c, on=["ticker", "filed"])
    g["sym"] = g.ticker
    g["when"] = g.filed.dt.strftime("%Y-%m-%d") + "T21:00:00Z"        # 제출 시각 모름 → 장 마감 뒤로 보고 다음 날 시가
    return g


def placebo(ev, seed=0):
    rng = np.random.default_rng(seed)
    p = ev[["sym", "filed"]].copy()
    p["filed"] = [pd.Timestamp(f.year, 1, 1) + pd.Timedelta(days=int(rng.integers(0, 365))) for f in p.filed]
    p["when"] = p.filed.dt.strftime("%Y-%m-%d") + "T21:00:00Z"
    return p


def show(rows, h=20):
    print(f"{'':<44}{'건수':>7}{f'{h}일 평균':>10}{'중앙값':>8}{'지수 대비':>9}{'t':>6}{'이긴 비율':>9}")
    for s in rows:
        print(f"{s['label']:<44}{s['n']:>7}{s['r'] * 100:>9.2f}%{s['med'] * 100:>7.2f}%{s['x'] * 100:>8.2f}%{s['t']:>6.1f}{s['win'] * 100:>8.0f}%")


def main(csv_path, pxdir):
    px = F.PX(pxdir)
    ev = build(csv_path)
    print(f"사건 {len(ev):,} (회사·제출일), 종목 {ev.sym.nunique():,}", file=sys.stderr)
    iwm = px.get("IWM")
    t = F.event_table(ev, px, "US", bench={"main": iwm})
    have = t.sym.nunique() / ev.sym.nunique()
    print(f"주가 있는 사건 {len(t):,} (종목의 {have * 100:.0f}% · 나머지는 상장폐지 등으로 야후 자료 없음 또는 거래 조건 미달)")
    pl = F.event_table(placebo(ev), px, "US", bench={"main": iwm})
    t["filed"] = pd.to_datetime(t.filed)
    pl["filed"] = pd.to_datetime(pl.filed)
    sets = {
        "모든 장내 매수 (임원·이사)": lambda x: x.n30 >= 1,
        "대조군: 같은 종목 아무 날": None,
        "무리 매수: 30일 안 3명 이상": lambda x: x.n30 >= 3,
        "CEO·CFO 매수": lambda x: x.exec_,
        "CEO·CFO 10만 달러 이상": lambda x: x.exec_ & (x.value >= 1e5),
        "정기 매수 아님 (기회성)": lambda x: ~x.routine,
        "보유 10% 이상 늘림": lambda x: x.pct >= 10,
        "기회성 + 3명 이상": lambda x: (~x.routine) & (x.n30 >= 3),
        "기회성 + CEO·CFO + 10만 달러 이상": lambda x: (~x.routine) & x.exec_ & (x.value >= 1e5),
        "100만 달러 이상": lambda x: x.v30 >= 1e6,
    }
    for per, (a, b) in (("앞 기간 2010~2018 (규칙 고르기)", TRAIN), ("뒤 기간 2019~2026 (확인)", TEST)):
        for h in (5, 20, 60):
            print(f"\n== {per} · {h}거래일 보유 · 비용 뺀 수익, IWM(소형주 지수) 대비 ==")
            rows = []
            for name, f in sets.items():
                if f is None:
                    x = pl[(pl.filed >= a) & (pl.filed <= b)]
                else:
                    x = t[(t.filed >= a) & (t.filed <= b)]
                    x = x[f(x)]
                rows.append(F.summarize(x, name, h))
            show(rows, h)
    # 공시 전에 이미 얼마나 움직였나
    print("\n공시 전 5일 평균 움직임(산 날까지): %.2f%% · 사는 날 시가 갭: %.2f%%" % (t.pre5.mean() * 100, t.gap.mean() * 100))
    t.to_csv(os.path.join(os.path.dirname(csv_path), "h1_table.csv"), index=False)
    return t, pl, px


if __name__ == "__main__":
    main(*sys.argv[1:3])
