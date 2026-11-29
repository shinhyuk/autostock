"""엄격한 검증: 부품 조합 × 워크포워드 (그 해 이전 자료로만 고르고 다음 해에 적용).
자료: SOXX 일봉 2001~ (신호), SOXL 실제 2010-03~, 그 전은 가상 SOXL(SOXX 하루 수익 ×3 − 연 비용)로 이어 붙여 2008 금융위기까지 포함.
체결: 그날 종가로 신호 → 다음 날 시가에 비중 변경. 비용: 바꾼 비중 × 편도 0.3%. 현금 이자 0.
부품: 추세(없음/50·100·150·200일선/3개월 수익) × 변동성 상한(없음/30/35/45%) × 금액(33/50/75/100% 또는 변동성 맞춤 40/60%)
      × 급락 추가(추세 안에서 RSI2<10 이면 5일 동안 100%).
사용: python wf.py <daily 폴더>"""
import json, sys, math, itertools, datetime
import numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
from robust import load, rsi, ma
COST, DRAG = 0.003, 0.03          # 가상 SOXL 연 비용(운용보수+차입) 약 3%

def series(folder):
    X, L = load(folder, "SOXX"), load(folder, "SOXL")
    xd = sorted(X)
    xo = np.array([X[d][0] for d in xd]); xc = np.array([X[d][1] for d in xd])
    lo, lc = np.zeros(len(xd)), np.zeros(len(xd)); real = np.zeros(len(xd), bool)
    lc[0] = lo[0] = 1.0
    for i in range(1, len(xd)):
        d = xd[i]
        if d in L and xd[i - 1] in L:
            k = lc[i - 1] / L[xd[i - 1]][1]                   # 실제 SOXL 을 앞 가상 값에 맞춰 이어 붙임
            lo[i], lc[i] = L[d][0] * k, L[d][1] * k; real[i] = True
        else:
            lo[i] = lc[i - 1] * (1 + 3 * (xo[i] / xc[i - 1] - 1))
            lc[i] = lc[i - 1] * (1 + 3 * (xc[i] / xc[i - 1] - 1) - DRAG / 252)
    return xd, xo, xc, lo, lc, real

def check_synth(folder):
    """2010 이후 같은 기간에 가상 SOXL 과 실제 SOXL 비교."""
    X, L = load(folder, "SOXX"), load(folder, "SOXL")
    ds = sorted(d for d in L if d in X)
    rx = np.array([X[b][1] / X[a][1] - 1 for a, b in zip(ds, ds[1:])]); rl = np.array([L[b][1] / L[a][1] - 1 for a, b in zip(ds, ds[1:])])
    syn = np.prod(1 + 3 * rx - DRAG / 252); act = np.prod(1 + rl); ny = (ds[-1] - ds[0]).days / 365.25
    print(f"가상 SOXL 검증 ({ds[0]}~{ds[-1]}): 하루 수익 상관 {np.corrcoef(3 * rx, rl)[0, 1]:.3f} · 연 수익 가상 {(syn ** (1 / ny) - 1) * 100:+.1f}% / 실제 {(act ** (1 / ny) - 1) * 100:+.1f}%")

def build_feats(xc):
    lr = np.diff(np.log(xc), prepend=np.log(xc[0]))
    vol = np.full(len(xc), np.nan)
    for i in range(21, len(xc)): vol[i] = lr[i - 19:i + 1].std() * math.sqrt(252)
    F = {"vol": vol, "rsi2": rsi(xc, 2), "r63": np.r_[np.full(63, np.nan), xc[63:] / xc[:-63] - 1]}
    for n in (50, 100, 150, 200): F[f"ma{n}"] = ma(xc, n)
    return F

TRENDS = ["없음", "50일선", "100일선", "150일선", "200일선", "3개월수익"]
VOLS = [None, 0.30, 0.35, 0.45]
SIZES = [("33%", 0.33), ("50%", 0.5), ("75%", 0.75), ("100%", 1.0), ("변동맞춤40", "vt40"), ("변동맞춤60", "vt60")]
DIPS = [False, True]

