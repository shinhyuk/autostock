"""최대 수익 후보를 일봉으로 비교 (12/12 사용자: '최대 수익이 나도록 알고리즘·종목 전체 개선').
자료: Yahoo 수정주가 일봉 2000~2026-11 (닷컴 붕괴 후반·2008·2020·2022 포함). TQQQ·SOXL 등 상장 전은 1배 ×3 − 연 3% 로 이어 붙임.
신호는 d 일 종가로 정하고 그 종가에 바꾼다고 봄(lag 1 = 마감 직전 가격으로 매매하는 봇과 같음). '하루 늦게'(lag 2) 결과도 같이.
비용: 바꾼 비중 × 편도 0.1% (0.3% 도 확인).
안전 자산: SHY(단기채), 상장 전(2002-07 이전)은 현금 0%.
사용: python maxret.py <univ 폴더>"""
import sys, datetime as dt
import numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import universe as U

COST = 0.001


def frame(P, syms, start=dt.date(2000, 1, 3)):
    days = sorted(d for d in P["QQQ"] if d >= start)
    X = {}
    for s in syms:
        ser, last, arr = P[s], np.nan, []
        for d in days:
            last = ser.get(d, last)
            arr.append(last)
        X[s] = np.array(arr, float)
    return days, X


def rets(X):
    R = {}
    for s, p in X.items():
        r = np.zeros(len(p))
        r[1:] = p[1:] / p[:-1] - 1
        R[s] = np.nan_to_num(r)
    return R


def sma(p, n):
    c = np.cumsum(np.nan_to_num(p))
    out = np.full(len(p), np.nan)
    out[n - 1:] = (c[n - 1:] - np.concatenate([[0], c[:-n]])) / n
    return out


def vol(r, n=20):
    out = np.full(len(r), np.nan)
    for i in range(n, len(r)):
        out[i] = r[i - n + 1:i + 1].std() * np.sqrt(252)
    return out


def backtest(days, R, W, i0, lag=1):
    """W[i] = {sym: 비중} (i 일 종가 정보). lag 일 뒤부터 적용."""
    eq, prev, out = 1.0, {}, []
    for i in range(i0, len(days)):
        w = W[i - lag] if i - lag >= 0 else {}
        turn = sum(abs(w.get(s, 0) - prev.get(s, 0)) for s in set(w) | set(prev))
        r = sum(wt * R[s][i] for s, wt in w.items()) - COST * turn
        eq *= 1 + r
        out.append(eq)
        # 하루 움직인 뒤 비중
        tot = sum(wt * (1 + R[s][i]) for s, wt in w.items()) + (1 - sum(w.values()))
        prev = {s: wt * (1 + R[s][i]) / tot for s, wt in w.items()} if tot > 0 else {}
    return np.array(out)


def stats(eq, days, i0):
    ds = days[i0:]
    yrs = (ds[-1] - ds[0]).days / 365.25
    cagr = eq[-1] ** (1 / yrs) - 1
    dd = (eq / np.maximum.accumulate(eq) - 1).min()
    r = np.diff(np.log(eq))
    yv = {}
    for k, d in enumerate(ds):
        yv.setdefault(d.year, [eq[k - 1] if k else 1.0, None])[1] = eq[k]
    ann = {y: b / a - 1 for y, (a, b) in yv.items()}
    seg = []
    for a, b in ((2000, 2009), (2010, 2019), (2020, 2026)):
        idx = [k for k, d in enumerate(ds) if a <= d.year <= b]
        e0 = eq[idx[0] - 1] if idx[0] else 1.0
        seg.append((eq[idx[-1]] / e0) ** (365.25 / max(1, (ds[idx[-1]] - ds[idx[0]]).days)) - 1)
    return {"cagr": cagr, "mdd": dd, "vol": r.std() * np.sqrt(252), "worst": min(ann.values()), "ann": ann, "seg": seg,
            "end": eq[-1]}


