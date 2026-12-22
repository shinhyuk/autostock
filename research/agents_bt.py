"""GitHub 인기 AI 트레이딩 저장소들의 방법을 규칙 에이전트로 옮겨 같은 조건에서 비교 (12/22 사용자 요청).

에이전트 (출처 · 별 수는 2026-12-22 기준):
  AHF   virattt/ai-hedge-fund (★65k)  기술분석 에이전트: 추세(EMA 8/21/55 + ADX)·평균회귀(z·볼린저)·모멘텀(1/3/6개월 + 거래량)
                                       ·변동성 국면·통계(허스트·왜도) 5가지를 0.25/0.20/0.25/0.15/0.15 로 가중합 → 강세 상위 k 개,
                                       리스크 매니저가 변동성 높은 종목 비중 상한을 줄임. (LLM 투자자 페르소나는 과거 재현 불가 → 제외)
  QLIB  microsoft/qlib (★51k)          Alpha158 계열 가격·거래량 특징 + LightGBM 이 다음 주 수익 순위 예측 → TopkDropout(상위 k, 한 번에 n 개만 교체).
                                       해마다 그 전 해까지 자료로만 다시 학습 (미래 정보 없음).
  TURB  AI4Finance/FinRL (★17k)        난기류 지수(오늘 수익률이 지난 1년 공분산에서 얼마나 벗어났나, 마할라노비스 거리)가 과거 90% 분위를 넘으면 전부 현금.
  ENS   FinRL 앙상블                   여러 에이전트 중 최근 석 달 샤프가 가장 높은 것으로 분기마다 갈아탐.
  FT    freqtrade/freqtrade (★58k)     기본 예시 전략: RSI 30 상향 돌파 + TEMA 가 볼린저 중앙 아래서 상승 → 매수, RSI 70 돌파 → 매도, 손절 -10%, ROI 표.
  TA    TauricResearch/TradingAgents (★127k) 강세 연구원(추세·모멘텀 점수) vs 약세 연구원(위험 신호 개수) 토론 → 트레이더 선택 →
                                       리스크팀(공격·중립·보수 의견 평균)이 투자 비중 결정. LLM 대신 규칙으로 같은 구조를 흉내.
  MOM   stefan-jansen/machine-learning-for-trading (★23k) 등에서 기본 요인: 12-1 개월 모멘텀 상위 k, 월 1회.
  비교: SPY·QQQ 보유, 같은 종목 동일비중 보유, 지금 봇의 핵심 ETF 규칙(autostock/core.py).

공정성: 종목은 2010년 무렵 S&P 100 명단 중 지금도 거래되는 것 (나중에 부진한 INTC·GE·C·F·XRX 등 포함).
검증 기간 2011-01 ~ 2026-12, 수수료 편도 0.25% (한국투자증권 미국주식 온라인), 신호 낸 날 종가 체결 (하루 늦게 체결도 따로).
사용: python research/agents_bt.py <일봉 폴더>   (받기: python research/agents_fetch.py <일봉 폴더>)
"""
import json, os, sys, math, time, datetime as dt
import numpy as np
import pandas as pd

# 2010년 무렵 S&P 100 에 있던 종목 중 지금도 거래되는 것 (2010년에 알 수 있던 명단 → 미래 정보 줄임).
UNIV = ("AAPL ABT AEP ALL AMGN AMZN AXP BA BAC BK BMY BRK-B C CAT CL CMCSA COF COP COST CSCO CVS CVX DIS DVN "
        "EMR ETR EXC F FCX FDX GD GE GILD GOOGL GS HAL HD HON HPQ IBM INTC JNJ JPM KO LMT LOW MA MCD MDT MET MMM "
        "MO MRK MS MSFT NKE NSC ORCL OXY PEP PFE PG PM QCOM SLB SO T TGT TXN UNH UNP UPS USB VZ WFC WMB WMT XOM "
        "XRX WY AIG BIIB DHR EBAY LLY NEM NVDA SPG V ACN RTX").split()
ETFS = ["SPY", "QQQ", "SHY", "BIL", "TQQQ", "IEF", "GLD"]
COST = 0.0025
TEST0 = pd.Timestamp("2011-01-01")
PERIODS = [("2011-01-01", "2015-12-31"), ("2016-01-01", "2020-12-31"), ("2021-01-01", "2026-12-31")]


