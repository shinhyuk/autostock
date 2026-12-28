"""가설 (12/28 매일 점검): 국내 유상증자처럼, 미국도 주식 발행 서류(424B 투자설명서)를 낸 종목은 그 뒤 약한가?
  424B5 = 등록해 둔 선반(S-3)에서 실제로 주식·채권을 파는 보충 설명서 (유상증자·ATM 시작) · 424B4 = 공모가 확정(IPO·추가 공모)
  424B3 = 기존 주주(사모 투자자) 물량을 시장에 팔 수 있게 등록 (소형주 희석 매물).
자료: SEC EDGAR 분기 목록(full-index/form.idx, 2016~2026) → CIK 를 지금 종목 코드로(company_tickers.json, 상장폐지 종목은 빠짐 = 결과를 덜 나쁘게 보이게 함).
수익: 공시 L 번째 거래일 시가에 사서 20거래일 뒤 종가, 비용 편도 0.35%, IWM 대비, 대조군(같은 종목 같은 해 아무 날)을 뺌.
사용: python research/us_offering.py fetch <저장 폴더>   (분기 목록 받아 424B 줄만 남김)
      python research/us_offering.py test <저장 폴더> <미국 일봉 폴더> <company_tickers.json>"""
import sys, os, json, math, time, urllib.request
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

UA = {"User-Agent": "autostock-bot research-bot@example.com"}
FORMS = ("424B5", "424B4", "424B3")
H = 20


def fetch(folder):
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, "offer_rows.jsonl")
    n = 0
    with open(out, "w") as fo:
        for y in range(2016, 2027):
            for q in range(1, 5):
                url = f"https://www.sec.gov/Archives/edgar/full-index/{y}/QTR{q}/form.idx"
                try:
                    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                        lines = r.read().decode("latin-1").splitlines()
                except Exception as e:
                    print(y, q, "실패", e, file=sys.stderr)
                    continue
                hdr = next(i for i, l in enumerate(lines) if l.startswith("Form Type"))
                for l in lines[hdr + 2:]:
                    parts = l.split()                    # 끝에서부터: 파일 · 날짜 · CIK (회사 이름 길이가 달라 칸 위치가 밀림)
                    if len(parts) >= 4 and parts[0] in FORMS and parts[-3].isdigit():
                        fo.write(json.dumps({"form": parts[0], "cik": int(parts[-3]), "date": parts[-2]}) + "\n")
                        n += 1
                time.sleep(0.2)
                print(y, q, n, file=sys.stderr)
    return n


def load_px(folder, sym, cache={}):
    if sym in cache:
        return cache[sym]
    p = os.path.join(folder, sym + ".npz")
    d = None
    if os.path.exists(p) and os.path.getsize(p) > 0:
        z = np.load(p)
        d = {k: z[k] for k in z.files}
        ok = (d["o"] > 0) & (d["c"] > 0)
        d = {k: v[ok] for k, v in d.items()}
        d["dv"] = pd.Series(d["raw"] * d["v"]).rolling(20, min_periods=5).mean().shift(1).values
    cache[sym] = d
    return d


def excess(d, b, start_ord, lag):
    i0 = int(np.searchsorted(d["d"], start_ord, side="right"))
    j = i0 + lag - 1
    if j < 0 or j + H - 1 >= len(d["d"]):
        return np.nan, np.nan
    r = d["c"][j + H - 1] * (1 - 0.0035) / (d["o"][j] * 1.0035) - 1
    bi, bj = np.searchsorted(b["d"], d["d"][j]), np.searchsorted(b["d"], d["d"][j + H - 1])
    if bj >= len(b["d"]) or b["d"][bi] != d["d"][j] or b["d"][bj] != d["d"][j + H - 1]:
        return np.nan, np.nan
    if abs(r) > 3:                                   # 자료 오류(분할 누락 등)로 보이는 것 뺌
        return np.nan, np.nan
    return r - (b["c"][bj] / b["o"][bi] - 1), d["dv"][i0] if i0 < len(d["dv"]) else np.nan


def test(folder, pxdir, tickers_json):
    tk = json.load(open(tickers_json))
    cik2t = {}
    for v in tk.values():
        cik2t.setdefault(int(v["cik_str"]), v["ticker"].replace(".", "-"))
    ev = pd.DataFrame([json.loads(l) for l in open(os.path.join(folder, "offer_rows.jsonl"))])
    ev["sym"] = ev.cik.map(cik2t)
    ev = ev.dropna(subset=["sym"])
    ev["date"] = pd.to_datetime(ev.date)
    ev = ev.sort_values("date")
    keep, last = [], {}
    for r in ev.itertuples(index=False):                 # 같은 종목 같은 서류는 60일 안 첫 번째만
        k = (r.sym, r.form)
        if k not in last or (r.date - last[k]).days > 60:
            keep.append(r)
            last[k] = r.date
    ev = pd.DataFrame(keep)
    b = load_px(pxdir, "IWM")
    rng = np.random.default_rng(3)
    print(f"424B 서류 {len(ev):,}건 (지금 상장 종목, 같은 서류 60일 안 중복 뺌)")
    print(f"공시 L 번째 거래일 시가 매수 → {H}거래일 보유 · IWM 대비 수익에서 대조군을 뺀 값 (t값) · 하루 거래대금으로 나눔")
    for per, a, z in (("2016~2020", "2016-01-01", "2020-12-31"), ("2021~2026", "2021-01-01", "2026-12-31")):
        print(f"\n[{per}]")
        for form in FORMS:
            x = ev[(ev.form == form) & (ev.date >= a) & (ev.date <= z)]
            rows = []
            for s, f in zip(x.sym, x.date):
                d = load_px(pxdir, s)
                if d is None:
                    continue
                o = f.toordinal()
                e = {L: excess(d, b, o, L)[0] for L in (1, 5, 20, 40)}
                _, dv = excess(d, b, o, 1)
                pl = [excess(d, b, (pd.Timestamp(f.year, 1, 1) + pd.Timedelta(days=int(rng.integers(0, 365)))).toordinal(), 1)[0] for _ in range(3)]
                rows.append({**{f"L{L}": v for L, v in e.items()}, "dv": dv, "pl": np.nanmean(pl) if not all(np.isnan(pl)) else np.nan})
            t = pd.DataFrame(rows)
            for lab, m in (("작은 종목 (하루 거래대금 < $2천만)", t.dv < 2e7), ("큰 종목 (≥ $2천만)", t.dv >= 2e7)):
                y = t[m]
                pl = y.pl.dropna()
                out = []
                for L in (1, 5, 20, 40):
                    e = y[f"L{L}"].dropna()
                    if len(e) < 20:
                        out.append(f"L{L} -")
                        continue
                    dif = e.mean() - pl.mean()
                    se = math.sqrt(e.var(ddof=1) / len(e) + pl.var(ddof=1) / len(pl))
                    out.append(f"L{L} {dif * 100:+6.2f}% (t {dif / se:+5.1f}, 중앙값 {e.median() * 100:+5.1f}%)")
                print(f"  {form} {lab:<26} n{len(y):>5} · " + " · ".join(out))


if __name__ == "__main__":
    if sys.argv[1] == "fetch":
        print(fetch(sys.argv[2]))
    else:
        test(*sys.argv[2:5])
