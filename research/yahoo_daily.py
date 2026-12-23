"""야후 일봉을 종목마다 작은 npz 로 저장 (수정주가 기준 시가·고가·저가·종가 + 거래량).
사용: python research/yahoo_daily.py <폴더> <종목목록 파일(한 줄 한 종목)> [시작 YYYY-MM-DD]
이미 받은 종목은 건너뜀. 야후가 비워 주는 종목(상장폐지 등)은 빈 표시 파일을 남겨 다시 묻지 않음."""
import datetime as dt, json, os, sys, threading, time, urllib.request
import numpy as np

UA = {"User-Agent": "Mozilla/5.0"}
LOCK = threading.Lock()
_last = [0.0]
GAP = 0.1


def fetch(sym, p1):
    hosts = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
    for i in range(5):
        with LOCK:
            w = GAP - (time.time() - _last[0])
            if w > 0:
                time.sleep(w)
            _last[0] = time.time()
        url = (f"https://{hosts[i % 2]}/v8/finance/chart/{sym}?interval=1d&period1={p1}&period2={int(time.time())}"
               "&events=div%2Csplit")
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            time.sleep(3 * (i + 1))
        except Exception:
            time.sleep(3 * (i + 1))
    return "ERR"


def save(folder, sym, j):
    p = os.path.join(folder, sym.replace("/", "_") + ".npz")
    try:
        r = j["chart"]["result"][0]
        ts = r.get("timestamp") or []
        q = r["indicators"]["quote"][0]
        a = np.array(r["indicators"]["adjclose"][0]["adjclose"], dtype=float)
    except Exception:
        ts = []
    if len(ts) < 30:
        open(p + ".none", "w").close()
        return 0
    c = np.array(q["close"], dtype=float)
    k = a / c
    day = np.array([dt.datetime.fromtimestamp(t, dt.timezone.utc).date().toordinal() for t in ts], dtype=np.int32)
    arr = lambda x: (np.array(x, dtype=float) * k).astype(np.float32)   # noqa: E731
    np.savez_compressed(p, d=day, o=arr(q["open"]), h=arr(q["high"]), l=arr(q["low"]), c=a.astype(np.float32),
                        v=np.array([x or 0 for x in q["volume"]], dtype=np.float64), raw=c.astype(np.float32))
    return len(ts)


def main(folder, listfile, start="2009-01-01"):
    os.makedirs(folder, exist_ok=True)
    p1 = int(dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc).timestamp())
    syms = [s.strip() for s in open(listfile) if s.strip()]
    todo = [s for s in syms if not os.path.exists(os.path.join(folder, s.replace("/", "_") + ".npz"))
            and not os.path.exists(os.path.join(folder, s.replace("/", "_") + ".npz.none"))]
    print(f"{len(todo)}/{len(syms)} 받을 것", flush=True)
    it = iter(enumerate(todo))
    lk = threading.Lock()

    def worker():
        while True:
            with lk:
                try:
                    n, s = next(it)
                except StopIteration:
                    return
            j = fetch(s, p1)
            if j == "ERR":
                continue
            save(folder, s, j) if j else open(os.path.join(folder, s.replace("/", "_") + ".npz.none"), "w").close()
            if n % 200 == 0:
                print(f"  {n}/{len(todo)} {s}", flush=True)
    th = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in th]
    [t.join() for t in th]
    print("done", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