# ───────────────────────── 데이터 ─────────────────────────
def load(folder):
    cols = {}
    today = pd.Timestamp(dt.datetime.now(dt.timezone.utc).date())
    for s in UNIV + ETFS:
        p = f"{folder}/{s}.json"
        if not os.path.exists(p):
            continue
        r = json.load(open(p))["chart"]["result"][0]
        ts = r.get("timestamp") or []
        if len(ts) < 500:                                # 야후가 비워 준 종목(BK 등)은 빼기
            continue
        q = r["indicators"]["quote"][0]
        a = r["indicators"]["adjclose"][0]["adjclose"]
        idx = pd.to_datetime([dt.datetime.fromtimestamp(t, dt.timezone.utc).date() for t in ts])
        df = pd.DataFrame({"o": q["open"], "h": q["high"], "l": q["low"], "c": q["close"], "v": q["volume"], "a": a},
                          index=idx, dtype=float)
        df = df[~df.index.duplicated(keep="last")]
        df = df[df.index < today]                        # 오늘 장중 봉은 빼기
        k = df.a / df.c
        cols[s] = pd.DataFrame({"O": df.o * k, "H": df.h * k, "L": df.l * k, "C": df.a, "V": df.v})
    days = cols["SPY"].index
    return {f: pd.DataFrame({s: d[f].reindex(days) for s, d in cols.items()}) for f in "OHLCV"}


def cash_returns(P):
    """현금 = BIL(초단기 국채), 상장 전은 SHY."""
    rb, rs = P["C"]["BIL"].pct_change(), P["C"]["SHY"].pct_change()
    return rb.where(rb.notna(), rs).fillna(0.0)


# ───────────────────────── 시뮬레이터 ─────────────────────────
def simulate(R, rc, decide, mask, lag=0, cost=COST, start=TEST0):
    """R: 날짜×종목 일간 수익률, rc: 현금 수익률. mask[i] 인 날 종가에 decide(i, 지금 비중) → 목표 비중(합 ≤ 1, 나머지 현금).
    lag 일 뒤 종가에 체결, 바꾼 비중 × cost 를 비용으로. 반환: (자산 곡선, 연 회전율)."""
    r = np.nan_to_num(R.values)
    c_r = rc.values
    T, N = r.shape
    i0 = int(np.searchsorted(R.index.values, np.datetime64(start)))
    w, c = np.zeros(N), 1.0
    eq = np.ones(T)
    pending, turn = {}, 0.0
    for i in range(i0, T):
        if i > i0:
            g = 1 + w @ r[i] + c * c_r[i]
            w = w * (1 + r[i]) / g
            c = c * (1 + c_r[i]) / g
            eq[i] = eq[i - 1] * g
        if mask[i]:
            tgt = decide(i, w.copy())
            if tgt is not None:
                pending[i + lag] = tgt
        if i in pending:
            tgt = pending.pop(i)
            tw = float(np.abs(tgt - w).sum())
            eq[i] *= 1 - cost * tw
            turn += tw
            w, c = tgt.copy(), 1 - float(tgt.sum())
    yrs = (R.index[-1] - R.index[i0]).days / 365.25
    return pd.Series(eq[i0:], index=R.index[i0:]), turn / yrs


def week_end(idx):
    w = idx.isocalendar().week.values
    return np.r_[w[1:] != w[:-1], True]


def month_end(idx):
    m = idx.month.values
    return np.r_[m[1:] != m[:-1], True]


def stats(eq):
    out = {}
    e = eq / eq.iloc[0]
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    out["cagr"] = e.iloc[-1] ** (1 / yrs) - 1
    out["mdd"] = float((e / e.cummax() - 1).min())
    r = e.pct_change().dropna()
    out["vol"] = r.std() * math.sqrt(252)
    out["sharpe"] = r.mean() / r.std() * math.sqrt(252) if r.std() > 0 else 0
    ye = e.resample("YE").last()
    yr = ye.pct_change()
    yr.iloc[0] = ye.iloc[0] - 1
    out["years"] = {d.year: v for d, v in yr.items()}
    out["worst"] = float(yr.min())
    out["sub"] = []
    for a, b in PERIODS:
        s = e[(e.index >= a) & (e.index <= b)]
        y = (s.index[-1] - s.index[0]).days / 365.25
        out["sub"].append((s.iloc[-1] / s.iloc[0]) ** (1 / y) - 1)
    return out


# ───────────────────────── 지표 ─────────────────────────
def ema(x, n):
    return x.ewm(span=n, adjust=False).mean()


def tradable(C):
    return C.notna() & C.shift(252).notna()


def adx(H, L, C, n=14):
    up, dn = H.diff(), -L.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0)
    ndm = dn.where((dn > up) & (dn > 0), 0.0)
    tr = pd.DataFrame(np.fmax(np.fmax((H - L).values, (H - C.shift()).abs().values), (L - C.shift()).abs().values),
                      index=C.index, columns=C.columns)
    a = 1 / n
    atr = tr.ewm(alpha=a, adjust=False).mean()
    pdi = 100 * pdm.ewm(alpha=a, adjust=False).mean() / atr
    ndi = 100 * ndm.ewm(alpha=a, adjust=False).mean() / atr
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi)
    return dx.ewm(alpha=a, adjust=False).mean()


