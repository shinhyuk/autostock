"""NVDA 모델 1,000개: 11월을 가장 잘 맞힌 모델이 12월에도 맞히는가 (12/13 사용자 요청).

4가지 방법(다항식·푸리에·AR·패턴매칭) × 무작위 설정 250개씩 = 1,000개.
1) 2026-10-30 까지 학습 → 11월(20거래일) 예측, 평균 오차로 순위
2) 같은 설정으로 2026-11-30 까지 다시 학습 → 12/1~12/11(9거래일) 예측
3) 11월 순위와 12월 순위가 관련 있는지 (순위 상관)
실행: python research/nvda_1000.py <nvda.json> <out.json>
"""
from __future__ import annotations

import json
import sys

import numpy as np
from numpy.polynomial import chebyshev as C


def poly(lp, h, n, deg):
    x = np.linspace(-1, 1, n)
    c = C.chebfit(x, lp[-n:], deg)
    return C.chebval(1 + (x[1] - x[0]) * np.arange(1, h + 1), c)


def fourier(lp, h, n, k):
    t = np.arange(n + h)
    cols = [np.ones(n + h), t / n]
    for j in range(1, k + 1):
        w = 2 * np.pi * j * t / n
        cols += [np.sin(w), np.cos(w)]
    X = np.column_stack(cols)
    b, *_ = np.linalg.lstsq(X[:n], lp[-n:], rcond=None)
    return X[n:] @ b


def ar(lp, h, n, p):
    r = np.diff(lp[-(n + p + 1):])
    X = np.lib.stride_tricks.sliding_window_view(r[:-1], p)[:, ::-1]
    y = r[p:]
    X1 = np.column_stack([np.ones(len(X)), X])
    b, *_ = np.linalg.lstsq(X1, y, rcond=None)
    rr, out = list(r), [lp[-1]]
    for _ in range(h):
        d = b[0] + float(np.dot(b[1:], np.array(rr[-p:][::-1])))
        rr.append(d)
        out.append(out[-1] + d)
    return np.array(out[1:])


def analog(lp, h, w, k):
    r = np.diff(lp)
    win = np.lib.stride_tricks.sliding_window_view(r, w)          # win[j] = r[j:j+w]
    z = (win - win.mean(1, keepdims=True)) / (win.std(1, keepdims=True) + 1e-12)
    q = z[-1]
    m = len(r) - h - w                                             # 뒤따르는 h일이 학습 구간 안에 있는 창만
    d = ((z[:m] - q) ** 2).sum(1)
    idx = np.argsort(d)[:k]
    paths = np.array([np.cumsum(r[j + w:j + w + h]) for j in idx])
    return lp[-1] + paths.mean(0)


FAM = {"다항식": poly, "푸리에": fourier, "AR": ar, "패턴매칭": analog}


def configs(seed=7):
    g = np.random.default_rng(seed)
    out = []
    for _ in range(250):
        out.append(("다항식", int(g.integers(60, 1500)), int(g.integers(3, 40))))
        out.append(("푸리에", int(g.integers(120, 1500)), int(g.integers(2, 200))))
        out.append(("AR", int(g.integers(300, 4000)), int(g.integers(1, 200))))
        out.append(("패턴매칭", int(g.integers(5, 60)), int(g.integers(1, 30))))
    return out


def fc(cfg, lp, h):
    fam, a, b = cfg
    if fam == "푸리에":
        b = min(b, a // 2 - 2)
    with np.errstate(all="ignore"):
        f = FAM[fam](lp, h, a, b)
    return np.exp(np.clip(f, -20, 20))


def mape(f, a):
    return float(np.mean(np.abs(f / a - 1)) * 100)


def rank(x):
    o = np.argsort(x)
    r = np.empty(len(x))
    r[o] = np.arange(len(x))
    return r


if __name__ == "__main__":
    rows = json.load(open(sys.argv[1]))
    days = [d for d, _ in rows]
    px = np.array([x for _, x in rows])
    lp = np.log(px)
    c1 = max(i for i, d in enumerate(days) if d <= "2026-10-31")
    c2 = max(i for i, d in enumerate(days) if d <= "2026-11-30")
    nov, dec = px[c1 + 1:c2 + 1], px[c2 + 1:]
    cf = configs()
    res = []
    for i, cfg in enumerate(cf):
        f1 = fc(cfg, lp[:c1 + 1], len(nov))
        f2 = fc(cfg, lp[:c2 + 1], len(dec))
        res.append({"cfg": cfg, "nov": mape(f1, nov), "dec": mape(f2, dec), "f1": f1.tolist(), "f2": f2.tolist()})
    flat_n, flat_d = mape(np.full(len(nov), px[c1]), nov), mape(np.full(len(dec), px[c2]), dec)
    nv, dv = np.array([r["nov"] for r in res]), np.array([r["dec"] for r in res])
    rho = float(np.corrcoef(rank(nv), rank(dv))[0, 1])
    order = np.argsort(nv)
    top = [res[i] for i in order[:10]]
    for t in top:
        t["dec_rank"] = int((dv < t["dec"]).sum()) + 1
    best = top[0]
    print(f"그대로: 11월 {flat_n:.1f}%  12월 {flat_d:.1f}%")
    print(f"11월에 그대로보다 나은 모델 {int((nv < flat_n).sum())}개, 12월 {int((dv < flat_d).sum())}개, 순위 상관 {rho:.2f}")
    for t in top:
        print(t["cfg"], f"11월 {t['nov']:.1f}%  12월 {t['dec']:.1f}% (12월 {t['dec_rank']}위)")
    dbest = res[int(np.argmin(dv))]
    print("12월 1등:", dbest["cfg"], f"11월 {dbest['nov']:.1f}% ({int((nv < dbest['nov']).sum()) + 1}위)")
    out = {"nov_days": days[c1 + 1:c2 + 1], "dec_days": days[c2 + 1:], "nov": nov.tolist(), "dec": dec.tolist(),
           "hist_days": days[c1 - 40:c1 + 1], "hist": px[c1 - 40:c1 + 1].tolist(),
           "base1": float(px[c1]), "base2": float(px[c2]), "flat_n": flat_n, "flat_d": flat_d, "rho": rho,
           "beat_n": int((nv < flat_n).sum()), "beat_d": int((dv < flat_d).sum()),
           "both": int(((nv < flat_n) & (dv < flat_d)).sum()),
           "top": [{k: t[k] for k in ("cfg", "nov", "dec", "dec_rank", "f1", "f2")} for t in top],
           "dbest": {"cfg": dbest["cfg"], "nov": dbest["nov"], "dec": dbest["dec"],
                     "nov_rank": int((nv < dbest["nov"]).sum()) + 1},
           "pts": [[round(min(a, 200), 2), round(min(b, 200), 2), r["cfg"][0]] for a, b, r in zip(nv, dv, res)]}
    json.dump(out, open(sys.argv[2], "w"), ensure_ascii=False)
