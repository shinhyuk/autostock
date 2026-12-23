"""SEC EDGAR 자료 받기 — research/filings_bt.py 용 (키 필요 없음. SEC 규칙대로 User-Agent 를 밝히고 초당 10회 미만).
사용: python research/sec_fetch.py <폴더> [insider] [facts] [subs]
  insider: 내부자 거래 데이터셋 (Form 3/4/5 정형 자료, 2006Q1~, 분기마다 zip) → <폴더>/f345/*.zip
  facts:   XBRL companyfacts 일괄 zip (회사별 재무 숫자 + 제출일)             → <폴더>/companyfacts.zip
  subs:    submissions 일괄 zip (회사별 공시 목록, 8-K 항목·접수 시각)          → <폴더>/submissions.zip
"""
import os, re, sys, time, urllib.request

UA = {"User-Agent": "autostock-research research-bot@example.com"}


def get(url, path=None, tries=5):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=600) as r:
                if path is None:
                    return r.read()
                tmp = path + ".part"
                with open(tmp, "wb") as f:
                    while True:
                        b = r.read(1 << 20)
                        if not b:
                            break
                        f.write(b)
                os.replace(tmp, path)
                return True
        except Exception as e:
            print("retry", url, e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    return None


def insider(folder):
    d = os.path.join(folder, "f345")
    os.makedirs(d, exist_ok=True)
    page = get("https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets").decode("utf-8", "replace")
    links = sorted(set(re.findall(r'href="(/files/[^"]*?(\d{4}q\d)_form345\.zip)"', page)), key=lambda x: x[1])
    for href, q in links:
        p = os.path.join(d, f"{q}.zip")
        if os.path.exists(p):
            continue
        get("https://www.sec.gov" + href, p)
        print("insider", q, os.path.getsize(p) if os.path.exists(p) else "FAIL", flush=True)
        time.sleep(0.3)


if __name__ == "__main__":
    folder = sys.argv[1]
    os.makedirs(folder, exist_ok=True)
    what = sys.argv[2:] or ["insider", "facts", "subs"]
    if "insider" in what:
        insider(folder)
    if "facts" in what and not os.path.exists(os.path.join(folder, "companyfacts.zip")):
        get("https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip", os.path.join(folder, "companyfacts.zip"))
        print("companyfacts done", flush=True)
    if "subs" in what and not os.path.exists(os.path.join(folder, "submissions.zip")):
        get("https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip", os.path.join(folder, "submissions.zip"))
        print("submissions done", flush=True)