def main(folder):
    P = U.load_all(folder)
    syms = ["QQQ", "TQQQ", "SPY", "UPRO", "SOXX", "SOXL", "XLK", "TECL", "SHY", "IEF", "TLT", "GLD"]
    days, X = frame(P, syms)
    R = rets(X)
    R["CASH"] = np.zeros(len(days))
    safe = lambda i: "SHY" if np.isfinite(X["SHY"][i]) and days[i] >= dt.date(2002, 8, 1) else "CASH"
    n = len(days)
    i0 = next(i for i, d in enumerate(days) if d >= dt.date(2001, 1, 2))   # 200일 준비 뒤
    S = {}
    hold = lambda s: [{s: 1.0}] * n
    for s in ("SPY", "QQQ", "SOXX", "TQQQ", "SOXL"):
        S[f"{s} 그냥 보유"] = hold(s)
    sm = {k: {u: sma(X[u], k) for u in ("QQQ", "SOXX", "SPY")} for k in (100, 150, 200, 250)}

    def trend(asset, under="QQQ", k=200, band=0.0, w=1.0):
        out, on = [], False
        for i in range(n):
            m = sm[k][under][i]
            if np.isfinite(m):
                if not on and X[under][i] > m * (1 + band): on = True
                elif on and X[under][i] < m * (1 - band): on = False
            out.append(({asset: w, safe(i): 1 - w} if w < 1 else {asset: 1.0}) if on else {safe(i): 1.0})
        return out
    S["QQQ · 200일선 위에서만"] = trend("QQQ")
    S["TQQQ · QQQ 200일선 위에서만"] = trend("TQQQ")
    S["TQQQ · 200일선 ±3% 밴드"] = trend("TQQQ", band=0.03)
    S["TQQQ 50% · 200일선 위 (나머지 단기채)"] = trend("TQQQ", w=0.5)
    S["SOXL · SOXX 200일선 위에서만"] = trend("SOXL", "SOXX")
    S["UPRO · SPY 200일선 위에서만"] = trend("UPRO", "SPY")
    for k in (100, 150, 250):
        S[f"(견고성) TQQQ · {k}일선"] = trend("TQQQ", k=k)

    vq = vol(R["QQQ"], 20)

    def voltgt(target, cap=3.0, filt=True, step=0.0):
        """step>0: 목표 노출이 지금과 step 넘게 다를 때만 바꿈 (매매 횟수·비용 줄이기)."""
        out, cur = [], 0.0
        for i in range(n):
            m = sm[200]["QQQ"][i]
            if not np.isfinite(vq[i]) or (filt and (not np.isfinite(m) or X["QQQ"][i] < m)):
                cur = 0.0
                out.append({safe(i): 1.0}); continue
            e = min(cap, target / max(vq[i], 1e-3))
            if cur and abs(e - cur) <= step:
                e = cur
            cur = e
            if e <= 1:
                out.append({"QQQ": e, safe(i): 1 - e})
            else:                                          # 1~3배: QQQ 와 TQQQ 섞기
                t = (e - 1) / 2
                out.append({"TQQQ": t, "QQQ": 1 - t})
        return out
    for tg in (0.20, 0.30, 0.40):
        S[f"변동성 맞춤 QQQ~TQQQ (목표 {tg:.0%}) + 200일선"] = voltgt(tg)
    S["변동성 맞춤 (목표 30%) 200일선 없이"] = voltgt(0.30, filt=False)
    for tg in (0.30, 0.35, 0.40):
        S[f"변동성 맞춤 (목표 {tg:.0%}) + 200일선 · 0.3배 넘게 바뀔 때만"] = voltgt(tg, step=0.3)

    def rot(cands, k=126, top=1, lev=None):
        out, cur = [], {}
        for i in range(n):
            if i == 0 or days[i].month != days[i - 1].month or not cur:     # 월초에 다시 정함 (그 전 날 종가 정보 → lag 1)
                sc = []
                for s in cands:
                    p = X[s]
                    if i - k >= 0 and np.isfinite(p[i - k]) and np.isfinite(p[i]) and np.isfinite(sma(p[:i + 1], 200)[-1] if i >= 199 else np.nan):
                        m = np.nanmean(p[i - 199:i + 1])
                        if p[i] > m:
                            sc.append((p[i] / p[i - k] - 1, s))
                sc.sort(reverse=True)
                pick = [s for _, s in sc[:top]]
                cur = {(lev or {}).get(s, s): 1 / top for s in pick} if pick else {safe(i): 1.0}
            out.append(cur)
        return out
    S["모멘텀 순환 (QQQ·SOXX·SPY·GLD·TLT 6개월 1위, 월 1회)"] = rot(["QQQ", "SOXX", "SPY", "GLD", "TLT"])
    S["모멘텀 순환 레버리지 (1위의 3배 ETF, 채권·금은 1배)"] = rot(["QQQ", "SOXX", "SPY", "GLD", "TLT"],
                                                       lev={"QQQ": "TQQQ", "SOXX": "SOXL", "SPY": "UPRO"})
    S["조합: TQQQ 200일선 ½ + 변동성 맞춤(30%) ½"] = [
        {k: a.get(k, 0) / 2 + b.get(k, 0) / 2 for k in set(a) | set(b)} for a, b in zip(trend("TQQQ"), voltgt(0.30))]

    global COST
    res = {k: stats(backtest(days, R, W, i0), days, i0) for k, W in S.items()}
    late = {k: stats(backtest(days, R, W, i0, lag=2), days, i0) for k, W in S.items()}
    COST = 0.003
    dear = {k: stats(backtest(days, R, W, i0), days, i0) for k, W in S.items()}
    COST = 0.001
    print(f"기간 {days[i0]} ~ {days[-1]} · 신호 낸 날 종가에 매매 · 편도 비용 0.1%  (오른쪽: 하루 늦게 / 비용 0.3% 일 때 연수익)\n")
    print(f"{'전략':<52}{'연수익':>7}{'최대낙폭':>8}{'변동성':>7}{'최악해':>7}{'수익/낙폭':>8} | 00~09  10~19  20~26 | 1천만원→   | 늦게  비용↑")
    for k in sorted(res, key=lambda k: -res[k]["cagr"]):
        s = res[k]
        print(f"{k:<52}{s['cagr'] * 100:+6.1f}%{s['mdd'] * 100:7.0f}%{s['vol'] * 100:6.0f}%{s['worst'] * 100:+6.0f}%{s['cagr'] / abs(s['mdd']):8.2f} | "
              + " ".join(f"{x * 100:+5.1f}%" for x in s["seg"]) + f" | {s['end'] * 1000:>10,.0f}만 | {late[k]['cagr'] * 100:+5.1f}% {dear[k]['cagr'] * 100:+5.1f}%")
    print("\n연도별 (주요 전략):")
    keys = ["QQQ 그냥 보유", "TQQQ 그냥 보유", "TQQQ · QQQ 200일선 위에서만", "변동성 맞춤 QQQ~TQQQ (목표 30%) + 200일선",
            "변동성 맞춤 (목표 35%) + 200일선 · 0.3배 넘게 바뀔 때만"]
    print("      " + "".join(f"{k[:14]:>16}" for k in keys))
    for y in sorted(res[keys[0]]["ann"]):
        print(f"{y}  " + "".join(f"{res[k]['ann'].get(y, np.nan) * 100:+15.0f}%" for k in keys))


    i = n - 1
    print(f"\n지금({days[i]}): QQQ {X['QQQ'][i]:.2f} · 200일선 {sm[200]['QQQ'][i]:.2f} · 20일 변동성 {vq[i] * 100:.0f}%")


if __name__ == "__main__":
    main(sys.argv[1])
