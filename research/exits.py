"""뉴스·이벤트로 급등한 날 산 종목: 손절·목표·추적 매도·보유 기간·뒤쫓기·금액을 데이터로 정한다.
자료: 미국 243종목 일봉 2015~2026 (Yahoo 수정주가). 이벤트 = 전일 대비 +5% 이상 & 거래량이 50일 평균의 2.5배 이상 & 주가 $2 이상.
진입: (가) 이벤트 날 종가 (뉴스 직후 장중에 산 것에 가까움) (나) 다음 날 시가. 비용 왕복 0.5%.
같은 날 손절·목표 둘 다 닿으면 손절로 봄(보수적), 시가가 손절 밖이면 시가에 청산.
한계: 지금 살아 있는 종목만이라 생존 편향이 있음 (망한 종목 빠짐) → 결과가 실제보다 좋게 나올 수 있다.
사용: python exits.py <일봉 폴더>"""
import json, os, sys, math, statistics as S
import numpy as np
COST = 0.5

def load(path):
    j = json.load(open(path))["chart"]["result"][0]
    q = j["indicators"]["quote"][0]; adj = j["indicators"]["adjclose"][0]["adjclose"]
    rows = []
    for t, o, h, l, c, v, a in zip(j["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"], adj):
        if None in (o, h, l, c, v, a) or c <= 0:
            continue
        k = a / c
        rows.append((t, o * k, h * k, l * k, a, v))
    return rows

def atr(rows, i, n=14):
    tr = [max(rows[j][2], rows[j - 1][4]) - min(rows[j][3], rows[j - 1][4]) for j in range(i - n + 1, i + 1)]
    return sum(tr) / n

def events(folder):
    ev = []
    for f in sorted(os.listdir(folder)):
        try:
            r = load(os.path.join(folder, f))
        except Exception:
            continue
        for i in range(60, len(r) - 62):
            pc, c, v = r[i - 1][4], r[i][4], r[i][5]
            av = sum(x[5] for x in r[i - 50:i]) / 50
            if c < 2 or av <= 0:
                continue
            mv = c / pc - 1
            if mv >= 0.05 and v >= 2.5 * av:
                ev.append({"sym": f[:-5], "i": i, "r": r, "mv": mv, "atr": atr(r, i) / c, "year": __import__("datetime").datetime.utcfromtimestamp(r[i][0]).year})
    return ev

def run(e, entry="close", kind="fix", T=None, Sp=None, N=20, k=3.0, s0=2.0):
    r, i = e["r"], e["i"]
    if entry == "close":
        px, j0 = r[i][4], i + 1
    else:
        px, j0 = r[i + 1][1], i + 1
    a = e["atr"] * px
    stop = px * (1 - Sp / 100) if kind == "fix" else px - s0 * a
    tgt = px * (1 + T / 100) if (kind == "fix" and T) else None
    hi = px
    for d, j in enumerate(range(j0, min(j0 + N, len(r)))):
        o, h, l, c = r[j][1], r[j][2], r[j][3], r[j][4]
        if entry == "open" and j == j0:
            o = px                                   # 다음 날 시가에 샀으면 그 날은 시가부터
        if o <= stop:
            return (o / px - 1) * 100 - COST, d + 1
        if l <= stop:
            return (stop / px - 1) * 100 - COST, d + 1
        if tgt and h >= tgt:
            return (max(o, tgt) / px - 1) * 100 - COST, d + 1
        if kind == "trail":
            hi = max(hi, c)
            stop = max(stop, hi - k * a)
    j = min(j0 + N, len(r)) - 1
    return (r[j][4] / px - 1) * 100 - COST, N

def stats(v):
    v = np.array(v)
    return f"{len(v):5d}회 승률 {np.mean(v > 0) * 100:3.0f}% 평균 {v.mean():+6.2f}% 중간 {np.median(v):+6.2f}% (상위10% {np.percentile(v, 90):+5.1f} / 하위10% {np.percentile(v, 10):+5.1f})"