def exposure(F, xc, trend, vmax, size, dip):
    n = len(xc)
    on = np.ones(n, bool)
    if trend != "없음":
        if trend == "3개월수익": on = F["r63"] > 0
        else: on = xc > F[f"ma{trend[:-2]}"]
    on &= np.isfinite(F["vol"])
    if vmax: on &= F["vol"] < vmax
    if isinstance(size, str):
        tgt = 0.40 if size == "vt40" else 0.60
        f = np.clip(tgt / (3 * np.nan_to_num(F["vol"], nan=1.0) + 1e-9), 0, 1)
    else:
        f = np.full(n, size)
    e = np.where(on, f, 0.0)
    if dip:
        trend_ok = np.ones(n, bool) if trend == "없음" else (F["r63"] > 0 if trend == "3개월수익" else xc > F[f"ma{trend[:-2]}"])
        left = 0
        for i in range(n):
            if left: e[i] = 1.0; left -= 1
            elif trend_ok[i] and F["rsi2"][i] < 10: e[i] = 1.0; left = 4
    return np.nan_to_num(e)

def daily_returns(e, lo, lc):
    """e[i] = i 날 종가 기준 비중 → i+1 날 시가부터. 돌려줌: 각 날 i(1..) 수익."""
    gap = lo[1:] / lc[:-1] - 1; intra = lc[1:] / lo[1:] - 1
    prev = np.r_[0.0, e[:-2]]; new = e[:-1]
    r = prev * gap + new * intra
    # 하루 움직임으로 비중이 흐트러진 것을 다음 날 다시 맞추는 매매 비용도 넣음 (비중이 고정이어도 매일 조금씩 사고팜)
    day = (1 + gap) * (1 + intra) - 1
    drift = new * (1 + day) / (1 + new * day) - new
    cost = COST * np.abs(new - prev) + COST * np.abs(np.r_[0.0, drift[:-1]])
    return np.r_[0.0, r - cost]

def stats(r, dates, a=None, b=None):
    m = np.ones(len(r), bool)
    if a: m &= np.array([d >= a for d in dates])
    if b: m &= np.array([d < b for d in dates])
    rr = r[m]; ds = [d for d, k in zip(dates, m) if k]
    if len(rr) < 50: return None
    eq = np.cumprod(1 + rr); ny = (ds[-1] - ds[0]).days / 365.25
    cagr = eq[-1] ** (1 / ny) - 1; mdd = (eq / np.maximum.accumulate(eq) - 1).min()
    return cagr, mdd

def yearly(r, dates):
    out = {}
    for y in sorted({d.year for d in dates}):
        m = np.array([d.year == y for d in dates]); out[y] = np.prod(1 + r[m]) - 1
    return out

