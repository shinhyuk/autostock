"""한국 공시 '뜨자마자' 사면 남나 — DART 접수 시각(시:분) + 야후 5분봉 (최근 약 60거래일).
사용: python research/filings_intraday.py <times.jsonl> <corp_codes.json> <5분봉 폴더> <일봉 폴더>
살 때: 접수 시각 뒤 L분(1·10·30분)이 지난 첫 5분봉 시가. 장 전(09:00 전) 공시는 그날 첫 시가, 장 끝난 뒤 공시는 다음 날 첫 시가.
팔 때: 그날 종가 / 다음 날 종가 / 5거래일 뒤 종가. 비용·세금 왕복 0.43%.
'놓친 몫' = 공시 직전 가격(접수 시각이 든 5분봉의 시가) → 산 값."""
import datetime as dt, json, os, re, sys, threading, time, urllib.request, zoneinfo
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F

KST = zoneinfo.ZoneInfo("Asia/Seoul")
TYPES = [("공급계약", r"단일판매ㆍ공급계약체결|단일판매·공급계약체결"), ("자사주 취득", r"자기주식취득결정"), ("주식 소각", r"주식소각결정"),
         ("무상증자", r"무상증자결정"), ("유상증자", r"유상증자결정"), ("전환사채", r"전환사채권발행결정"),
         ("잠정실적", r"영업\(잠정\)실적"), ("실적 30% 변동", r"매출액또는손익구조")]
CB, CS = F.COST["KR"]


def kind(title):
    if re.search(r"정정|자회사|철회|첨부|연장|변경", title):
        return None
    for k, p in TYPES:
        if re.search(p, title):
            return k
    return None


def fetch5(sym, folder):
    p = os.path.join(folder, sym + ".json")
    if os.path.exists(p):
        return
    for i in range(3):
        try:
            u = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=5m&range=60d"
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                j = json.load(r)["chart"]["result"][0]
            q = j["indicators"]["quote"][0]
            json.dump({"t": j.get("timestamp", []), "o": q.get("open", []), "c": q.get("close", [])}, open(p, "w"))
            return
        except Exception:
            time.sleep(2 * (i + 1))
    json.dump({"t": [], "o": [], "c": []}, open(p, "w"))


def op_growth(o):
    """영업이익 전년 같은 기간 대비. 흑자 전환은 9.99, 적자 전환·적자 확대는 음수."""
    if not isinstance(o, dict) or o.get("cur") is None or o.get("ly") is None:
        return np.nan
    c, l = o["cur"], o["ly"]
    if l > 0:
        return c / l - 1
    if c > 0:
        return 9.99
    return (c - l) / abs(l) if l else np.nan


def load5(sym, folder):
    j = json.load(open(os.path.join(folder, sym + ".json")))
    t = np.array(j["t"], dtype=np.int64)
    o = np.array([np.nan if x is None else x for x in j["o"]], float)
    c = np.array([np.nan if x is None else x for x in j["c"]], float)
    ok = ~np.isnan(o) & (o > 0)
    return t[ok], o[ok], c[ok]


