"""단타 부품(개장 되돌림·돌파(주도주 필터 유/무)·박스권) 워크포워드: 분기마다 그 전 분기들까지의 성적으로
'켤 부품'을 고르고 그 분기에 적용. 기준: 그 부품의 지난 누적 평균 손익 > 0 이면 켬 (최근 2개 분기만 보는 방식도 비교).
사용: python wf_intraday.py <2년 1분봉 폴더>"""
import sys, itertools, numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import probsize as P, constit as K, constfilter as F

def q(d): return f"{d.year}Q{(d.month - 1) // 3 + 1}"

if __name__ == "__main__":
    folder = sys.argv[1]
    tr = P.signals(P.build(folder, "1m", 1), 1)
    F.tag(tr, K.build(folder, "1m", 1), 1)
    for t in tr:
        t["part"] = t["kind"] if t["kind"] != "orb" else ("orb_lead" if (t["lead"] or 0) >= 1 else "orb_weak")
    parts = ["fade", "orb_lead", "orb_weak", "box"]
    Q = sorted({q(t["date"]) for t in tr})
    def cum(ts):
        return (np.prod([1 + t["base"] / 100 for t in ts]) - 1) * 100 if ts else 0.0
    print(f"분기 {Q[0]}~{Q[-1]}, 신호 {len(tr)}개")
    print("\n[분기별 부품 성적 (누적 %)]")
    print("  " + " ".join(f"{p:>9}" for p in parts))
    for k in Q:
        print(f"  {k} " + " ".join(f"{cum([t for t in tr if q(t['date']) == k and t['part'] == p]):+9.1f}" for p in parts))
    print("\n[워크포워드 vs 고정 조합] (첫 2개 분기는 학습만)")
    res = {}
    for look in ("전부", "최근2"):
        total = []
        sel_log = []
        for i, k in enumerate(Q):
            if i < 2: continue
            past_q = Q[:i] if look == "전부" else Q[i - 2:i]
            on = [p for p in parts if (lambda g: g and np.mean([t["base"] for t in g]) > 0)([t for t in tr if q(t["date"]) in past_q and t["part"] == p])]
            g = [t for t in tr if q(t["date"]) == k and t["part"] in on]
            total += g; sel_log.append(f"{k}:{'+'.join(on) or '쉼'}")
        res[look] = total
        print(f"  워크포워드({look} 분기 기준): {len(total)}회 누적 {cum(total):+.1f}%  | " + " ".join(sel_log))
    for combo in [("fade",), ("orb_lead",), ("orb_lead", "orb_weak"), ("box",), ("fade", "box"), ("fade", "orb_lead", "orb_weak", "box")]:
        g = [t for t in tr if t["part"] in combo and q(t["date"]) in Q[2:]]
        print(f"  고정 {'+'.join(combo):<30} {len(g):3d}회 승률 {np.mean([t['win'] for t in g]) * 100:3.0f}% 누적 {cum(g):+7.1f}%")