def rsi(C, n=14):
    d = C.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def hurst_ahf(C, win=252, max_lag=20):
    """ai-hedge-fund 의 calculate_hurst_exponent 를 그대로 (tau = sqrt(std(차분)), log-log 기울기)."""
    lags = np.arange(2, max_lag)
    lx = np.log(lags)
    ly = np.stack([np.log(np.maximum(1e-8, np.sqrt(C.diff(int(k)).rolling(win).std().values))) for k in lags])  # L×T×N
    xm = lx.mean()
    return pd.DataFrame(((lx - xm)[:, None, None] * (ly - ly.mean(0))).sum(0) / ((lx - xm) ** 2).sum(),
                        index=C.index, columns=C.columns)


def three(sig_bull, sig_bear, conf):
    """(+1/0/-1, 신뢰도) — 중립이면 신뢰도 0.5 (ai-hedge-fund 와 같게)."""
    s = np.where(sig_bull, 1.0, np.where(sig_bear, -1.0, 0.0))
    return s, np.where(s != 0, np.nan_to_num(conf), 0.5)


def ahf_score(P, U):
    C, H, L, V = (P[f][U] for f in "CHLV")
    ret = C.pct_change()
    # 1) 추세
    st, mt = ema(C, 8) > ema(C, 21), ema(C, 21) > ema(C, 55)
    s1, c1 = three(st & mt, ~st & ~mt, (adx(H, L, C) / 100).values)
    # 2) 평균회귀
    z = (C - C.rolling(50).mean()) / C.rolling(50).std()
    mid, sd = C.rolling(20).mean(), C.rolling(20).std()
    pb = (C - (mid - 2 * sd)) / (4 * sd)
    s2, c2 = three((z < -2) & (pb < 0.2), (z > 2) & (pb > 0.8), np.minimum(z.abs() / 4, 1).values)
    # 3) 모멘텀
    score = 0.4 * ret.rolling(21).sum() + 0.3 * ret.rolling(63).sum() + 0.3 * ret.rolling(126).sum()
    vc = V / V.rolling(21).mean() > 1.0
    s3, c3 = three((score > 0.05) & vc, (score < -0.05) & vc, np.minimum(score.abs() * 5, 1).values)
    # 4) 변동성 국면
    hv = ret.rolling(21).std() * math.sqrt(252)
    vm = hv.rolling(63).mean()
    vz = (hv - vm) / hv.rolling(63).std()
    reg = hv / vm
    s4, c4 = three((reg < 0.8) & (vz < -1), (reg > 1.2) & (vz > 1), np.minimum(vz.abs() / 3, 1).values)
    # 5) 통계 (허스트·왜도)
    hu = hurst_ahf(C)
    sk = ret.rolling(63).skew()
    s5, c5 = three((hu < 0.4) & (sk > 1), (hu < 0.4) & (sk < -1), ((0.5 - hu) * 2).values)
    ws = [0.25, 0.20, 0.25, 0.15, 0.15]
    num = sum(w * s * c for w, s, c in zip(ws, [s1, s2, s3, s4, s5], [c1, c2, c3, c4, c5]))
    den = sum(w * c for w, c in zip(ws, [c1, c2, c3, c4, c5]))
    out = pd.DataFrame(num / den, index=C.index, columns=U)
    return out.where(tradable(C) & C.rolling(126).count().ge(126))


def vol_limit(v):
    """ai-hedge-fund 리스크 매니저: 연 변동성으로 종목당 상한 (기본 20%)."""
    m = np.where(v < 0.15, 1.25, np.where(v < 0.30, 1.0 - (v - 0.15) * 0.5,
                                          np.where(v < 0.50, 0.75 - (v - 0.30) * 0.5, 0.5)))
    return 0.20 * m


