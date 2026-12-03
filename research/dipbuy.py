"""정규장 '깊은 급락 기다렸다 사기' vs 지금 규칙(개장 10분 4% 되돌림): 2년 1분봉, 분기별.
규칙: 개장 후 W분 안에 SOXL 이 시가 대비 -X% 에 닿으면 그 가격에 지정가 매수(SOXL),
목표 = 매수가 +T% (또는 시가까지 거리의 R 만큼 되돌림), 손절 = 매수가 -S%, 장 마감 5분 전 정리. 하루 한 번. 비용 왕복 0.6%.
대칭: 시가 대비 +X% 급등이면 SOXS 를 같은 방식으로 (옵션).
사용: python dipbuy.py <1분봉 폴더>"""
import sys, collections, numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import openrev as R
COST = 0.6

def sim(D, X, T=None, Rr=None, S=4.0, W=120, both=False):
    out = []
    for d, (L, Sx) in D.items():
        o = L[0][1]; done = False
        for i, b in enumerate(L):
            if b[0] - 570 >= W or done: break
            for sd in ((1, -1) if both else (1,)):
                lvl = o * (1 - X / 100) if sd > 0 else o * (1 + X / 100)
                hit = b[3] <= lvl if sd > 0 else b[2] >= lvl
                if not hit: continue
                done = True
                if sd > 0:
                    ent = min(b[1], lvl)
                    tgt = ent * (1 + T / 100) if T else ent + (o - ent) * Rr
                    stp = ent * (1 - S / 100)
                    r = None
                    for x in L[i + 1:]:
                        if x[0] >= 955: r = x[4] / ent - 1; break
                        if x[3] <= stp: r = stp / ent - 1; break
                        if x[2] >= tgt: r = tgt / ent - 1; break
                    if r is None: r = L[-1][4] / ent - 1
                else:                                  # SOXS: SOXL 가격으로 판단, SOXS 수익은 -SOXL 변화로 근사
                    ent = max(b[1], lvl)
                    tgt = ent * (1 - T / 100) if T else ent - (ent - o) * Rr
                    stp = ent * (1 + S / 100)
                    r = None
                    for x in L[i + 1:]:
                        if x[0] >= 955: r = -(x[4] / ent - 1); break
                        if x[2] >= stp: r = -(stp / ent - 1); break
                        if x[3] <= tgt: r = -(tgt / ent - 1); break
                    if r is None: r = -(L[-1][4] / ent - 1)
                out.append((d, r * 100 - COST))
                break
    return out

def q(d): return f"{d.year}Q{(d.month - 1) // 3 + 1}"

def st(v):
    if not v: return "  0회"
    return f"{len(v):3d}회 승률 {np.mean([x > 0 for x in v]) * 100:3.0f}% 평균 {np.mean(v):+5.2f}% 누적 {(np.prod([1 + x / 100 for x in v]) - 1) * 100:+7.1f}%"

if __name__ == "__main__":
    D = R.days(sys.argv[1], "1m", 1)
    print(f"자료 {min(D)} ~ {max(D)} ({len(D)}일)")
    rows = []
    for X in (4, 6, 8, 10, 12):
        for T, Rr in ((3, None), (5, None), (8, None), (None, 0.5)):
            for S in (3, 5, 8):
                for both in (False, True):
                    r = sim(D, X, T, Rr, S, both=both)
                    v = [x for _, x in r]
                    if len(v) < 8: continue
                    qs = collections.defaultdict(list)
                    for d, x in r: qs[q(d)].append(x)
                    pos_q = sum(np.prod([1 + x / 100 for x in g]) > 1 for g in qs.values())
                    eq = np.prod([1 + x / 100 for x in v]) - 1
                    rows.append((eq, X, T, Rr, S, both, st(v), f"{pos_q}/{len(qs)}"))
    rows.sort(key=lambda r: -r[0])
    print("\n상위 12 (X=시가 대비 급락%, 목표, 손절, SOXS 대칭 여부) — 누적·이익 분기 수")
    for r in rows[:12]:
        print(f"  -{r[1]}% 목표 {'+%d%%' % r[2] if r[2] else '절반 복귀'} 손절 -{r[4]}% {'+SOXS' if r[5] else 'SOXL만'}: {r[6]} | 이익 분기 {r[7]}")
    print("\n하위 5"); [print(f"  -{r[1]}% 목표 {'+%d%%' % r[2] if r[2] else '절반'} 손절 -{r[4]}% {'+SOXS' if r[5] else 'SOXL'}: {r[6]}") for r in rows[-5:]]
    best = rows[0]
    r = sim(D, best[1], best[2], best[3], best[4], both=best[5])
    qs = collections.defaultdict(list)
    for d, x in r: qs[q(d)].append(x)
    print("\n1위 분기별:"); [print(f"  {k}: {st(qs[k])}") for k in sorted(qs)]
    print("\n비교: 지금 규칙(개장 10분 4% 되돌림):", st([x for _, x in R.trade(D, R.r_fade, T=10, th=4, tgt=0.5, stop=2) if x is not None]))
