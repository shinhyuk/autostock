"""공시를 보고 미리 사면 남나 — 가설 3개 백테스트 (12/23 사용자: '뉴스로 하면 다 늦어, DART·미국 공시로 예측').

H1 내부자 장내 매수 (미국 Form 4 거래코드 P): 임원·이사가 자기 돈으로 자사주를 사면 그 뒤 오른다.
H2 실적 서프라이즈 (미국 8-K 실적발표 + 10-Q XBRL EPS / 한국 영업(잠정)실적 공정공시): 좋게 나온 회사는 발표 뒤에도 더 오른다.
H3 회사 스스로 내는 호재 공시 (한국 자기주식취득·소각, 단일판매·공급계약 / 비교로 유상증자·CB·무상증자): 공시 다음 날 사도 남는다.

공통 규칙 (미래 정보 없음):
  - 공시를 본 뒤 처음 살 수 있는 시가에 산다. 미국: 접수 시각이 09:30 ET 전이면 그날 시가, 아니면 다음 거래일 시가.
    한국: 접수 시각 자료가 없어 무조건 다음 거래일 시가 (장중 공시면 하루 늦는 보수적 가정).
  - h 거래일 들고 종가에 판다. 비용: 미국 편도 0.25% + 미끄러짐 0.1%, 한국 편도 0.015% + 매도세 0.2% + 미끄러짐 0.1%.
  - 거래 가능한 종목만: 미국 주가 5달러 이상·20일 평균 거래대금 200만 달러 이상 / 한국 1,000원 이상·10억원 이상.
  - 규칙(문턱값)은 앞 기간(미국 2010~2018, 한국 2016~2021)에서만 고르고 뒤 기간에서 확인.
"""
import datetime as dt, json, math, os, sys, zoneinfo
import numpy as np
import pandas as pd

ET = zoneinfo.ZoneInfo("America/New_York")
COST = {"US": (0.0035, 0.0035), "KR": (0.00115, 0.00315)}      # (살 때, 팔 때)
MINPX = {"US": 5.0, "KR": 1000.0}
MINDV = {"US": 2e6, "KR": 1e9}


class PX:
    def __init__(self, folder):
        self.folder, self.cache = folder, {}

    def get(self, sym):
        if sym in self.cache:
            return self.cache[sym]
        p = os.path.join(self.folder, sym.replace("/", "_") + ".npz")
        d = None
        if os.path.exists(p):
            z = np.load(p)
            d = {k: z[k] for k in z.files}
            ok = ~np.isnan(d["c"]) & ~np.isnan(d["o"]) & (d["o"] > 0) & (d["c"] > 0)
            d = {k: v[ok] for k, v in d.items()}
            if len(d["d"]) < 30:
                d = None
            else:
                dv = d["raw"].astype(float) * d["v"]
                d["dv20"] = pd.Series(dv).rolling(20, min_periods=5).mean().shift(1).values   # 그 전날까지 20일 평균
        self.cache[sym] = d
        return d


def ordinal(x):
    return x.toordinal() if hasattr(x, "toordinal") else dt.date.fromisoformat(str(x)[:10]).toordinal()


def entry_us(d, ann_utc):
    """미국: 접수 시각(UTC) → 처음 살 수 있는 날의 인덱스."""
    t = pd.Timestamp(ann_utc).tz_convert(ET) if pd.Timestamp(ann_utc).tzinfo else pd.Timestamp(ann_utc).tz_localize("UTC").tz_convert(ET)
    day = t.date().toordinal()
    pre = (t.hour, t.minute) < (9, 30)
    i = int(np.searchsorted(d["d"], day, side="left" if pre else "right"))
    return i, day


def entry_kr(d, date):
    day = ordinal(date)
    return int(np.searchsorted(d["d"], day, side="right")), day


