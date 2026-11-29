"""알고리즘별 1천만원 성과표: 기간별 최종 금액, 연 수익, 최대 낙폭, 이익 난 해, 매매 횟수·승률.
+ 일봉 규칙의 분할매수/분할매도 변형. 사용: python summary.py <daily 폴더>"""
import sys, datetime, numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import wf as W
KRW = 10_000_000

def trades_of(e, r_strat, dates):
    """비중이 0 → 양수로 바뀐 날부터 다시 0 이 될 때까지를 한 번의 매매로 보고 그 구간 수익."""
    out, cur, acc = [], False, 1.0
    for i in range(len(dates)):
        if e[i] > 0 and not cur: cur, acc = True, 1.0
        if cur: acc *= 1 + r_strat[i]
        if e[i] == 0 and cur: out.append(acc - 1); cur = False
    return out

if __name__ == "__main__":
    xd, xo, xc, lo, lc, real = W.series(sys.argv[1]); F = W.build_feats(xc)
    s0 = next(i for i, d in enumerate(xd) if d >= datetime.date(2006, 1, 1)); dates = xd[s0:]
    end = dates[-1]
    def mk(trend, vmax, size, dip=False):
        e = W.exposure(F, xc, trend, vmax, size, dip); return e, W.daily_returns(e, lo, lc)
    algos = {}
    e1, r1 = mk("없음", None, 1.0); algos["① SOXL 계속 보유"] = (e1, r1)
    ex = np.ones(len(xc)); rx = np.r_[0.0, xc[1:] / xc[:-1] - 1]; algos["② SOXX(1배) 계속 보유"] = (ex, rx)
    algos["③ SOXL 50% + 현금"] = mk("없음", None, 0.5)
    algos["④ SOXL 33% + 현금"] = mk("없음", None, 0.33)
    algos["⑤ 변동<40% 일 때 SOXL 33% (추천)"] = mk("없음", 0.40, 0.33)
    algos["⑥ 150일선 & 변동<35% 일 때 SOXL 50%"] = mk("150일선", 0.35, 0.5)
    # 분할 변형 (⑤ 기준): 켜질 때 절반 → 5일 뒤에도 켜져 있으면 나머지 / 꺼질 때 절반 → 5일 뒤 나머지
    e5 = W.exposure(F, xc, "없음", 0.40, 0.33, False)
    es = e5.copy(); on_since = None
    for i in range(len(es)):
        if e5[i] > 0:
            on_since = i if (i == 0 or e5[i - 1] == 0) else on_since
            if i - on_since < 5: es[i] = 0.165
    algos["⑦ ⑤를 분할매수 (절반 → 5일 뒤 나머지)"] = (es, W.daily_returns(es, lo, lc))
    eo = e5.copy(); off_since = None
    for i in range(len(eo)):
        if e5[i] == 0 and i > 0 and (e5[i - 1] > 0 or (off_since is not None and i - off_since < 5)):
            off_since = i if e5[i - 1] > 0 else off_since
            if i - off_since < 5: eo[i] = 0.165
    algos["⑧ ⑤를 분할매도 (절반 → 5일 뒤 나머지)"] = (eo, W.daily_returns(eo, lo, lc))

    periods = [("최근 1년", end - datetime.timedelta(days=365)), ("최근 3년", end - datetime.timedelta(days=3 * 365)),
               ("최근 5년", end - datetime.timedelta(days=5 * 365)), ("최근 10년", end - datetime.timedelta(days=10 * 365)),
               ("2006~지금(20년)", datetime.date(2006, 1, 1))]
    print(f"1천만원으로 시작했다면 (기간 끝 {end}) — 만원 단위")
    print(f"  {'알고리즘':<36}" + "".join(f"{p:>14}" for p, _ in periods))
    for name, (e, r) in algos.items():
        r = r[s0:]
        line = f"  {name:<36}"
        for _, a in periods:
            m = np.array([d >= a for d in dates]); v = KRW * np.prod(1 + r[m])
            line += f"{v / 1e4:>12,.0f}만"
        print(line)
    print(f"\n  {'알고리즘':<36} {'연 수익':>7} {'최대 낙폭':>8} {'이익 난 해':>9} {'2008년':>7} {'2022년':>7} {'매매/년':>7} {'매매 승률':>8}")
    for name, (e, r) in algos.items():
        rr = r[s0:]; c, mdd = W.stats(rr, dates); yr = W.yearly(rr, dates)
        ee = e[s0:]; tr = trades_of(ee, rr, dates) if ee.min() == 0 else []
        ny = (dates[-1] - dates[0]).days / 365.25
        tw = f"{np.mean([t > 0 for t in tr]) * 100:5.0f}% ({len(tr)}번)" if tr else "    -"
        print(f"  {name:<36} {c * 100:+6.1f}% {mdd * 100:7.0f}% {sum(v > 0 for v in yr.values()):5d}/{len(yr):<3} {yr[2008] * 100:+6.0f}% {yr[2022] * 100:+6.0f}% {len(tr) / ny:6.1f} {tw}")
    print("\n  연도별 수익 (%):")
    ys = sorted(W.yearly(algos['① SOXL 계속 보유'][1][s0:], dates))
    print("  " + " " * 36 + "".join(f"{str(y)[2:]:>5}" for y in ys))
    for name, (e, r) in algos.items():
        yr = W.yearly(r[s0:], dates); print(f"  {name:<36}" + "".join(f"{yr[y] * 100:5.0f}" for y in ys))