if __name__ == "__main__":
    f = sys.argv[1]
    check_synth(f)
    xd, xo, xc, lo, lc, real = series(f)
    F = build_feats(xc)
    start = datetime.date(2002, 1, 1); s0 = next(i for i, d in enumerate(xd) if d >= start)
    dates = xd[s0:]
    combos = list(itertools.product(TRENDS, VOLS, SIZES, DIPS))
    R = {}
    for c in combos:
        e = exposure(F, xc, c[0], c[1], c[2][1], c[3])
        R[c] = daily_returns(e, lo, lc)[s0:]
    name = lambda c: f"{c[0]} · 변동<{int(c[1] * 100)}%" if c[1] else f"{c[0]} · 변동 무관"
    full = lambda c: f"{name(c)} · {c[2][0]}" + (" · 급락추가" if c[3] else "")
    print(f"\n자료 {dates[0]} ~ {dates[-1]} ({len(dates)}일, 2010-03 이전은 가상 SOXL), 조합 {len(combos)}개")

    # 1) 부품별 효과: 그 부품 값을 가진 조합들의 중앙값 (전체 기간)
    S = {c: stats(R[c], dates) for c in combos}
    calmar = lambda s: s[0] / abs(s[1]) if s and s[1] < 0 else 0
    print("\n[1] 부품별 효과 (그 선택을 포함한 조합들의 중앙값: 연 수익 / 최대 낙폭)")
    for lab, idx, vals in (("추세", 0, TRENDS), ("변동성 상한", 1, VOLS), ("금액", 2, SIZES), ("급락 추가", 3, DIPS)):
        line = f"  {lab:<7}"
        for v in vals:
            g = [S[c] for c in combos if c[idx] == v]
            vn = v[0] if isinstance(v, tuple) else ("무관" if v is None else f"<{int(v * 100)}%" if isinstance(v, float) else ("켬" if v is True else "끔" if v is False else v))
            line += f" | {vn} {np.median([x[0] for x in g]) * 100:+5.1f}/{np.median([x[1] for x in g]) * 100:4.0f}"
        print(line)

    # 2) 전체 기간 상위 (답을 보고 고른 것 — 참고용)
    print("\n[2] 전체 기간 상위 조합 (답을 보고 고른 것, 참고용) — 연 수익/낙폭, 4구간(02-06·06-11·11-17·17-26) 연 수익")
    cuts = [datetime.date(2002, 1, 1), datetime.date(2006, 6, 1), datetime.date(2011, 1, 1), datetime.date(2017, 1, 1), datetime.date(2027, 1, 1)]
    top = sorted(combos, key=lambda c: -calmar(S[c]))[:8]
    for c in top:
        segs = [stats(R[c], dates, a, b) for a, b in zip(cuts, cuts[1:])]
        print(f"  {full(c):<40} {S[c][0] * 100:+5.1f}% / {S[c][1] * 100:4.0f}% | " + " ".join(f"{s[0] * 100:+5.0f}" for s in segs))

    # 3) 워크포워드: 매년 1월, 그 전 모든 해로 '연 수익 ÷ 최대 낙폭'이 가장 큰 조합을 골라 그 해에 씀
    print("\n[3] 워크포워드: 매년 그 전 자료로만 고른 조합을 그 해에 적용 (기준: 연 수익 ÷ |최대 낙폭|, 학습 최소 4년)")
    years = list(range(2006, dates[-1].year + 1))
    wf_r = np.zeros(len(dates)); picks = []
    for y in years:
        tr = [c for c in combos]
        best = max(tr, key=lambda c: calmar(stats(R[c], dates, None, datetime.date(y, 1, 1))))
        m = np.array([d.year == y for d in dates]); wf_r[m] = R[best][m]; picks.append((y, best))
    # 같은 방식, 기준 = 연 수익 최대 (욕심낸 선택)
    wf2 = np.zeros(len(dates))
    for y in years:
        best = max(combos, key=lambda c: stats(R[c], dates, None, datetime.date(y, 1, 1))[0])
        m = np.array([d.year == y for d in dates]); wf2[m] = R[best][m]
    a0 = datetime.date(2006, 1, 1)
    base = {"SOXL 계속 보유": R[("없음", None, ("100%", 1.0), False)], "SOXL 50% (매일 맞춤)": R[("없음", None, ("50%", 0.5), False)],
            "SOXL 33% (매일 맞춤)": R[("없음", None, ("33%", 0.33), False)]}
    rows = [("워크포워드 (수익÷낙폭 기준)", wf_r), ("워크포워드 (수익만 기준, 욕심)", wf2)] + list(base.items()) + \
           [("전체 1위 고정 (답 보고 고름)", R[top[0]])]
    YS = yearly(wf_r, dates)
    print(f"  {'방식':<30} {'연 수익':>7} {'최대낙폭':>7} {'이익 해':>7} {'최악 해':>7}   (2006~)")
    for lab, r in rows:
        s = stats(r, dates, a0); yr = {k: v for k, v in yearly(r, dates).items() if k >= 2006}
        print(f"  {lab:<30} {s[0] * 100:+6.1f}% {s[1] * 100:6.0f}% {sum(v > 0 for v in yr.values()):3d}/{len(yr)} {min(yr.values()) * 100:+6.0f}%")
    print("\n  해마다 고른 조합과 그 해 결과 (워크포워드 수익÷낙폭):")
    bh = yearly(base["SOXL 계속 보유"], dates); b50 = yearly(base["SOXL 50% (매일 맞춤)"], dates)
    for y, c in picks:
        print(f"   {y}: {full(c):<40} {YS[y] * 100:+6.0f}%   (그냥 보유 {bh[y] * 100:+5.0f}%, 50% {b50[y] * 100:+5.0f}%)")