def event_table(ev, px, mkt, horizons=(1, 5, 20, 60), bench=None):
    """ev: DataFrame(sym, when, ...) → 사건마다 수익률 표. bench: {이름: npz 같은 dict} (같은 기간 지수 시가→종가)."""
    out = []
    cb, cs = COST[mkt]
    for r in ev.itertuples(index=False):
        d = px.get(r.sym)
        if d is None:
            continue
        i, day = entry_us(d, r.when) if mkt == "US" else entry_kr(d, r.when)
        if i <= 1 or i >= len(d["d"]) - 1 or d["d"][i] - day > 7:
            continue
        rawp = float(d["raw"][i - 1])
        dv = d["dv20"][i]
        if not (rawp >= MINPX[mkt] and dv == dv and dv >= MINDV[mkt]):
            continue
        row = dict(r._asdict())
        row.update(entry=int(d["d"][i]), px=rawp, dv=float(dv))
        o = float(d["o"][i])
        # 공시 전후: 공시일 당일(시가→종가)과 그 뒤 첫 시가까지의 갭
        j0 = int(np.searchsorted(d["d"], day))
        if mkt == "KR" and j0 < len(d["d"]) and d["d"][j0] == day and j0 >= 1:
            row["day0"] = float(d["c"][j0] / d["o"][j0] - 1)
            row["gap"] = float(d["o"][i] / d["c"][j0] - 1)
            row["pre5"] = float(d["c"][j0] / d["c"][max(0, j0 - 5)] - 1)
        else:
            row["gap"] = float(o / d["c"][i - 1] - 1)
            row["pre5"] = float(d["c"][i - 1] / d["c"][max(0, i - 6)] - 1)
        for h in horizons:
            k = i + h - 1
            if k >= len(d["d"]):
                row[f"r{h}"] = np.nan
                continue
            g = float(d["c"][k] / o)
            row[f"r{h}"] = g * (1 - cb) * (1 - cs) - 1       # 비용 뺀 수익
            if bench is not None:
                b = bench.get(row.get("bench_key", "main")) or bench["main"]
                bi = int(np.searchsorted(b["d"], d["d"][i]))
                bk = int(np.searchsorted(b["d"], d["d"][k]))
                if bi < len(b["d"]) and bk < len(b["d"]) and b["d"][bi] == d["d"][i]:
                    row[f"x{h}"] = row[f"r{h}"] - float(b["c"][bk] / b["o"][bi] - 1)
                else:
                    row[f"x{h}"] = np.nan
        out.append(row)
    return pd.DataFrame(out)


def tstat(x):
    x = pd.Series(x).dropna()
    return x.mean() / x.std() * math.sqrt(len(x)) if len(x) > 2 and x.std() > 0 else float("nan")


def summarize(t, label, h=20):
    x = t[f"x{h}"].dropna() if f"x{h}" in t else t[f"r{h}"].dropna()
    r = t[f"r{h}"].dropna()
    return {"label": label, "n": len(r), "r": r.mean(), "med": r.median(), "x": x.mean(), "t": tstat(x),
            "win": (r > 0).mean() if len(r) else np.nan}


def simulate(t, px, hold, slots, mkt, d0, d1, cal, prio="score"):
    """사건표 → 포트폴리오: 살 날 시가에 (현재 자산 ÷ slots)씩, hold 거래일 뒤 종가에 판다. 빈 칸 없으면 건너뜀."""
    cb, cs = COST[mkt]
    t = t[(t.entry >= d0) & (t.entry <= d1)].copy()
    if prio in t:
        t = t.sort_values(["entry", prio], ascending=[True, False])
    byday = {k: g for k, g in t.groupby("entry")}
    cash, pos, eq, days, n = 1.0, [], [], [], 0
    for day in cal[(cal >= d0) & (cal <= d1)]:
        val = cash + sum(p["q"] * p["last"] for p in pos)
        if day in byday:
            for r in byday[day].itertuples(index=False):
                if len(pos) >= slots or any(p["sym"] == r.sym for p in pos):
                    continue
                d = px.get(r.sym)
                i = int(np.searchsorted(d["d"], day))
                if i >= len(d["d"]) or d["d"][i] != day:
                    continue
                a = min(cash, val / slots)
                if a <= 0:
                    break
                cash -= a
                pos.append({"sym": r.sym, "q": a * (1 - cb) / float(d["o"][i]), "i": i, "end": i + hold - 1, "d": d,
                            "last": float(d["o"][i])})
                n += 1
        keep = []
        for p in pos:
            d = p["d"]
            j = int(np.searchsorted(d["d"], day))
            if j < len(d["d"]) and d["d"][j] == day:
                p["last"] = float(d["c"][j])
                if j >= p["end"]:
                    cash += p["q"] * p["last"] * (1 - cs)
                    continue
            elif j >= len(d["d"]):                        # 자료 끝 (상장폐지 등) → 마지막 값에 정리
                cash += p["q"] * p["last"] * (1 - cs)
                continue
            keep.append(p)
        pos = keep
        eq.append(cash + sum(p["q"] * p["last"] for p in pos))
        days.append(day)
    s = pd.Series(eq, index=[dt.date.fromordinal(int(x)) for x in days])
    return s, n


def stats(s):
    yrs = (s.index[-1] - s.index[0]).days / 365.25
    r = s.pct_change().dropna()
    return {"cagr": s.iloc[-1] ** (1 / yrs) - 1, "mdd": float((s / s.cummax() - 1).min()),
            "sharpe": r.mean() / r.std() * math.sqrt(252) if r.std() > 0 else 0}


def bench_series(b, cal, d0, d1):
    m = (b["d"] >= d0) & (b["d"] <= d1)
    return pd.Series(b["c"][m] / b["c"][m][0], index=[dt.date.fromordinal(int(x)) for x in b["d"][m]])
