"""지금 실계좌 규칙 세 가지를 긴 자료에서 분기별로 다시 검증한다 (규칙은 2026년 9~11월 자료로 만들었으므로 그 전은 처음 보는 자료).
1) 개장 되돌림 (10분 4% → 반대, 목표 절반 복귀, 손절 극단+2%, 최대 120분)
2) 돌파 주도주 필터 (NVDA·AVGO·AMD 시가 대비 평균 1%↑): 남긴 돌파 vs 빠진 돌파
3) 전체 규칙(되돌림+돌파(필터)+박스권) 올인 vs 최근 10회 승률 금액 조절
사용: python longcheck.py <1분봉 폴더>"""
import sys, collections, numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import openrev as R, probsize as P, constit as K, constfilter as F

def q(d): return f"{d.year}Q{(d.month - 1) // 3 + 1}"

def stat(v):
    v = [x for x in v if x is not None]
    if not v: return "   0회"
    eq = np.prod([1 + x / 100 for x in v]) - 1
    return f"{len(v):3d}회 승률 {np.mean([x > 0 for x in v]) * 100:3.0f}% 평균 {np.mean(v):+5.2f}% 누적 {eq * 100:+7.1f}%"

if __name__ == "__main__":
    folder = sys.argv[1]
    D = R.days(folder, "1m", 1)
    print(f"자료 {min(D)} ~ {max(D)} ({len(D)}일)")
    print("\n[1] 개장 되돌림 (분기별)")
    fade = R.trade(D, R.r_fade, T=10, th=4, tgt=0.5, stop=2)
    by = collections.defaultdict(list)
    for d, r in fade: by[q(d)].append(r)
    for k in sorted(by): print(f"  {k}: {stat(by[k])}")
    print(f"  전체: {stat([r for _, r in fade])}")

    days = P.build(folder, "1m", 1)
    tr = P.signals(days, 1)
    F.tag(tr, K.build(folder, "1m", 1), 1)
    print("\n[2] 돌파: 주도주 1%↑ 남김 vs 빠짐 (분기별)")
    o = [t for t in tr if t["kind"] == "orb" and t["lead"] is not None]
    for k in sorted({q(t["date"]) for t in o}):
        g = [t for t in o if q(t["date"]) == k]
        print(f"  {k}: 남김 {stat([t['base'] for t in g if t['lead'] >= 1])} | 빠짐 {stat([t['base'] for t in g if t['lead'] < 1])}")
    print(f"  전체: 남김 {stat([t['base'] for t in o if t['lead'] >= 1])} | 빠짐 {stat([t['base'] for t in o if t['lead'] < 1])}")

    print("\n[3] 전체 규칙: 올인 vs 최근 10회 승률 금액 조절 (분기별 누적, 최대 낙폭)")
    live = [t for t in tr if t["kind"] != "orb" or (t["lead"] is not None and t["lead"] >= 1)]
    P.rolling(live)
    def run(ts, fz):
        eq, peak, mdd = 1.0, 1.0, 0.0
        for t in ts:
            f = fz(t)
            r, _ = P.execute(t, f, {})
            eq *= 1 + r / 100; peak = max(peak, eq); mdd = min(mdd, eq / peak - 1)
        return eq - 1, mdd
    sz = lambda t: .25 if t["r"] < .4 else .5 if t["r"] < .55 else 1.0
    for k in sorted({q(t["date"]) for t in live}):
        g = [t for t in live if q(t["date"]) == k]
        a, am = run(g, lambda t: 1.0); b, bm = run(g, sz)
        print(f"  {k}: {len(g):3d}회 승률 {np.mean([t['win'] for t in g]) * 100:3.0f}% | 올인 {a * 100:+7.1f}% (낙폭 {am * 100:5.1f}%) | 승률 조절 {b * 100:+7.1f}% (낙폭 {bm * 100:5.1f}%)")
    a, am = run(live, lambda t: 1.0); b, bm = run(live, sz)
    print(f"  전체: 올인 {a * 100:+.1f}% (낙폭 {am * 100:.1f}%) | 승률 조절 {b * 100:+.1f}% (낙폭 {bm * 100:.1f}%)")