# ───────────────────────── qlib: Alpha158 계열 + LightGBM ─────────────────────────
def alpha158(P, U):
    C, O, H, L, V = (P[f][U] for f in "COHLV")
    V = V.where(V > 0)
    F = {"KMID": (C - O) / O, "KLEN": (H - L) / O, "KUP": (H - np.fmax(O, C)) / O, "KLOW": (np.fmin(O, C) - L) / O,
         "KSFT": (2 * C - H - L) / O}
    lv = np.log(V)
    t = pd.DataFrame(np.repeat(np.arange(len(C), dtype=float)[:, None], len(U), 1), index=C.index, columns=U)
    ch = C.diff()
    for d in [5, 10, 20, 30, 60]:
        hm, lm = H.rolling(d).max(), L.rolling(d).min()
        F[f"ROC{d}"] = C.shift(d) / C
        F[f"MA{d}"] = C.rolling(d).mean() / C
        F[f"STD{d}"] = C.rolling(d).std() / C
        F[f"MAX{d}"] = hm / C
        F[f"MIN{d}"] = lm / C
        F[f"RSV{d}"] = (C - lm) / (hm - lm + 1e-12)
        F[f"CORR{d}"] = C.rolling(d).corr(lv)
        F[f"CORD{d}"] = (C / C.shift()).rolling(d).corr(np.log(V / V.shift()))
        F[f"SUMP{d}"] = ch.clip(lower=0).rolling(d).sum() / (ch.abs().rolling(d).sum() + 1e-12)
        F[f"VMA{d}"] = V.rolling(d).mean() / V
        F[f"VSTD{d}"] = V.rolling(d).std() / V
        F[f"BETA{d}"] = ((C * t).rolling(d).mean() - C.rolling(d).mean() * t.rolling(d).mean()) / t.rolling(d).var(ddof=0) / C
        a = (C / C.shift() - 1).abs() * V
        F[f"WVMA{d}"] = a.rolling(d).std() / (a.rolling(d).mean() + 1e-12)
    return F


def qlib_scores(P, U, h=5, train_years=8, seed=0):
    import lightgbm as lgb
    C = P["C"][U]
    ok = tradable(C)
    F = alpha158(P, U)
    names = sorted(F)
    X = np.stack([F[k].replace([np.inf, -np.inf], np.nan).where(ok).rank(axis=1, pct=True).values - 0.5
                  for k in names], -1).astype(np.float32)                        # T×N×K, 날마다 순위 정규화
    y = (C.shift(-h) / C - 1).where(ok).rank(axis=1, pct=True).values - 0.5        # 다음 h일 수익 순위
    days = C.index
    out = np.full(C.shape, np.nan)
    params = dict(objective="regression", learning_rate=0.05, num_leaves=64, max_depth=8, colsample_bytree=0.8879,
                  subsample=0.8789, subsample_freq=1, lambda_l1=205.7, lambda_l2=580.98, min_data_in_leaf=200,
                  verbose=-1, num_threads=4, seed=seed)
    imp = np.zeros(len(names))
    for Y in range(TEST0.year, days[-1].year + 1):
        t0 = int(np.searchsorted(days.values, np.datetime64(f"{Y}-01-01")))
        t1 = int(np.searchsorted(days.values, np.datetime64(f"{Y + 1}-01-01")))
        a = int(np.searchsorted(days.values, np.datetime64(f"{Y - train_years}-01-01")))
        v0 = int(np.searchsorted(days.values, np.datetime64(f"{Y - 1}-01-01")))
        tr_end = t0 - h - 1                                                     # 라벨이 시험 시작 전에 끝나는 날까지만
        def rows(i, j):
            xx, yy = X[i:j].reshape(-1, len(names)), y[i:j].reshape(-1)
            m = ~np.isnan(yy) & (np.isnan(xx).mean(1) < 0.3)
            return xx[m], yy[m]
        xtr, ytr = rows(a, v0 - h - 1)
        xva, yva = rows(v0, tr_end)
        dtr = lgb.Dataset(xtr, ytr)
        dva = lgb.Dataset(xva, yva, reference=dtr)
        m = lgb.train(params, dtr, 1000, valid_sets=[dva], callbacks=[lgb.early_stopping(50, verbose=False)])
        imp += m.feature_importance("gain")
        xt = X[t0:t1].reshape(-1, len(names))
        out[t0:t1] = m.predict(xt, num_iteration=m.best_iteration).reshape(t1 - t0, len(U))
        print(f"  qlib {Y}: 학습 {len(ytr):,}행, 나무 {m.best_iteration}", file=sys.stderr)
    top = [names[k] for k in np.argsort(-imp)[:8]]
    return pd.DataFrame(out, index=days, columns=U).where(ok), top


def ic(score, C, h=5):
    """날마다 점수와 다음 h일 수익의 순위 상관 → 평균 (정보 계수)."""
    fwd = C.shift(-h) / C - 1
    s, f = score.rank(axis=1), fwd.rank(axis=1)
    m = s.notna() & f.notna()
    s, f = s.where(m), f.where(m)
    c = ((s - s.mean(axis=1).values[:, None]) * (f - f.mean(axis=1).values[:, None])).sum(axis=1) / (
        s.std(axis=1, ddof=0) * f.std(axis=1, ddof=0) * m.sum(axis=1))
    c = c[score.index >= TEST0].dropna()
    return c.mean(), c.mean() / c.std() * math.sqrt(len(c) / h)


