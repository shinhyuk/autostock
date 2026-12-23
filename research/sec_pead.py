"""SEC XBRL(companyfacts) + 공시 목록(submissions) → 분기 실적 서프라이즈 사건표.
사용: python research/sec_pead.py <sec 폴더> <출력 csv>
  - 분기 EPS(희석, 없으면 기본): 기간이 80~100일인 값 중 가장 먼저 제출된 값 (나중 정정값 말고 그때 알 수 있던 값)
  - 서프라이즈(SUE) = (이번 분기 EPS − 1년 전 같은 분기 EPS) ÷ 그 차이의 지난 8분기 표준편차 (4개 이상 있을 때)
  - 발표 시각 = 분기 말 ~ 10-Q 제출 사이에 낸 첫 8-K 항목 2.02(실적 발표) 접수 시각(UTC). 없으면 10-Q 접수 시각.
한 줄: ticker, cik, end, eps, eps_ly, d, sue, ann(UTC ISO), src, q10(UTC ISO)"""
import csv, datetime as dt, json, os, sys, zipfile
from collections import defaultdict
import numpy as np


def quarters(facts):
    g = facts.get("facts", {}).get("us-gaap", {})
    for tag in ("EarningsPerShareDiluted", "EarningsPerShareBasic"):
        u = (g.get(tag) or {}).get("units", {}).get("USD/shares")
        if not u:
            continue
        best = {}
        for x in u:
            try:
                s, e = dt.date.fromisoformat(x["start"]), dt.date.fromisoformat(x["end"])
            except Exception:
                continue
            if not 80 <= (e - s).days <= 100 or x.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A"):
                continue
            f = dt.date.fromisoformat(x["filed"])
            if e not in best or f < best[e][1]:
                best[e] = (float(x["val"]), f, x.get("accn", ""))
        if len(best) >= 6:
            return best
    return {}


def filings(sub_json_list):
    """→ (8-K 2.02 접수 시각 목록, accession → 접수 시각)"""
    k8, acc = [], {}
    for r in sub_json_list:
        for i, form in enumerate(r.get("form", [])):
            a = r["accessionNumber"][i]
            t = r["acceptanceDateTime"][i]
            acc[a] = t
            if form in ("8-K", "8-K/A") and "2.02" in (r.get("items", [""])[i] or ""):
                k8.append(t)
    return sorted(k8), acc


def main(folder, out):
    tick = json.load(open(os.path.join(folder, "company_tickers.json")))
    cik2t = {}
    for v in tick.values():
        cik2t.setdefault(int(v["cik_str"]), v["ticker"].upper())
    zf = zipfile.ZipFile(os.path.join(folder, "companyfacts.zip"))
    zs = zipfile.ZipFile(os.path.join(folder, "submissions.zip"))
    subnames = defaultdict(list)
    for n in zs.namelist():
        try:
            subnames[int(n[3:13])].append(n)
        except ValueError:
            pass
    rows = []
    names = zf.namelist()
    for k, n in enumerate(names):
        try:
            cik = int(n[3:13])
        except ValueError:
            continue
        if cik not in cik2t:
            continue
        q = quarters(json.loads(zf.read(n)))
        if not q:
            continue
        sl = []
        for sn in subnames.get(cik, []):
            j = json.loads(zs.read(sn))
            sl.append(j["filings"]["recent"] if "filings" in j else j)
        k8, acc = filings(sl)
        ends = sorted(q)
        diffs = {}
        for e in ends:
            ly = [x for x in ends if 345 <= (e - x).days <= 385]
            if ly:
                diffs[e] = q[e][0] - q[ly[-1]][0]
        de = sorted(diffs)
        for i, e in enumerate(de):
            hist = [diffs[x] for x in de[max(0, i - 8):i]]
            sd = float(np.std(hist, ddof=1)) if len(hist) >= 4 else float("nan")
            eps, filed, accn = q[e]
            ly = [x for x in ends if 345 <= (e - x).days <= 385][-1]
            q10 = acc.get(accn, "")
            lo = e.isoformat()
            hi = (filed + dt.timedelta(days=1)).isoformat()
            ann = next((t for t in k8 if lo < t[:10] <= hi), "")
            src = "8-K" if ann else "10-Q"
            ann = ann or q10 or (filed.isoformat() + "T21:00:00.000Z")
            rows.append([cik2t[cik], cik, e.isoformat(), eps, q[ly][0], round(diffs[e], 4),
                         round(diffs[e] / sd, 3) if sd and sd == sd and sd > 0 else "", ann, src, q10])
        if k % 1000 == 0:
            print(k, len(names), len(rows), flush=True)
    rows.sort(key=lambda r: r[7])
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "cik", "end", "eps", "eps_ly", "d", "sue", "ann", "src", "q10"])
        w.writerows(rows)
    print("total", len(rows))


if __name__ == "__main__":
    main(*sys.argv[1:])
