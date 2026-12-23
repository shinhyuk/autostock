"""DART '최근공시' 화면에서 날짜별 공시 목록을 접수 시각(시:분)과 함께 받기.
사용: python research/dart_times.py <출력 jsonl> <시작 YYYY-MM-DD> <끝 YYYY-MM-DD>
유가(Y)·코스닥(K) 두 묶음, 한 쪽에 100건씩. 이미 받은 날짜는 건너뜀. 1초에 한 번만 요청."""
import datetime as dt, html, json, os, re, sys, time, urllib.parse, urllib.request

UA = {"User-Agent": "Mozilla/5.0"}
_last = [0.0]


def post(data, tries=4):
    for i in range(tries):
        w = 1.0 - (time.time() - _last[0])
        if w > 0:
            time.sleep(w)
        _last[0] = time.time()
        try:
            req = urllib.request.Request("https://dart.fss.or.kr/dsac001/search.ax", urllib.parse.urlencode(data).encode(), UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            print("retry", data.get("selectDate"), e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    return ""


def rows(h, day):
    out = []
    for r in re.findall(r"<tr>(.*?)</tr>", h, re.S):
        tm = re.search(r"<td>\s*(\d{2}:\d{2})\s*</td>", r)
        rc = re.search(r"rcpNo=(\d{14})", r)
        cc = re.search(r"openCorpInfoNew\('(\d{8})'", r)
        mk = re.search(r'class="tagCom_(kospi|kosdaq|konex|etc)"', r)
        if not (tm and rc):
            continue
        a = re.search(r'id="r_\d+"[^>]*>(.*?)</a>', r, re.S)
        title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", a.group(1) if a else ""))).strip()
        corp = re.search(r"기업개황 새창\"\s*>\s*(.*?)\s*</a>", r, re.S)
        out.append({"day": day, "time": tm.group(1), "rcp": rc.group(1), "corp_code": cc.group(1) if cc else "",
                    "mkt": {"kospi": "KS", "kosdaq": "KQ", "konex": "KN"}.get(mk.group(1) if mk else "", "ETC"),
                    "corp": html.unescape(corp.group(1)).strip() if corp else "", "title": title})
    return out


def main(out, d0, d1):
    done = set()
    if os.path.exists(out):
        done = {json.loads(l)["day"] for l in open(out, encoding="utf-8")}
    d, end = dt.date.fromisoformat(d0), dt.date.fromisoformat(d1)
    with open(out, "a", encoding="utf-8") as f:
        while d <= end:
            day = d.isoformat()
            if d.weekday() < 5 and day not in done:
                n = 0
                for pg in ("Y", "K"):
                    page = 1
                    while True:
                        h = post({"currentPage": page, "maxResults": 100, "maxLinks": 10, "sort": "", "series": "", "pageGrouping": pg,
                                  "mdayCnt": 0, "selectDate": d.strftime("%Y.%m.%d"), "textCrpCik": ""})
                        rs = rows(h, day)
                        for r in rs:
                            f.write(json.dumps(r, ensure_ascii=False) + "\n")
                        n += len(rs)
                        tot = re.search(r'totalCnt" value="(\d+)', h)
                        if not rs or not tot or page * 100 >= int(tot.group(1)):
                            break
                        page += 1
                f.flush()
                print(day, n, flush=True)
            d += dt.timedelta(days=1)


if __name__ == "__main__":
    main(*sys.argv[1:4])
