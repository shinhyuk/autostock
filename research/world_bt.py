"""세계에서 많이 쓰는 전략들을 같은 조건으로 비교 (12/24 사용자: '전세계 모든 계획을 다 확인해서 이겨봐').

비교 대상 = 지금 봇의 핵심 ETF 규칙 (autostock/core.py: QQQ 200일선 위에서 변동성 35% 맞춤, QQQ~TQQQ).
전략은 논문·유명 운용 방식 그대로의 기본값으로 미리 정함 (결과 보고 고치지 않음). 1등 후보만 따로 값 바꿔 보기.

조건
  - 기간 2007-07 ~ 2026-12 (2008 금융위기·2020 코로나·2022 금리 급등 포함). 앞 2007-07~2016 / 뒤 2017~2026 따로도.
  - 신호는 그날 종가까지로 정하고 그 종가에 바꾼다고 봄 (봇처럼 마감 직전 매매). '하루 늦게'도 같이.
  - 비용: 바꾼 비중 × 편도 0.1% (0.3% 도). 안 쓰는 돈은 단기 국채 금리(^IRX).
  - 레버리지 ETF 상장 전: 1배 × 배수 − 연 3% 로 이어 붙임 (TQQQ 2010, UPRO·TMF 2009).
  - 한국 증권사(한국투자)로 살 수 있는 미국 ETF 만 실제 후보. 비트코인은 참고용 (국내 증권사로 현물 ETF 매매 막힘).
사용: python research/world_bt.py <일봉 폴더(yahoo_daily.py)>"""
import sys, os, datetime as dt, math
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
START, MID, END = pd.Timestamp("2007-07-02"), pd.Timestamp("2017-01-01"), pd.Timestamp("2026-12-31")
COST = 0.001
LEV = {"TQQQ": ("QQQ", 3), "UPRO": ("SPY", 3), "TMF": ("TLT", 3), "SSO": ("SPY", 2), "QLD": ("QQQ", 2), "UGL": ("GLD", 2)}


def load(folder):
    C, O, H, L = {}, {}, {}, {}
    for f in os.listdir(folder):
        if not f.endswith(".npz"):
            continue
        z = np.load(os.path.join(folder, f))
        idx = pd.to_datetime([dt.date.fromordinal(int(x)) for x in z["d"]])
        C[f[:-4]] = pd.Series(z["c"], idx)
        O[f[:-4]] = pd.Series(z["o"], idx)
        H[f[:-4]] = pd.Series(z["h"], idx)
        L[f[:-4]] = pd.Series(z["l"], idx)
    days = C["SPY"].index
    C = pd.DataFrame({k: v[~v.index.duplicated()].reindex(days).ffill(limit=5) if k in ("^KS11", "069500.KS", "122630.KS", "BTC-USD")
                      else v[~v.index.duplicated()].reindex(days) for k, v in C.items()})
    O = pd.DataFrame({k: v[~v.index.duplicated()].reindex(days) for k, v in O.items()})
    load.H = pd.DataFrame({k: v[~v.index.duplicated()].reindex(days) for k, v in H.items()})
    load.L = pd.DataFrame({k: v[~v.index.duplicated()].reindex(days) for k, v in L.items()})
    R = C.pct_change(fill_method=None)
    cash = (C["^IRX"].ffill() / 100 / 252).fillna(0)
    for s, (b, k) in LEV.items():                            # 상장 전은 합성
        syn = k * R[b] - 0.03 / 252
        R[s] = R[s].where(C[s].notna() & C[s].shift().notna(), syn)
    return C, O, R, cash


def month_end(days):
    m = pd.Series(days.month, days)
    return np.array((m != m.shift(-1)).values, copy=True)