# ───────────────────────── FinRL 난기류 지수 ─────────────────────────
def turbulence(C, win=252):
    r = C.pct_change().values
    T = len(r)
    out = np.zeros(T)
    for i in range(win, T):
        h = r[i - win:i]
        cols = ~np.isnan(h).any(0) & ~np.isnan(r[i])
        if cols.sum() < 10:
            continue
        hh = h[:, cols]
        d = r[i, cols] - hh.mean(0)
        out[i] = float(d @ np.linalg.pinv(np.cov(hh, rowvar=False)) @ d)
    return pd.Series(out, index=C.index)


def turb_threshold(tb, q=0.90, min_n=500):
    """그날까지의 난기류 값만으로 구한 분위 (미래 정보 없음)."""
    v = tb.values
    thr = np.full(len(v), np.inf)
    nz, cur = [], None
    for i in range(len(v)):
        if v[i] > 0:
            nz.append(v[i])
        if len(nz) >= min_n and (i % 5 == 0 or cur is None):
            cur = np.quantile(nz, q)
        if cur is not None:
            thr[i] = cur
    return pd.Series(thr, index=tb.index)


# ───────────────────────── 포트폴리오 구성 ─────────────────────────
def topk_dropout(score_row, w, k, n_drop, ok_row):
    """qlib TopkDropoutStrategy: 보유 중 점수 하위 n_drop 개만 팔고 새 상위 종목으로 채움. 남은 종목 비중은 그대로."""
    s = np.where(ok_row & ~np.isnan(score_row), score_row, -np.inf)
    held = [j for j in np.flatnonzero(w > 1e-9)]
    forced = [j for j in held if not np.isfinite(s[j])]
    held = [j for j in held if np.isfinite(s[j])]
    held.sort(key=lambda j: -s[j])
    cand = [j for j in np.argsort(-s) if j not in held and np.isfinite(s[j])][: n_drop + k - len(held)]
    comb = sorted(held + cand, key=lambda j: -s[j])
    sell = [j for j in held if j in comb[-n_drop:]] if n_drop > 0 else []
    nb = len(sell) + k - len(held)
    buy = cand[:max(0, nb)]
    tgt = w.copy()
    for j in sell + forced:
        tgt[j] = 0.0
    free = 1.0 - tgt.sum()
    for j in buy:
        tgt[j] = free / len(buy)
    return tgt


def top_equal(score_row, k, ok_row, min_score=-np.inf, cap=None):
    s = np.where(ok_row & ~np.isnan(score_row) & (score_row > min_score), score_row, -np.inf)
    pick = [j for j in np.argsort(-s)[:k] if np.isfinite(s[j])]
    tgt = np.zeros(len(s))
    for j in pick:
        tgt[j] = 1.0 / k
    if cap is not None:
        tgt = np.minimum(tgt, cap)
    return tgt


# ───────────────────────── freqtrade 예시 전략 (슬롯 방식) ─────────────────────────
def freqtrade_sample(P, U, rc, slots=10, roi=True, stop=-0.10, cost=COST, lag=0, start=TEST0, log=None):
    C, O, H, L, V = (P[f][U] for f in "COHLV")
    r = rsi(C)
    tp = (H + L + C) / 3
    mid = tp.rolling(20).mean()
    e1 = ema(C, 9); e2 = ema(e1, 9); e3 = ema(e2, 9)
    tema = 3 * e1 - 3 * e2 + e3
    ent = ((r > 30) & (r.shift() <= 30) & (tema <= mid) & (tema > tema.shift()) & (V > 0) & tradable(C)).values
    ext = ((r > 70) & (r.shift() <= 70) & (tema > mid) & (tema < tema.shift())).values
    Cv, Ov, Hv, Lv, Rv = C.values, O.values, H.values, L.values, r.values
    days = C.index
    i0 = int(np.searchsorted(days.values, np.datetime64(start)))
    cash, pos = 1.0, {}                                  # pos[j] = [주식 수(금액 단위), 진입가, 진입일]
    eq = np.ones(len(days))
    pend_in, pend_out = [], set()
    roi_tab = [(60, 0.01), (30, 0.02), (0, 0.04)]          # 키를 '거래일'로 읽음
    ntr = 0
    for i in range(i0, len(days)):
        # 시가: 어제 신호 체결
        for j in list(pend_out):
            if j in pos:
                q, px0, d0 = pos.pop(j)
                cash += q * Ov[i, j] * (1 - cost)
                if log is not None:
                    log.append((days[d0].date(), days[i].date(), U[j], Ov[i, j] / px0 - 1, "신호"))
        pend_out = set()
        for j in pend_in:
            if j in pos or len(pos) >= slots or np.isnan(Ov[i, j]):
                continue
            val = sum(q * (Cv[i - 1, k] if not np.isnan(Cv[i - 1, k]) else p) for k, (q, p, d) in pos.items()) + cash
            stake = min(cash, val / slots)
            if stake <= 0:
                continue
            q = stake * (1 - cost) / Ov[i, j]
            cash -= stake
            pos[j] = [q, Ov[i, j], i]
            ntr += 1
        pend_in = []
        # 장중: 손절·ROI
        for j in list(pos):
            q, px0, d0 = pos[j]
            if np.isnan(Lv[i, j]):
                continue
            sp = px0 * (1 + stop)
            if Lv[i, j] <= sp:
                fill = min(sp, Ov[i, j])
                cash += q * fill * (1 - cost); pos.pop(j)
                if log is not None:
                    log.append((days[d0].date(), days[i].date(), U[j], fill / px0 - 1, "손절"))
                continue
            if roi:
                age = i - d0
                tgt = next(v for a, v in roi_tab if age >= a)
                tp_px = px0 * (1 + tgt)
                if Hv[i, j] >= tp_px:
                    fill = max(tp_px, Ov[i, j])
                    cash += q * fill * (1 - cost); pos.pop(j)
                    if log is not None:
                        log.append((days[d0].date(), days[i].date(), U[j], fill / px0 - 1, "ROI"))
                    continue
        val = cash + sum(q * (Cv[i, j] if not np.isnan(Cv[i, j]) else p) for j, (q, p, d) in pos.items())
        cash *= 1 + rc.values[i]
        eq[i] = val
        # 종가 신호 → 다음 날 시가
        for j in pos:
            if ext[i, j]:
                pend_out.add(j)
        cands = [j for j in np.flatnonzero(ent[i]) if j not in pos]
        cands.sort(key=lambda j: Rv[i, j])
        pend_in = cands
    if log is not None:
        for j, (q, px0, d0) in pos.items():
            log.append((days[d0].date(), None, U[j], Cv[-1, j] / px0 - 1, "보유 중"))
    yrs = (days[-1] - days[i0]).days / 365.25
    return pd.Series(eq[i0:], index=days[i0:]) / eq[i0], ntr / yrs


