"""NVDA 과적합 모델 5개: 2026-10-30 까지로 학습 → 2026-11 (19거래일) 추정 (12/13 사용자 요청).

일부러 과거 그래프를 '완벽하게' 따라가게 만든 모델들:
  1. 다항식   — 최근 2년 로그가격에 30차 체비쇼프 다항식
  2. 푸리에   — 최근 3년 로그가격 = 추세선 + 주기 성분 150개
  3. 패턴매칭 — 최근 20일 모양과 가장 닮은 과거 구간 10개, 그 뒤 20일을 평균
  4. 랜덤포레스트 — 지난 20일 수익률·이동평균 비율 → 내일 수익률, 나무 깊이 제한 없음 (학습 데이터 거의 암기)
  5. AR(120)  — 지난 120일 수익률의 선형 조합, 규제 없음
비교 기준: 그대로(10/30 종가 유지)

추가 검증: 같은 방법으로 2024-11 ~ 2026-10 의 24개월을 하나씩 (그 전 달 말까지 학습 → 다음 달 추정).
데이터: Yahoo 일봉 수정종가. 실행: python research/nvda_overfit.py <nvda.json> <out.json>
"""
from __future__ import annotations

import json
import sys

import numpy as np
from numpy.polynomial import chebyshev as C
from sklearn.ensemble import RandomForestRegressor

H = 20            # 최대 추정 기간 (거래일)


def poly(lp: np.ndarray, h: int, n=504, deg=30):
    y = lp[-n:]
    x = np.linspace(-1, 1, n)
    c = C.chebfit(x, y, deg)
    step = x[1] - x[0]
    xf = 1 + step * np.arange(1, h + 1)
    return C.chebval(x, c), C.chebval(xf, c)


def fourier(lp: np.ndarray, h: int, n=756, k=150):
    y = lp[-n:]
    t = np.arange(n + h)
    cols = [np.ones(n + h), t / n]
    for j in range(1, k + 1):
        w = 2 * np.pi * j * t / n
        cols += [np.sin(w), np.cos(w)]
    X = np.column_stack(cols)
    b, *_ = np.linalg.lstsq(X[:n], y, rcond=None)
    return X[:n] @ b, X[n:] @ b


def analog(lp: np.ndarray, h: int, w=20, k=10):
    r = np.diff(lp)
    q = r[-w:]
    q = (q - q.mean()) / (q.std() + 1e-12)
    best = []
    for i in range(w, len(r) - h - w):               # 끝부분(겹치는 구간)은 제외
        s = r[i - w:i]
        s = (s - s.mean()) / (s.std() + 1e-12)
        best.append((float(np.sum((s - q) ** 2)), i))
    best.sort()
    paths = np.array([np.cumsum(r[i:i + h]) for _, i in best[:k]])
    # 학습 구간 '적합'은 정의가 없어 마지막 값 그대로 사용 (적합 오차 계산에서 제외)
    return None, lp[-1] + paths.mean(0)


def feats(r: np.ndarray, lp: np.ndarray, i: int) -> list[float]:
    lag = list(r[i - 20:i][::-1])
    ma = [lp[i] - lp[i - m:i].mean() for m in (5, 20, 60)]
    return lag + ma


def forest(lp: np.ndarray, h: int, n=1500, seed=0):
    lp = lp[-(n + 80):]
    r = np.diff(lp)                                   # r[i] = lp[i+1]-lp[i]
    X = [feats(r, lp, i) for i in range(60, len(r))]
    y = [r[i] for i in range(60, len(r))]
    m = RandomForestRegressor(n_estimators=300, max_depth=None, min_samples_leaf=1, bootstrap=False,
                              max_features=0.5, random_state=seed, n_jobs=-1).fit(X, y)
    fit =lp[60:-1] + m.predict(X)                    # 하루 앞 적합 (실제 어제 값 + 예측 수익률)
    lp2, r2 = list(lp), list(r)
    for _ in range(h):
        a, b = np.array(lp2), np.array(r2)
        d = float(m.predict([feats(b, a, len(b))])[0])
        r2.append(d)
        lp2.append(lp2[-1] + d)
    return (np.array(fit), lp[61:]), np.array(lp2[-h:])


def ar(lp: np.ndarray, h: int, p=120, n=2000):
    r = np.diff(lp[-(n + p + 1):])
    X = np.array([r[i - p:i][::-1] for i in range(p, len(r))])
    y = r[p:]
    X1 = np.column_stack([np.ones(len(X)), X])
    b, *_ = np.linalg.lstsq(X1, y, rcond=None)
    fit = lp[-len(y) - 1:-1] + X1 @ b
    rr = list(r)
    out = [lp[-1]]
    for _ in range(h):
        d = b[0] + float(np.dot(b[1:], np.array(rr[-p:][::-1])))
        rr.append(d)
        out.append(out[-1] + d)
    return (fit, lp[-len(y):]), np.array(out[1:])