def simulate(R, cash, W, start=START, end=END, lag=1, cost=COST):
    """W: DataFrame (날짜 × 종목) 목표 비중, NaN 행 = 안 바꿈. lag=1: 그날 종가에 바꿈 → 다음 날 수익부터."""
    days = R.index
    Wv = W.reindex(columns=sorted(W.columns)).values
    cols = sorted(W.columns)
    Rv = R[cols].fillna(0).values
    cv = cash.values
    i0 = int(np.searchsorted(days, start))
    i1 = int(np.searchsorted(days, end, side="right"))
    hold = np.zeros(len(cols))
    eq, out, turn = 1.0, [], 0.0
    for i in range(i0, i1):
        j = i - lag
        if j >= 0 and not np.isnan(Wv[j]).all():
            tgt = np.nan_to_num(Wv[j])
            t = np.abs(tgt - hold).sum()
            turn += t
            eq *= 1 - cost * t
            hold = tgt.copy()
        r = (hold * Rv[i]).sum() + (1 - hold.sum()) * cv[i]
        eq *= 1 + r
        g = hold * (1 + Rv[i])
        tot = g.sum() + (1 - hold.sum()) * (1 + cv[i])
        hold = g / tot if tot > 0 else hold
        out.append(eq)
    s = pd.Series(out, days[i0:i1])
    years = (days[i1 - 1] - days[i0]).days / 365.25
    return s, turn / years


def stats(s):
    if len(s) < 50:
        return None
    y = (s.index[-1] - s.index[0]).days / 365.25
    r = s.pct_change().dropna()
    cagr = s.iloc[-1] ** (1 / y) - 1
    mdd = (s / s.cummax() - 1).min()
    yr = s.groupby(s.index.year).last() / s.groupby(s.index.year).last().shift().fillna(1) - 1
    return {"cagr": cagr, "mdd": mdd, "sharpe": r.mean() / r.std() * math.sqrt(252) if r.std() > 0 else 0, "worst": yr.min(),
            "vol": r.std() * math.sqrt(252)}


# ── 전략들: (C, R, ...) → 목표 비중 DataFrame ──────────────────────────────

def hold(C, w, every="M"):
    """고정 비중, 월말(M)·분기말(Q)·연말(Y)에 맞춤."""
    days = C.index
    W = pd.DataFrame(np.nan, days, list(w))
    me = month_end(days)
    q = np.array(me & np.isin(days.month, [3, 6, 9, 12]) if every == "Q" else me & (days.month == 12) if every == "Y" else me, copy=True)
    q[0] = True
    for s, x in w.items():
        W.loc[q, s] = x
    return W


def core_rule(C, risk_off=None, lb=126, vix=None, target=None, base="QQQ", lev="TQQQ", fast=1):
    """지금 봇: autostock.core (QQQ 200일선, 20일 변동성 35% 맞춤, 0.3배 넘게 바뀔 때만).
    risk_off: 200일선 아래일 때 대신 들 자산 후보 (lb 일 수익이 가장 좋은 것, 0 이하면 현금).
    vix: 'off' = VIX 가 VIX3M 보다 높으면(공포 곡선 역전) 주식 0 / 'half' = 노출 절반.
    target: 변동성 목표 바꿔 보기 (기본 core.TARGET_VOL).
    fast: 추세 판단의 빠른 선. 1 = 가격 > 200일선 (12/23 까지 봇, 이 파일의 비교 기준) / 50 = 골든크로스 (12/24 부터 봇)."""
    from autostock import core
    qc = C[base].values
    W = pd.DataFrame(np.nan, C.index, [base, lev] + (risk_off or []))
    e, last = 0.0, None
    old_t, old_f = core.TARGET_VOL, core.FAST_N
    core.FAST_N = fast
    if target:
        core.TARGET_VOL = target
    inv = (C["^VIX"] > C["^VIX3M"]).values if vix else None
    try:
        for i in range(260, len(qc)):
            sig = core.signal(list(qc[i - 260:i + 1]), e)
            e = sig["e"]
            ee = e
            if vix and inv[i]:
                ee = 0.0 if vix == "off" else e / 2
            w = core.weights(ee)
            row = {base: w.get("QQQ", 0.0), lev: w.get("TQQQ", 0.0)}
            if risk_off and ee <= 0 and not (vix == "off" and inv[i] and sig["above"]):
                row.update(risk_off_pick(C, i, risk_off, lb))
            if row != last:
                W.iloc[i] = [row.get(c, 0.0) for c in W.columns]
                last = row
    finally:
        core.TARGET_VOL, core.FAST_N = old_t, old_f
    return W


def risk_off_pick(C, i, assets, lb=126):
    """200일선 아래일 때: lb 일 수익이 가장 좋은 안전 자산 (0 보다 낮으면 현금)."""
    best, bs = None, 0.0
    for a in assets:
        p = C[a].values
        if lb == 0:
            return {a: 1.0}
        if i >= lb and not np.isnan(p[i - lb]) and not np.isnan(p[i]):
            r = p[i] / p[i - lb] - 1
            if r > bs:
                best, bs = a, r
    return {best: 1.0} if best else {}