# ───────────────────────── 실행 ─────────────────────────
def main(folder):
    t_start = time.time()
    P = load(folder)
    U = [s for s in UNIV if s in P["C"]]
    C = P["C"]
    days = C.index
    rc = cash_returns(P)
    R = C[U].pct_change()
    ok = tradable(C[U]).values
    wk, mo = week_end(days), month_end(days)
    everyday = np.ones(len(days), bool)
    print(f"종목 {len(U)}개 · {days[0].date()} ~ {days[-1].date()}", file=sys.stderr)

    res = {}

    def run(name, decide, mask, R_=R, note="", extra=None):
        eq, to = simulate(R_, rc, decide, mask)
        eq1, _ = simulate(R_, rc, decide, mask, lag=1)
        eqc, _ = simulate(R_, rc, decide, mask, cost=0.001)
        st = stats(eq)
        st.update(name=name, turn=to, lag1=stats(eq1)["cagr"], cost1=stats(eqc)["cagr"], note=note, eq=eq)
        res[name] = st
        print(f"  {name}: {st['cagr'] * 100:+.1f}% / {st['mdd'] * 100:.0f}%  ({time.time() - t_start:.0f}s)", file=sys.stderr)
        return st

    # ── 비교 기준
    for s in ["SPY", "QQQ"]:
        Rs = C[[s]].pct_change()
        run(f"{s} 그냥 보유", lambda i, w: np.array([1.0]), np.r_[True, np.zeros(len(days) - 1, bool)] | (days == days[days >= TEST0][0]), Rs)
    run("같은 종목 동일비중 보유 (월 1회 맞춤)",
        lambda i, w: (ok[i] / ok[i].sum()).astype(float), mo)

    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    from autostock import core
    qc = C["QQQ"].values
    Rq = C[["QQQ", "TQQQ"]].pct_change()
    st_core = {"e": 0.0}

    def core_decide(i, w):
        sig = core.signal(list(qc[max(0, i - 260):i + 1]), st_core["e"])
        if abs(sig["e"] - st_core["e"]) < 1e-9 and w.sum() > 0 and i > 0:
            return None
        st_core["e"] = sig["e"]
        wt = core.weights(sig["e"])
        return np.array([wt.get("QQQ", 0.0), wt.get("TQQQ", 0.0)])
    run("지금 봇의 핵심 ETF 규칙 (QQQ~TQQQ·200일선)", core_decide, everyday, Rq)

    # ── MOM: 12-1 모멘텀
    mom = (C[U].shift(21) / C[U].shift(252) - 1).where(tradable(C[U]))
    momv = mom.values
    run("MOM 12-1개월 모멘텀 상위 10 (월 1회)", lambda i, w: top_equal(momv[i], 10, ok[i]), mo)

    # ── AHF
    t0 = time.time()
    ahf = ahf_score(P, U)
    av = ahf.values
    vol63 = (R.rolling(63).std() * math.sqrt(252)).values
    print(f"  AHF 점수 {time.time() - t0:.0f}s", file=sys.stderr)
    run("AHF ai-hedge-fund 기술분석 강세 상위 10 (주 1회)", lambda i, w: top_equal(av[i], 10, ok[i], 0.2), wk)
    run("AHF 상위 5 + 리스크 매니저 변동성 상한",
        lambda i, w: np.minimum(top_equal(av[i], 5, ok[i], 0.2), vol_limit(np.nan_to_num(vol63[i], nan=0.5))), wk)

    # ── QLIB
    t0 = time.time()
    q5, top5 = qlib_scores(P, U, h=5)
    qv = q5.values
    ic5 = ic(q5, C[U], 5)
    print(f"  qlib 학습 {time.time() - t0:.0f}s · IC {ic5[0]:.4f}", file=sys.stderr)
    run("QLIB LightGBM 다음 주 순위 → TopkDropout(10, 2) 주 1회",
        lambda i, w: topk_dropout(qv[i], w, 10, 2, ok[i]), wk, note=f"IC {ic5[0]:.3f} (t {ic5[1]:.1f}) · 중요 특징 {', '.join(top5[:5])}")
    q20, top20 = qlib_scores(P, U, h=20)
    q20v = q20.values
    ic20 = ic(q20, C[U], 20)
    run("QLIB LightGBM 다음 달 순위 → 상위 10 (월 1회)",
        lambda i, w: top_equal(q20v[i], 10, ok[i]), mo, note=f"IC {ic20[0]:.3f} (t {ic20[1]:.1f}) · 중요 특징 {', '.join(top20[:5])}")
    ic_ahf, ic_mom = ic(ahf, C[U], 5), ic(mom, C[U], 20)

    # ── FinRL 난기류
    t0 = time.time()
    tb = turbulence(C[U])
    thr = turb_threshold(tb, 0.90)
    hot = (tb > thr).values
    print(f"  난기류 {time.time() - t0:.0f}s · 경보 비율 {hot[days >= TEST0].mean() * 100:.1f}%", file=sys.stderr)

    def turb_wrap(base, base_mask):
        stt = {"last": None, "off": False}
        def f(i, w):
            if hot[i]:
                if w.sum() > 1e-9:
                    stt["off"] = True
                    return np.zeros(len(w))
                return None
            if base_mask[i] or stt["off"]:
                stt["off"] = False
                return base(i, w)
            return None
        return f
    run("TURB FinRL 난기류 필터 + 동일비중", turb_wrap(lambda i, w: (ok[i] / ok[i].sum()).astype(float), mo), everyday)
    run("TURB FinRL 난기류 필터 + QLIB TopkDropout", turb_wrap(lambda i, w: topk_dropout(qv[i], w, 10, 2, ok[i]), wk), everyday)
    run("TURB FinRL 난기류 필터 + MOM", turb_wrap(lambda i, w: top_equal(momv[i], 10, ok[i]), mo), everyday)

    # ── TradingAgents 구조
    spy = C["SPY"]
    spy_up = (spy > spy.rolling(200).mean()).values
    bull = (ahf.rank(axis=1, pct=True) + mom.rank(axis=1, pct=True)) / 2
    Cu = C[U]
    flags = ((Cu < Cu.rolling(200).mean()).astype(float) + (Cu / Cu.rolling(252).max() < 0.75).astype(float)
             + ((R.rolling(21).std() / R.rolling(63).std()) > 1.5).astype(float) + (Cu / Cu.shift(5) < 0.9).astype(float))
    debate = (bull - 0.5 * flags / 4).values

    def ta_decide(i, w):
        risk = (1.0 + (1.0 if spy_up[i] else 0.5) + (1.0 if spy_up[i] and not hot[i] else 0.0)) / 3
        return top_equal(debate[i], 10, ok[i], 0.5) * risk
    run("TA TradingAgents 구조 (강세 vs 약세 토론 + 리스크팀)", ta_decide, wk)

    # ── freqtrade
    for roi in (True, False):
        nm = "FT freqtrade 예시 (RSI·볼린저·TEMA, 손절 -10%" + (", ROI 4/2/1%)" if roi else ", ROI 없음)")
        lg = []
        eq, ntr = freqtrade_sample(P, U, rc, roi=roi, log=lg)
        eq1, _ = freqtrade_sample(P, U, rc, roi=roi, cost=0.001)
        st = stats(eq)
        big = sorted(lg, key=lambda x: -x[3])[:2]
        note = f"16년 {len(lg)}번 거래 · 이긴 거래 {np.mean([x[3] > 0 for x in lg]) * 100:.0f}%" + (" · 매도 조건이 거의 안 맞아 " + ", ".join(f"{x[0].year}년에 산 {x[2]} {x[3] * 100:+.0f}%" for x in big)
                                         + " 를 계속 들고 있어서 나온 숫자 (전략보다 운)" if not roi else "")
        st.update(name=nm, turn=ntr, lag1=float("nan"), cost1=stats(eq1)["cagr"], note=note, eq=eq, fluke=not roi)
        res[nm] = st
        print(f"  {nm}: {st['cagr'] * 100:+.1f}%", file=sys.stderr)

    # ── FinRL 앙상블: 분기마다 최근 63일 샤프 1위로 갈아탐
    pool = ["MOM 12-1개월 모멘텀 상위 10 (월 1회)", "AHF ai-hedge-fund 기술분석 강세 상위 10 (주 1회)",
            "QLIB LightGBM 다음 주 순위 → TopkDropout(10, 2) 주 1회", "같은 종목 동일비중 보유 (월 1회 맞춤)",
            "지금 봇의 핵심 ETF 규칙 (QQQ~TQQQ·200일선)"]
    rets = pd.DataFrame({k: res[k]["eq"].pct_change() for k in pool}).fillna(0.0)
    qe = rets.index.to_series().dt.quarter.values
    switch = np.r_[False, qe[1:] != qe[:-1]]
    cur, out, ch = pool[3], [], 0
    for n, d in enumerate(rets.index):
        if switch[n] and n >= 63:
            win = rets.iloc[n - 63:n]
            best = (win.mean() / win.std().replace(0, np.nan)).idxmax()
            if best != cur:
                cur, ch = best, ch + 1
                out.append(rets.iloc[n][cur] - 2 * COST)
                continue
        out.append(rets.iloc[n][cur])
    eq = (1 + pd.Series(out, index=rets.index)).cumprod()
    st = stats(eq)
    st.update(name="ENS FinRL 앙상블 (분기마다 최근 샤프 1위로)", turn=float("nan"), lag1=float("nan"), cost1=float("nan"),
              note=f"{ch}번 갈아탐", eq=eq)
    res[st["name"]] = st

    report(res, dict(ic_ahf=ic_ahf, ic_mom=ic_mom, ic5=ic5, ic20=ic20, hot=float(hot[days >= TEST0].mean()),
                     days=(days[days >= TEST0][0].date(), days[-1].date()), n=len(U)))
    return res