def main(times, ccfile, folder5, pxdir):
    cc = json.load(open(ccfile))
    rows = [json.loads(l) for l in open(times, encoding="utf-8")]
    ev = []
    for r in rows:
        k = kind(r["title"])
        code = cc.get(r["corp_code"], "")
        if k and r["mkt"] in ("KS", "KQ") and code and r["rcp"][:8] == r["day"].replace("-", ""):
            ev.append({**r, "type": k, "sym": code + (".KS" if r["mkt"] == "KS" else ".KQ")})
    ev = pd.DataFrame(ev).drop_duplicates(["sym", "type", "day"])
    print(f"시각 있는 공시 {len(ev):,}건 ({ev.day.min()} ~ {ev.day.max()})", file=sys.stderr)
    os.makedirs(folder5, exist_ok=True)
    syms = sorted(set(ev.sym)) + ["^KS11", "^KQ11"]
    it, lk = iter(syms), threading.Lock()

    def work():
        while True:
            with lk:
                s = next(it, None)
            if s is None:
                return
            fetch5(s, folder5)
    th = [threading.Thread(target=work) for _ in range(6)]
    [x.start() for x in th]
    [x.join() for x in th]

    px = F.PX(pxdir)
    idx = {"KS": load5("^KS11", folder5), "KQ": load5("^KQ11", folder5)}
    out = []
    for r in ev.itertuples():
        d = px.get(r.sym)
        t5, o5, c5 = load5(r.sym, folder5)
        if d is None or len(t5) == 0:
            continue
        T = dt.datetime.fromisoformat(f"{r.day}T{r.time}:00").replace(tzinfo=KST)
        Ts = int(T.timestamp())
        day = T.date().toordinal()
        i0 = int(np.searchsorted(d["d"], day))                         # 공시 날(또는 그 뒤 첫 거래일)의 일봉 위치
        if i0 >= len(d["d"]) or i0 < 21:
            continue
        hm = (T.hour, T.minute)
        if hm >= (15, 20):
            sess = "장 끝난 뒤"
        elif hm < (9, 0):
            sess = "장 전"
        else:
            sess = "장중"
        if d["d"][i0] != day:
            sess = "쉬는 날"
        prev = float(d["raw"][i0 - 1]) if d["d"][i0] == day else float(d["raw"][i0 - 1])
        if prev < F.MINPX["KR"] or not (d["dv20"][i0] >= F.MINDV["KR"]):
            continue
        rec = {"rcp": r.rcp, "day": r.day, "time": r.time, "type": r.type, "sym": r.sym, "corp": r.corp, "sess": sess, "mkt": r.mkt}
        for L in (1, 10, 30):
            if sess == "장중":
                j = int(np.searchsorted(t5, Ts + L * 60))
                jp = int(np.searchsorted(t5, Ts, side="right")) - 1       # 접수 시각이 든 봉
                pre = o5[jp] if jp >= 0 and dt.datetime.fromtimestamp(t5[jp], KST).date().toordinal() == day else prev
                k0 = i0
            else:
                k0 = i0 + 1 if sess == "장 끝난 뒤" else i0                # 일봉에서 산 날
                if k0 >= len(d["d"]):
                    break
                start = int(dt.datetime.fromordinal(int(d["d"][k0])).replace(hour=9, tzinfo=KST).timestamp())
                j = int(np.searchsorted(t5, start))
                pre = float(d["raw"][k0 - 1])
            if j >= len(t5):
                continue
            jd = dt.datetime.fromtimestamp(t5[j], KST).date().toordinal()
            if jd != int(d["d"][k0]):                                    # 그날 안에 못 삼 (장 마감 직전 등)
                continue
            ent = o5[j]
            rec[f"miss{L}"] = ent / pre - 1
            bi = idx[r.mkt]
            jb = int(np.searchsorted(bi[0], t5[j]))                      # 같은 시각 지수 5분봉
            bd = px.get("^KS11" if r.mkt == "KS" else "^KQ11")
            for h, nm in ((0, "d0"), (1, "d1"), (5, "d5")):
                k = k0 + h
                if k >= len(d["d"]):
                    continue
                g = float(d["raw"][k0]) / ent * float(d["c"][k] / d["c"][k0])
                rec[f"{nm}_{L}"] = g * (1 - CB) * (1 - CS) - 1
                kb = int(np.searchsorted(bd["d"], d["d"][k]))
                if jb < len(bi[0]) and kb < len(bd["d"]) and bd["d"][kb] == d["d"][k]:
                    rec[f"x{nm}_{L}"] = rec[f"{nm}_{L}"] - (float(bd["c"][kb]) / bi[1][jb] - 1)
            if sess != "장중":
                break                                                    # 장 밖 공시는 지연이 같아서 한 번만
        out.append(rec)
    t = pd.DataFrame(out)
    for L in (10, 30):
        for c in ("miss", "d0_", "d1_", "d5_"):
            a, b = (f"miss{L}", "miss1") if c == "miss" else (f"{c}{L}", f"{c}1")
            if a in t:
                t[a] = t[a].where(t.sess == "장중", t[b])
    docs = os.path.join(os.path.dirname(ccfile))
    p = os.path.join(docs, "doc_contract.jsonl")
    if os.path.exists(p):
        dd = pd.DataFrame([json.loads(l) for l in open(p, encoding="utf-8")]).drop_duplicates("rcp")
        t = t.merge(dd[["rcp", "pct"]], on="rcp", how="left")
    import filings_kr
    dd = filings_kr.perf_docs(docs)
    if len(dd):
        dd["op_g"] = dd["op"].apply(op_growth)
        t = t.merge(dd[["rcp", "op_g"]], on="rcp", how="left")
    t.to_csv(os.path.join(os.path.dirname(times), "intraday_table.csv"), index=False)

    def line(x, lab, L=1):
        def m(c):
            v = x[c].dropna() if c in x else pd.Series(dtype=float)
            return f"{v.mean() * 100:+6.2f}%" if len(v) else "    -  "
        w = x[f"d1_{L}"].dropna() if f"d1_{L}" in x else pd.Series(dtype=float)
        print(f"{lab:<28}{len(x):>5}  놓친 몫 {m(f'miss{L}')}  그날 종가 {m(f'd0_{L}')}  다음날 {m(f'd1_{L}')}  5일 {m(f'd5_{L}')}"
              f"  | 지수 대비 다음날 {m(f'xd1_{L}')} 5일 {m(f'xd5_{L}')}  다음날 이긴 비율 {(w > 0).mean() * 100 if len(w) else float('nan'):3.0f}%")
    print("\n== 공시 유형 × 시간대 · 1분 뒤 첫 5분봉 시가에 삼 (장 밖 공시는 다음 첫 시가) · 비용 뺀 수익 ==")
    for k, _ in TYPES:
        x = t[t.type == k]
        if len(x) == 0:
            continue
        line(x, f"{k} (전체)")
        for s in ("장 전", "장중", "장 끝난 뒤"):
            y = x[x.sess == s]
            if len(y) >= 5:
                line(y, f"  {s}")
    print("\n== 장중 공시만 · 반응 늦을수록 ==")
    for k in ("공급계약", "자사주 취득", "잠정실적", "무상증자", "주식 소각"):
        x = t[(t.type == k) & (t.sess == "장중")]
        for L in (1, 10, 30):
            if len(x) >= 5:
                line(x, f"{k} · {L}분 뒤", L)
    print("\n== 숫자로 나눠 보기 (1분 뒤 매수) ==")
    if "op_g" in t:
        x = t[t.type == "잠정실적"]
        line(x[x.op_g >= 0.3], "잠정실적 · 영업이익 +30% 이상")
        line(x[x.op_g >= 9], "  그중 흑자 전환")
        line(x[x.op_g.between(-0.3, 0.3)], "잠정실적 · -30~+30%")
        line(x[x.op_g < -0.3], "잠정실적 · -30% 아래/적자")
        line(x[x.op_g.isna()], "잠정실적 · 숫자 못 읽음")
    if "pct" in t:
        x = t[t.type == "공급계약"]
        line(x[x.pct >= 30], "공급계약 · 매출의 30% 이상")
        line(x[x.pct.between(10, 30, inclusive="left")], "공급계약 · 10~30%")
        line(x[x.pct < 10], "공급계약 · 10% 미만")
    return t


if __name__ == "__main__":
    main(*sys.argv[1:5])