MODELS = {"다항식 30차": poly, "푸리에 150개": fourier, "패턴매칭": analog, "랜덤포레스트": forest, "AR(120)": ar}


def run(lp: np.ndarray, h: int) -> dict:
    out = {}
    for name, f in MODELS.items():
        fit, fc = f(lp, h)
        if fit is None:
            err = None
        elif isinstance(fit, tuple):                  # 하루 앞 적합 (forest, ar)
            p, a = fit
            err = float(np.mean(np.abs(np.exp(p - a) - 1)) * 100)
        else:
            n = len(fit)
            err = float(np.mean(np.abs(np.exp(fit - lp[-n:]) - 1)) * 100)
        out[name] = {"fit_err": err, "fc": np.exp(np.clip(fc, -20, 20)).tolist()}     # 다항식은 폭발하므로 잘라 둠
    out["그대로"] = {"fit_err": None, "fc": [float(np.exp(lp[-1]))] * h}
    return out


def score(fc, act) -> dict:
    fc, act = np.array(fc[:len(act)]), np.array(act)
    return {"mape": float(np.mean(np.abs(fc / act - 1)) * 100), "end_err": float((fc[-1] / act[-1] - 1) * 100),
            "dir_ok": bool(np.sign(fc[-1] - base) == np.sign(act[-1] - base))}


if __name__ == "__main__":
    rows = json.load(open(sys.argv[1]))
    days = [d for d, _ in rows]
    px = np.array([x for _, x in rows])
    lp = np.log(px)
    cut = max(i for i, d in enumerate(days) if d <= "2026-10-31")
    nov = [i for i, d in enumerate(days) if "2026-11-01" <= d <= "2026-11-30"]
    base = px[cut]
    res = run(lp[:cut + 1], len(nov))
    act = px[nov].tolist()
    main = {"train_end": days[cut], "base": float(base), "days": [days[i] for i in nov], "actual": act,
            "hist_days": days[cut - 250:cut + 1], "hist": px[cut - 250:cut + 1].tolist(), "models": {}}
    for k, v in res.items():
        main["models"][k] = {**v, **score(v["fc"], act)}
        print(f"{k:10s} 학습오차 {v['fit_err'] if v['fit_err'] is None else round(v['fit_err'], 2)}%  "
              f"11월 평균오차 {main['models'][k]['mape']:.1f}%  말일 {v['fc'][-1]:.1f} vs {act[-1]:.1f}")

    # 24개월 반복 검증
    months = sorted({d[:7] for d in days if "2024-11" <= d[:7] <= "2026-10"})
    wf = {k: [] for k in res}
    for mth in months:
        idx = [i for i, d in enumerate(days) if d[:7] == mth]
        c0 = idx[0] - 1
        b0 = px[c0]
        r = run(lp[:c0 + 1], len(idx))
        a = px[idx]
        for k, v in r.items():
            f = np.array(v["fc"])
            wf[k].append({"m": mth, "mape": float(np.mean(np.abs(f / a - 1)) * 100),
                          "dir_ok": bool(np.sign(f[-1] - b0) == np.sign(a[-1] - b0)),
                          "end_err": float(abs(f[-1] / a[-1] - 1) * 100)})
        print(mth, " ".join(f"{k[:4]}:{wf[k][-1]['mape']:.0f}" for k in wf))
    ups = 0
    for mth in months:
        idx = [i for i, d in enumerate(days) if d[:7] == mth]
        ups += px[idx[-1]] > px[idx[0] - 1]
    main["up_months"] = int(ups)
    print("24개월 중 오른 달", ups)
    main["walk"] = {k: {"mape": float(np.median([min(x["mape"], 999) for x in v])), "end_err": float(np.median([x["end_err"] for x in v])),
                        "dir": sum(x["dir_ok"] for x in v), "n": len(v),
                        "wins_vs_flat": sum(x["mape"] < y["mape"] for x, y in zip(v, wf["그대로"]))}
                    for k, v in wf.items()}
    for k, v in main["walk"].items():
        print(f"{k:10s} 24개월 평균오차 {v['mape']:.1f}%  방향 {v['dir']}/{v['n']}  그대로보다 나은 달 {v['wins_vs_flat']}")
    json.dump(main, open(sys.argv[2], "w"), ensure_ascii=False)