def report(res, info):
    a, b = info["days"]
    print(f"\n기간 {a} ~ {b} · 종목 {info['n']}개 (2010년 S&P 100 중 지금도 거래) · 편도 비용 0.25% · 신호 낸 날 종가 체결")
    print(f"점수의 예측력(IC, 날마다 순위 상관 평균): AHF {info['ic_ahf'][0]:+.3f}(t {info['ic_ahf'][1]:.1f}) · "
          f"MOM {info['ic_mom'][0]:+.3f}(t {info['ic_mom'][1]:.1f}) · QLIB 주 {info['ic5'][0]:+.3f}(t {info['ic5'][1]:.1f}) · "
          f"QLIB 월 {info['ic20'][0]:+.3f}(t {info['ic20'][1]:.1f}) · 난기류 경보 {info['hot'] * 100:.0f}% 날\n")
    hdr = f"{'전략':<52} {'연수익':>6} {'최대낙폭':>7} {'샤프':>5} {'최악해':>6} | {'11~15':>6} {'16~20':>6} {'21~26':>6} | {'늦게':>6} {'비용↓':>6} {'회전':>5}"
    print(hdr)
    for st in sorted(res.values(), key=lambda s: -s["cagr"]):
        sub = " ".join(f"{x * 100:+6.1f}" for x in st["sub"])
        l1 = f"{st['lag1'] * 100:+6.1f}" if st["lag1"] == st["lag1"] else "     -"
        c1 = f"{st['cost1'] * 100:+6.1f}" if st["cost1"] == st["cost1"] else "     -"
        to = f"{st['turn']:5.1f}" if st["turn"] == st["turn"] else "    -"
        print(f"{st['name']:<52} {st['cagr'] * 100:+6.1f} {st['mdd'] * 100:7.0f} {st['sharpe']:5.2f} {st['worst'] * 100:+6.0f} | {sub} | {l1} {c1} {to}"
              + (f"   {st['note']}" if st["note"] else ""))
    print("\n연도별:")
    keys = sorted(res, key=lambda k: -res[k]["cagr"])[:8]
    print("      " + "".join(f"{k[:11]:>13}" for k in keys))
    for y in sorted(res[keys[0]]["years"]):
        print(f"{y}  " + "".join(f"{res[k]['years'].get(y, float('nan')) * 100:+12.0f}%" for k in keys))


if __name__ == "__main__":
    out = main(sys.argv[1])
    if len(sys.argv) > 2:
        pd.DataFrame({k: v["eq"] for k, v in out.items()}).to_csv(sys.argv[2])
