"""SEC 내부자 거래 데이터셋(Form 4) → 장내 매수(거래 코드 P) 사건표.
사용: python research/sec_insider.py <f345 폴더> <출력 csv>
한 줄 = Form 4 한 건(한 사람이 한 번에 신고한 장내 매수 묶음):
  filed(제출일), ticker, cik, owner, rel(D/O/T 조합: 이사·임원·10% 주주), title, value($), shares, price, own_after,
  pct(보유 증가율 %), tdate(거래일), plan(10b5-1 계획 매매 표시, 2023~)"""
import csv, datetime as dt, io, os, sys, zipfile
from collections import defaultdict

MON = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def pdate(s):
    try:
        d, m, y = s.split("-")
        return dt.date(int(y), MON[m.upper()], int(d))
    except Exception:
        return None


def rows(z, name):
    with z.open(name) as f:
        rd = csv.reader(io.TextIOWrapper(f, "utf-8", errors="replace"), delimiter="\t", quoting=csv.QUOTE_NONE)
        head = next(rd)
        ix = {h: i for i, h in enumerate(head)}
        for r in rd:
            yield r, ix


def fnum(x):
    try:
        return float(x)
    except Exception:
        return 0.0


def parse_zip(path):
    z = zipfile.ZipFile(path)
    sub = {}
    for r, ix in rows(z, "SUBMISSION.tsv"):
        if r[ix["DOCUMENT_TYPE"]] != "4":
            continue
        sub[r[ix["ACCESSION_NUMBER"]]] = (pdate(r[ix["FILING_DATE"]]), r[ix["ISSUERTRADINGSYMBOL"]].strip().upper(),
                                          r[ix["ISSUERCIK"]], r[ix["AFF10B5ONE"]] if "AFF10B5ONE" in ix else "")
    buys = defaultdict(lambda: [0.0, 0.0, 0.0, None])        # value, shares, own_after(max), first tdate
    for r, ix in rows(z, "NONDERIV_TRANS.tsv"):
        acc = r[ix["ACCESSION_NUMBER"]]
        if acc not in sub or r[ix["TRANS_CODE"]] != "P" or r[ix["TRANS_ACQUIRED_DISP_CD"]] != "A":
            continue
        sh, px = fnum(r[ix["TRANS_SHARES"]]), fnum(r[ix["TRANS_PRICEPERSHARE"]])
        if sh <= 0 or px <= 0:
            continue
        b = buys[acc]
        b[0] += sh * px
        b[1] += sh
        b[2] = max(b[2], fnum(r[ix["SHRS_OWND_FOLWNG_TRANS"]]))
        td = pdate(r[ix["TRANS_DATE"]])
        b[3] = td if b[3] is None or (td and td < b[3]) else b[3]
    own = {}
    for r, ix in rows(z, "REPORTINGOWNER.tsv"):
        acc = r[ix["ACCESSION_NUMBER"]]
        if acc in buys and acc not in own:
            rel = r[ix["RPTOWNER_RELATIONSHIP"]]
            code = ("D" if "Director" in rel else "") + ("O" if "Officer" in rel else "") + ("T" if "TenPercent" in rel else "")
            own[acc] = (r[ix["RPTOWNERCIK"]], code, r[ix["RPTOWNER_TITLE"]].replace(",", " ").strip())
    out = []
    for acc, (v, sh, after, td) in buys.items():
        filed, tk, cik, plan = sub[acc]
        oc, rel, title = own.get(acc, ("", "", ""))
        before = after - sh
        pct = (sh / before * 100) if before > 0 else 999.0
        out.append([filed, tk, cik, oc, rel, title, round(v, 2), sh, round(v / sh, 4), after, round(pct, 2), td, plan])
    return out


def main(folder, out):
    allr = []
    for fn in sorted(os.listdir(folder)):
        if fn.endswith(".zip"):
            r = parse_zip(os.path.join(folder, fn))
            allr += r
            print(fn, len(r), flush=True)
    allr.sort(key=lambda x: (x[0] or dt.date.min))
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["filed", "ticker", "cik", "owner", "rel", "title", "value", "shares", "price", "own_after", "pct", "tdate", "plan"])
        w.writerows(allr)
    print("total", len(allr))


if __name__ == "__main__":
    main(*sys.argv[1:])