def mom(C, n, skip=0):
    return C.shift(skip) / C.shift(n) - 1


def gtaa(C, assets=("SPY", "EFA", "IEF", "DBC", "VNQ"), n=210):
    """Faber(2007) 10개월 이동평균: 월말에 각 자산이 10개월선 위면 1/N, 아니면 현금."""
    days = C.index
    me = month_end(days)
    sma = C[list(assets)].rolling(n).mean()
    W = pd.DataFrame(np.nan, days, list(assets))
    above = (C[list(assets)] > sma).astype(float) / len(assets)
    W[me] = above[me]
    return W


def tsmom(C, assets=("SPY", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ"), n=252):
    """Moskowitz·Ooi·Pedersen(2012) 시계열 모멘텀, 사는 쪽만: 12개월 수익 > 0 인 자산을 변동성 반비례로 (합 1 이하)."""
    days = C.index
    me = month_end(days)
    m = mom(C[list(assets)], n)
    v = C[list(assets)].pct_change(fill_method=None).rolling(63).std() * math.sqrt(252)
    raw = (m > 0).astype(float) * (0.10 / v)                 # 자산마다 변동성 10% 목표
    raw = raw.div(np.maximum(raw.sum(axis=1), 1.0), axis=0)    # 합 1 넘으면 줄임 (레버리지 없음)
    W = pd.DataFrame(np.nan, days, list(assets))
    W[me] = raw[me].fillna(0)
    return W


def gem(C, cash_ret):
    """Antonacci 듀얼 모멘텀(GEM): 미국(SPY) 12개월 > 단기채 → SPY·EFA 중 강한 쪽, 아니면 AGG."""
    days = C.index
    me = month_end(days)
    m = mom(C[["SPY", "EFA", "AGG"]], 252)
    cash12 = (1 + cash_ret).rolling(252).apply(np.prod, raw=True) - 1
    W = pd.DataFrame(np.nan, days, ["SPY", "EFA", "AGG"])
    for i in np.where(me)[0]:
        if np.isnan(m["SPY"].iloc[i]):
            continue
        if m["SPY"].iloc[i] > cash12.iloc[i]:
            W.iloc[i] = [1, 0, 0] if m["SPY"].iloc[i] >= m["EFA"].iloc[i] else [0, 1, 0]
        else:
            W.iloc[i] = [0, 0, 1]
    return W


def adm(C):
    """가속 듀얼 모멘텀: (1+3+6개월 수익) 평균이 SPY·EFA 중 높은 쪽, 둘 다 0 이하면 TLT."""
    days = C.index
    me = month_end(days)
    sc = sum(mom(C[["SPY", "EFA"]], n) for n in (21, 63, 126)) / 3
    W = pd.DataFrame(np.nan, days, ["SPY", "EFA", "TLT"])
    for i in np.where(me)[0]:
        a, b = sc["SPY"].iloc[i], sc["EFA"].iloc[i]
        if np.isnan(a) or np.isnan(b):
            continue
        W.iloc[i] = [1, 0, 0] if max(a, b) > 0 and a >= b else [0, 1, 0] if max(a, b) > 0 else [0, 0, 1]
    return W


def m13612w(C, cols):
    return 12 * mom(C[cols], 21) + 4 * mom(C[cols], 63) + 2 * mom(C[cols], 126) + mom(C[cols], 252)


def vaa(C, off=("SPY", "EFA", "EEM", "AGG"), dfn=("LQD", "IEF", "SHY")):
    """Keller(2017) VAA-G4: 공격 자산 4개 모멘텀(13612W)이 모두 + 면 그중 1등, 하나라도 - 면 방어 자산 중 1등."""
    days = C.index
    me = month_end(days)
    mo, md = m13612w(C, list(off)), m13612w(C, list(dfn))
    cols = list(off) + list(dfn)
    W = pd.DataFrame(np.nan, days, cols)
    for i in np.where(me)[0]:
        a, d = mo.iloc[i], md.iloc[i]
        if a.isna().any() or d.isna().any():
            continue
        pick = a.idxmax() if (a > 0).all() else d.idxmax()
        W.iloc[i] = [1.0 if c == pick else 0.0 for c in cols]
    return W


def rotation(C, cash_ret, assets, k=3, n=252, skip=21, trend=None):
    """횡단면 모멘텀: 월말에 (n-skip) 모멘텀 상위 k 개 1/k. 그 자산의 12개월 수익이 단기채보다 낮으면 그 몫은 현금.
    trend: 이 종목이 200일선 아래면 전부 현금 (예: SPY)."""
    days = C.index
    me = month_end(days)
    m = mom(C[list(assets)], n, skip)
    m12 = mom(C[list(assets)], 252)
    cash12 = (1 + cash_ret).rolling(252).apply(np.prod, raw=True) - 1
    sma = C[trend].rolling(200).mean() if trend else None
    W = pd.DataFrame(np.nan, days, list(assets))
    for i in np.where(me)[0]:
        row = m.iloc[i].dropna()
        w = dict.fromkeys(assets, 0.0)
        if len(row) >= k and not (trend and C[trend].iloc[i] < sma.iloc[i]):
            for s in row.nlargest(k).index:
                if m12[s].iloc[i] > cash12.iloc[i]:
                    w[s] = 1.0 / k
        W.iloc[i] = [w[s] for s in assets]
    return W


def inv_vol(C, assets=("SPY", "TLT", "GLD", "DBC"), target=None, cap=3.0):
    """위험 균형: 60일 변동성 반비례 비중 (월 1회). target 이 있으면 전체 변동성을 맞추려 레버리지(최대 cap, 빌린 돈은 현금+1%)."""
    days = C.index
    me = month_end(days)
    R = C[list(assets)].pct_change(fill_method=None)
    v = R.rolling(60).std() * math.sqrt(252)
    w = (1 / v).div((1 / v).sum(axis=1), axis=0)
    if target:
        pv = (R * w.shift()).sum(axis=1).rolling(60).std() * math.sqrt(252)
        w = w.mul(np.minimum(cap, target / pv), axis=0)
    W = pd.DataFrame(np.nan, days, list(assets))
    W[me] = w[me]
    return W


def halloween(C, s="SPY"):
    days = C.index
    W = pd.DataFrame(np.nan, days, [s])
    inn = np.isin(days.month, [11, 12, 1, 2, 3, 4]).astype(float)
    ch = np.r_[True, inn[1:] != inn[:-1]]
    nxt = np.r_[inn[1:], inn[-1]]                              # 내일 들어갈지 (오늘 종가에 정함)
    ch = np.r_[True, nxt[1:] != nxt[:-1]]
    W.loc[ch, s] = nxt[ch]
    return W


def turn_of_month(C, s="SPY", before=1, after=3):
    """월말 마지막 거래일부터 다음 달 첫 3거래일까지만 보유 (Lakonishok·Smidt 1988, Ariel 1987)."""
    days = C.index
    m = pd.Series(days.month, days)
    newm = (m != m.shift()).values
    pos = np.zeros(len(days))
    for i in np.where(newm)[0]:
        pos[max(0, i - before):i + after] = 1.0
    nxt = np.r_[pos[1:], 0]                                     # 오늘 종가에 내일 보유를 정함
    ch = np.r_[True, nxt[1:] != nxt[:-1]]
    W = pd.DataFrame(np.nan, days, [s])
    W.loc[ch, s] = nxt[ch]
    return W


def vix_regime(C, s="TQQQ", trend="QQQ"):
    """VIX < VIX 3개월 (선물 곡선 정상) 이고 QQQ 200일선 위일 때만 보유."""
    days = C.index
    ok = (C["^VIX"] < C["^VIX3M"]) & (C[trend] > C[trend].rolling(200).mean())
    nxt = ok.astype(float).values
    ch = np.r_[True, nxt[1:] != nxt[:-1]]
    W = pd.DataFrame(np.nan, days, [s])
    W.loc[ch, s] = nxt[ch]
    return W


def trend200(C, s, base=None, n=200):
    base = base or s
    days = C.index
    nxt = (C[base] > C[base].rolling(n).mean()).astype(float).values
    ch = np.r_[True, nxt[1:] != nxt[:-1]]
    W = pd.DataFrame(np.nan, days, [s])
    W.loc[ch, s] = nxt[ch]
    return W


def _daily(nxt, days, s):
    nxt = np.nan_to_num(np.asarray(nxt, float))
    ch = np.r_[True, nxt[1:] != nxt[:-1]]
    W = pd.DataFrame(np.nan, days, [s])
    W.loc[ch, s] = nxt[ch]
    return W


def rsi(p, n=2):
    d = p.diff()
    up, dn = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def rsi2(C, s="SPY", sig=None, trend=True):
    """Connors RSI(2): 200일선 위에서 RSI(2) < 10 이면 사고, 종가가 5일선 위로 오면 팜."""
    sig = sig or s
    p = C[sig]
    r, m5, m200 = rsi(p).values, p.rolling(5).mean().values, p.rolling(200).mean().values
    pos, h = np.zeros(len(p)), 0.0
    for i in range(len(p)):
        if h == 0 and r[i] < 10 and (not trend or p.values[i] > m200[i]):
            h = 1.0
        elif h == 1 and p.values[i] > m5[i]:
            h = 0.0
        pos[i] = h
    return _daily(pos, C.index, s)


def ibs(C, s="SPY", sig=None, lo=0.2):
    """IBS: 종가가 그날 범위 아래 20% 이면 사서, 위 쪽(>0.8)으로 마감하거나 3일 지나면 팜 (지수 단기 되돌림)."""
    sig = sig or s
    H, L = load.H[sig], load.L[sig]
    x = ((C[sig] - L) / (H - L)).values
    pos, h, k = np.zeros(len(x)), 0.0, 0
    for i in range(len(x)):
        if h == 0 and x[i] < lo:
            h, k = 1.0, 0
        elif h == 1:
            k += 1
            if x[i] > 0.8 or k >= 3:
                h = 0.0
        pos[i] = h
    return _daily(pos, C.index, s)


def golden(C, s, base, a=50, b=200):
    return _daily((C[base].rolling(a).mean() > C[base].rolling(b).mean()).astype(float).values, C.index, s)


def blend(*parts):
    """(비중, W) 여러 개를 합침 (각 W 는 앞 값으로 채운 뒤 비중 곱)."""
    cols = sorted(set().union(*[set(W.columns) for _, W in parts]))
    out = None
    for f, W in parts:
        X = W.ffill().reindex(columns=cols).fillna(0) * f
        out = X if out is None else out + X
    ch = out.diff().abs().sum(axis=1) > 1e-9
    ch.iloc[0] = True
    return out.where(ch)


def overnight(C, O, s="QQQ"):
    """종가에 사서 다음 날 시가에 팔기 (밤사이만). 하루 두 번 매매."""
    r = (O[s] / C[s].shift() - 1).fillna(0)
    return r


COUNTRIES = ["SPY", "EWJ", "EWY", "EWZ", "EWG", "EWU", "EWC", "EWA", "EWT", "EWW", "EWH", "EWS", "EWQ", "EWL", "EWP", "EWI",
             "EWN", "EWD", "FXI", "INDA"]
SECTORS = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB"]


def main(folder):
    C, O, R, cash = load(folder)
    print(f"자료 {C.index[0].date()} ~ {C.index[-1].date()} · 자산 {C.shape[1]}개", file=sys.stderr)
    S = {}

    def run(name, W, group, start=START, note=""):
        s, to = simulate(R, cash, W, start)
        if stats(s) is None:
            return
        a = stats(s[s.index < MID]) if start < MID else None
        b = stats(s[s.index >= MID] / s[s.index < MID].iloc[-1]) if start < MID else stats(s)
        s1, _ = simulate(R, cash, W, start, lag=2)
        s3, _ = simulate(R, cash, W, start, cost=0.003)
        S[name] = {"group": group, "st": stats(s), "a": a, "b": b, "late": stats(s1)["cagr"], "cost3": stats(s3)["cagr"], "turn": to,
                   "note": note, "eq": s}
        print(f"  {name}: {stats(s)['cagr'] * 100:+.1f}%", file=sys.stderr)

    # 기준
    run("SPY 그냥 보유", hold(C, {"SPY": 1}, "Y"), "기준")
    run("QQQ 그냥 보유", hold(C, {"QQQ": 1}, "Y"), "기준")
    run("60/40 (SPY 60·IEF 40, 월 1회)", hold(C, {"SPY": .6, "IEF": .4}), "기준")
    run("★ 지금 봇 핵심 규칙 (QQQ~TQQQ·200일선·변동성 35%)", core_rule(C), "기준")
    run("12/24 봇 핵심 규칙 (골든크로스 50/200)", core_rule(C, fast=50), "기준")
    # 추세·자산배분
    run("Faber GTAA 5자산 10개월선", gtaa(C), "추세·자산배분")
    run("시계열 모멘텀 8자산 (사는 쪽만, 변동성 반비례)", tsmom(C), "추세·자산배분")
    run("Antonacci 듀얼 모멘텀 GEM", gem(C, cash), "추세·자산배분")
    run("가속 듀얼 모멘텀 (SPY·EFA / TLT)", adm(C), "추세·자산배분")
    run("Keller VAA-G4", vaa(C), "추세·자산배분")
    run("핵심 규칙 + 하락 땐 TLT·GLD 중 강한 쪽", core_rule(C, ["TLT", "GLD"]), "추세·자산배분")
    run("핵심 규칙 + 하락 땐 TLT·GLD·UUP 중 강한 쪽", core_rule(C, ["TLT", "GLD", "UUP"]), "추세·자산배분")
    # 순환
    run("국가 ETF 순환 (20개국, 12-1 모멘텀 상위 3)", rotation(C, cash, COUNTRIES), "순환")
    run("미국 섹터 순환 (9개, 6개월 상위 3, SPY 200일선)", rotation(C, cash, SECTORS, 3, 126, 0, "SPY"), "순환")
    run("섹터+반도체 순환 (SMH 포함, 6개월 상위 2, QQQ 200일선)", rotation(C, cash, SECTORS + ["SMH"], 2, 126, 0, "QQQ"), "순환")
    run("팩터 ETF 순환 (MTUM·USMV·QUAL·VLUE·SPY, 6개월 1등) 2014~", rotation(C, cash, ["MTUM", "USMV", "QUAL", "VLUE", "SPY"], 1, 126, 0),
        "순환", pd.Timestamp("2014-07-01"))
    # 고정 비중·위험 균형
    run("올웨더 (SPY30·TLT40·IEF15·GLD7.5·DBC7.5, 분기)", hold(C, {"SPY": .3, "TLT": .4, "IEF": .15, "GLD": .075, "DBC": .075}, "Q"), "고정·위험균형")
    run("영구 포트폴리오 (SPY·TLT·GLD·SHY 25%씩, 연 1회)", hold(C, {"SPY": .25, "TLT": .25, "GLD": .25, "SHY": .25}, "Y"), "고정·위험균형")
    run("위험 균형 (SPY·TLT·GLD·DBC 변동성 반비례)", inv_vol(C), "고정·위험균형")
    run("HFEA (UPRO 55·TMF 45, 분기)", hold(C, {"UPRO": .55, "TMF": .45}, "Q"), "고정·위험균형")
    run("QQQ·TLT·GLD 위험 균형", inv_vol(C, ("QQQ", "TLT", "GLD")), "고정·위험균형")
    # 계절성
    run("할로윈 (SPY 11~4월만)", halloween(C), "계절성")
    run("월말·월초 (SPY 마지막 1일+첫 3일만)", turn_of_month(C), "계절성")
    run("월말·월초 TQQQ (마지막 1일+첫 3일만)", turn_of_month(C, "TQQQ"), "계절성")
    # 변동성
    run("VIX 정상 곡선 + QQQ 200일선 → TQQQ", vix_regime(C), "변동성")
    run("VIX 정상 곡선 → SVXY (변동성 매도) 2012~", vix_regime(C, "SVXY", "SPY"), "변동성", pd.Timestamp("2012-01-03"))
    run("핵심 규칙 + VIX 곡선 역전이면 0", core_rule(C, vix="off"), "변동성")
    run("핵심 규칙 + VIX 곡선 역전이면 절반", core_rule(C, vix="half"), "변동성")
    # 단기 되돌림
    run("Connors RSI(2) SPY (200일선 위)", rsi2(C), "단기 되돌림")
    run("Connors RSI(2) QQQ (200일선 위)", rsi2(C, "QQQ"), "단기 되돌림")
    run("Connors RSI(2) 신호 QQQ → TQQQ 매수", rsi2(C, "TQQQ", "QQQ"), "단기 되돌림")
    run("IBS SPY (아래 20% 마감 → 매수)", ibs(C), "단기 되돌림")
    run("IBS QQQ (아래 20% 마감 → 매수)", ibs(C, "QQQ"), "단기 되돌림")
    # 팩터·기타
    run("저변동 SPLV 그냥 보유 2012~", hold(C, {"SPLV": 1}, "Y"), "팩터", pd.Timestamp("2012-01-03"))
    run("모멘텀 MTUM 그냥 보유 2014~", hold(C, {"MTUM": 1}, "Y"), "팩터", pd.Timestamp("2014-07-01"))
    run("반도체 SMH 그냥 보유", hold(C, {"SMH": 1}, "Y"), "팩터")
    run("골든크로스 50/200 QQQ", golden(C, "QQQ", "QQQ"), "추세·자산배분")
    run("골든크로스 50/200 QQQ → TQQQ", golden(C, "TQQQ", "QQQ"), "추세·자산배분")
    run("반반: 핵심 규칙 ½ + QQQ·TLT·GLD 위험균형 ½", blend((.5, core_rule(C)), (.5, inv_vol(C, ("QQQ", "TLT", "GLD")))), "고정·위험균형")
    # 다른 시장
    run("코스피200 레버리지 (122630) · 코스피 200일선 2011~", trend200(C, "122630.KS", "^KS11"), "다른 시장", pd.Timestamp("2011-03-02"))
    run("코스피200 (069500) 그냥 보유 2011~", hold(C, {"069500.KS": 1}, "Y"), "다른 시장", pd.Timestamp("2011-03-02"))
    run("[참고] 비트코인 200일선 2016~ (국내 증권사로 못 삼)", trend200(C, "BTC-USD"), "다른 시장", pd.Timestamp("2016-01-04"))
    run("[참고] 비트코인 그냥 보유 2016~", hold(C, {"BTC-USD": 1}, "Y"), "다른 시장", pd.Timestamp("2016-01-04"))

    # 밤사이만 (일별 수익을 직접 계산)
    rn = overnight(C, O, "QQQ")
    i0 = int(np.searchsorted(C.index, START))
    for cst, lab in ((0.0, "비용 0"), (0.001, "편도 0.1%")):
        eq = (1 + rn.iloc[i0:] - 2 * cst).cumprod()
        S[f"밤사이만 QQQ (종가 매수→시가 매도, {lab})"] = {"group": "계절성", "st": stats(eq), "a": stats(eq[eq.index < MID]),
                                                     "b": stats(eq[eq.index >= MID] / eq[eq.index < MID].iloc[-1]),
                                                     "late": float("nan"), "cost3": float("nan"), "turn": 504, "note": "", "eq": eq}
    report(S)
    return S, C, R, cash


def report(S):
    base = S["★ 지금 봇 핵심 규칙 (QQQ~TQQQ·200일선·변동성 35%)"]
    print(f"\n기간 2007-07 ~ 2026-12 (따로 적은 것 빼고) · 편도 비용 0.1% · 그날 종가 매매 · 레버리지 ETF 상장 전은 합성\n")
    print(f"{'전략':<52}{'연수익':>7}{'최대낙폭':>8}{'샤프':>6}{'최악해':>7} |{'07~16':>7}{'17~26':>7} |{'늦게':>7}{'비용↑':>7}{'회전':>6}")
    for g in ("기준", "추세·자산배분", "순환", "고정·위험균형", "계절성", "변동성", "단기 되돌림", "팩터", "다른 시장"):
        print(f"-- {g}")
        rows = sorted([(k, v) for k, v in S.items() if v["group"] == g], key=lambda kv: -kv[1]["st"]["cagr"])
        for k, v in rows:
            st, a, b = v["st"], v["a"], v["b"]
            f = lambda x: f"{x * 100:+6.1f}" if x is not None and not (isinstance(x, float) and math.isnan(x)) else "     -"
            print(f"{k:<52}{f(st['cagr'])}%{st['mdd'] * 100:7.0f}%{st['sharpe']:6.2f}{st['worst'] * 100:6.0f}% |"
                  f"{f(a['cagr'] if a else None)}{f(b['cagr'] if b else None)} |{f(v['late'])}{f(v['cost3'])}{v['turn']:6.1f}")
    beat = [k for k, v in S.items() if v["a"] and v["b"] and base["a"] and v["a"]["cagr"] > base["a"]["cagr"] and v["b"]["cagr"] > base["b"]["cagr"]
            and k != "★ 지금 봇 핵심 규칙 (QQQ~TQQQ·200일선·변동성 35%)"]
    print("\n두 기간 모두 핵심 규칙보다 연수익 높은 전략:", ", ".join(beat) or "없음")


if __name__ == "__main__":
    main(sys.argv[1])
