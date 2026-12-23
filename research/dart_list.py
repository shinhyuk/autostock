"""DART 공시검색(웹, 키 필요 없음)으로 보고서 종류별 과거 공시 목록 받기 — research/filings_bt.py 용.
사용: python research/dart_list.py <폴더> [시작연도] [끝연도]
결과: <폴더>/list_<보고서>.jsonl  (한 줄 = {rcp, date, corp_code, corp, mkt, title, filer, note})
      <폴더>/corp_codes.json      (corp_code → 종목코드, 기업개황 팝업에서)
DART 서버에 부담 주지 않게 1초에 한 번만 요청."""
import json, os, re, sys, time, html, urllib.parse, urllib.request

REPORTS = ["주요사항보고서(자기주식취득결정)", "주식소각결정", "단일판매ㆍ공급계약체결", "주요사항보고서(유상증자결정)",
           "주요사항보고서(전환사채권발행결정)", "주요사항보고서(무상증자결정)", "영업(잠정)실적(공정공시)",
           "연결재무제표기준영업(잠정)실적(공정공시)"]   # 큰 회사 대부분은 연결 기준으로 냄 (이름이 달라 따로 받아야 함)
UA = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/x-www-form-urlencoded"}
MKT = {"tagCom_kospi": "KS", "tagCom_kosdaq": "KQ", "tagCom_konex": "KN", "tagCom_etc": "ETC"}
_last = [0.0]


def post(url, data, tries=5):
    for i in range(tries):
        wait = 1.0 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, urllib.parse.urlencode(data).encode(), UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            print("retry", url, e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    return ""


def parse(h):
    out = []
    for tr in re.findall(r"<tr>(.*?)</tr>", h, re.S):
        m_rcp = re.search(r"rcpNo=(\d{14})", tr)
        m_cc = re.search(r"openCorpInfoNew\('(\d{8})'", tr)
        if not m_rcp or not m_cc:
            continue
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        txt = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip() for t in tds]
        mk = re.search(r'class="(tagCom_\w+)"', tr)
        out.append({"rcp": m_rcp.group(1), "date": txt[4].replace(".", "-") if len(txt) > 4 else "",
                    "corp_code": m_cc.group(1), "corp": re.sub(r"^\S\s", "", txt[1]).strip() if len(txt) > 1 else "",
                    "mkt": MKT.get(mk.group(1) if mk else "", "?"), "title": txt[2] if len(txt) > 2 else "",
                    "filer": txt[3] if len(txt) > 3 else "", "note": txt[5] if len(txt) > 5 else ""})
    return out


def fetch_report(folder, rn, y0, y1):
    path = os.path.join(folder, "list_" + re.sub(r"[^\w가-힣]", "_", rn) + ".jsonl")
    seen = set()
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            seen.add(json.loads(line)["rcp"])
    done_years = set()
    mark = path + ".years"
    if os.path.exists(mark):
        done_years = set(json.load(open(mark)))
    for y in range(y0, y1 + 1):
        if y in done_years:
            continue
        page, total = 1, None
        while True:
            h = post("https://dart.fss.or.kr/dsab007/detailSearch.ax", {
                "currentPage": page, "maxResults": 100, "maxLinks": 10, "sort": "date", "series": "asc",
                "reportName": rn, "startDate": f"{y}0101", "endDate": f"{y}1231", "businessCode": "all",
                "autoSearch": "N", "finalReport": "recent"})
            m = re.search(r"\[총 ([\d,]+)건\]", h)
            total = int(m.group(1).replace(",", "")) if m else 0
            rows = parse(h)
            with open(path, "a", encoding="utf-8") as f:
                for r in rows:
                    if r["rcp"] not in seen:
                        seen.add(r["rcp"])
                        f.write(json.dumps(r, ensure_ascii=False) + "\n")
            if not rows or page * 100 >= total:
                break
            page += 1
        print(f"{rn} {y}: {total}건", flush=True)
        done_years.add(y)
        json.dump(sorted(done_years), open(mark, "w"))


def corp_codes(folder):
    """corp_code → 종목코드 (기업개황 팝업)."""
    path = os.path.join(folder, "corp_codes.json")
    cc = json.load(open(path)) if os.path.exists(path) else {}
    need = set()
    for fn in os.listdir(folder):
        if fn.startswith("list_") and fn.endswith(".jsonl"):
            for line in open(os.path.join(folder, fn), encoding="utf-8"):
                r = json.loads(line)
                if r["mkt"] in ("KS", "KQ") and r["corp_code"] not in cc:
                    need.add(r["corp_code"])
    print(f"기업개황 {len(need)}곳", flush=True)
    import threading
    it, lk = iter(enumerate(sorted(need))), threading.Lock()

    def work():
        while True:
            with lk:
                try:
                    n, c = next(it)
                except StopIteration:
                    return
            h = get_popup(c)
            t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))
            m = re.search(r"종목코드 ([0-9A-Z]{6})", t)
            with lk:
                cc[c] = m.group(1) if m else ""
                if n % 50 == 0:
                    json.dump(cc, open(path, "w"))
                    print(f"  {n}/{len(need)}", flush=True)
    th = [threading.Thread(target=work) for _ in range(4)]
    [x.start() for x in th]
    [x.join() for x in th]
    json.dump(cc, open(path, "w"))


_plk = None


def get_popup(c):
    """동시 요청용: 요청 사이 0.4초 간격만 지킴 (응답 1~4초)."""
    global _plk
    import threading
    if _plk is None:
        _plk = threading.Lock()
    for i in range(4):
        with _plk:
            w = 0.4 - (time.time() - _last[0])
            if w > 0:
                time.sleep(w)
            _last[0] = time.time()
        try:
            req = urllib.request.Request("https://dart.fss.or.kr/dsae001/selectPopup.ax",
                                         urllib.parse.urlencode({"selectKey": c}).encode(), UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            print("retry", c, e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    return ""

if __name__ == "__main__":
    folder = sys.argv[1]
    os.makedirs(folder, exist_ok=True)
    y0 = int(sys.argv[2]) if len(sys.argv) > 2 else 2016
    y1 = int(sys.argv[3]) if len(sys.argv) > 3 else 2026
    only = sys.argv[4].split(",") if len(sys.argv) > 4 else REPORTS
    for rn in only:
        fetch_report(folder, rn, y0, y1)
    corp_codes(folder)