if __name__ == "__main__":
    E = events(sys.argv[1])
    print(f"이벤트 {len(E)}개 · {len({e['sym'] for e in E})}종목 · ATR 중간 {np.median([e['atr'] for e in E]) * 100:.1f}%")
    early = [e for e in E if e["year"] <= 2020]; late = [e for e in E if e["year"] >= 2021]
    def show(name, **kw):
        v = [run(e, **kw)[0] for e in E]; a = [run(e, **kw)[0] for e in early]; b = [run(e, **kw)[0] for e in late]
        days = np.mean([run(e, **kw)[1] for e in E])
        print(f"  {name:<44} {stats(v)} · 평균 {days:4.1f}일 | 15~20년 {np.mean(a):+5.2f} · 21~26년 {np.mean(b):+5.2f}")
    for entry in ("close", "open"):
        print(f"\n[진입: {'이벤트 날 종가' if entry == 'close' else '다음 날 시가'}]")
        print(" 보유만 (손절·목표 없음)")
        for N in (5, 10, 20, 40, 60):
            show(f"  {N}거래일 보유", entry=entry, kind="fix", T=None, Sp=99, N=N)
        print(" 고정 목표 + 고정 손절 (최대 20일)")
        for T in (8, 15, 25, 40):
            for Sp in (6, 10, 15):
                show(f"  목표 +{T}% · 손절 -{Sp}%", entry=entry, kind="fix", T=T, Sp=Sp, N=20)
        print(" 목표 없이 추적 손절 (최고 종가 - k×ATR, 첫 손절 2×ATR)")
        for k in (2.0, 3.0, 4.0):
            for N in (20, 40, 60):
                show(f"  추적 {k:g}×ATR · 최대 {N}일", entry=entry, kind="trail", k=k, s0=2.0, N=N)
        for s0 in (1.5, 3.0):
            show(f"  추적 3×ATR · 첫 손절 {s0:g}×ATR · 최대 40일", entry=entry, kind="trail", k=3.0, s0=s0, N=40)
    print("\n[뒤쫓기: 이벤트 날 오른 폭별, 다음 날 시가 진입 · 추적 3×ATR · 최대 40일]")
    for lo, hi in ((0.05, 0.10), (0.10, 0.15), (0.15, 0.25), (0.25, 9)):
        g = [e for e in E if lo <= e["mv"] < hi]
        print(f"  +{lo * 100:.0f}~{hi * 100 if hi < 9 else 999:.0f}%: " + stats([run(e, entry='open', kind='trail', k=3, s0=2, N=40)[0] for e in g]))
    print("\n[금액: 같은 금액 vs 같은 위험(손절까지 잃는 돈이 같게) — 추적 3×ATR · 40일, 다음 날 시가]")
    eq = [run(e, entry='open', kind='trail', k=3, s0=2, N=40)[0] for e in E]
    w = np.array([min(2.0, 0.05 / max(2 * e["atr"], 0.01)) for e in E])          # 위험 5% 기준 비중, 최대 2배
    rr = np.array(eq) * w
    print(f"  같은 금액: 평균 {np.mean(eq):+.2f}% · 표준편차 {np.std(eq):.1f} · 평균/편차 {np.mean(eq) / np.std(eq):.3f}")
    print(f"  같은 위험: 평균 {np.mean(rr) / np.mean(w):+.2f}% (금액 가중) · 평균/편차 {np.mean(rr) / np.std(rr):.3f}")
    print("\n[비교: 이벤트가 아닌 아무 날 다음 날 시가에 사서 40일 추적 3×ATR — 같은 종목 무작위 1만 개]")
    import random
    random.seed(1)
    allr = []
    for f in random.sample(sorted(os.listdir(sys.argv[1])), 120):
        try:
            r = load(os.path.join(sys.argv[1], f))
        except Exception:
            continue
        if len(r) < 200: continue
        for _ in range(80):
            i = random.randint(60, len(r) - 62)
            if r[i][4] >= 2:
                allr.append(run({"r": r, "i": i, "atr": atr(r, i) / r[i][4]}, entry="open", kind="trail", k=3, s0=3, N=60)[0])
    print("  아무 날 · 추적 3×ATR · 첫 손절 3×ATR · 60일: " + stats(allr))
    print("  이벤트 날 · 같은 규칙:                    " + stats([run(e, entry="close", kind="trail", k=3, s0=3, N=60)[0] for e in E]))
