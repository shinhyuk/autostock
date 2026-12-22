"""야후 일봉(수정주가 포함) 받기 — research/agents_bt.py 용.
사용: python research/agents_fetch.py <폴더> [종목,종목,...]
종목을 안 주면 agents_bt.UNIV + ETF 전부."""
import json, os, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "Mozilla/5.0"}


def get(sym, p1=1072915200):                      # 2004-01-01
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&period1={p1}"
           f"&period2={int(time.time())}&events=div%2Csplit")
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return json.load(r)
        except Exception as e:
            print("retry", sym, e, file=sys.stderr)
            time.sleep(2 + 2 * i)
    return None


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    if len(sys.argv) > 2:
        syms = sys.argv[2].split(",")
    else:
        from agents_bt import UNIV, ETFS
        syms = UNIV + ETFS
    for s in syms:
        p = os.path.join(out, f"{s}.json")
        if os.path.exists(p) and os.path.getsize(p) > 1000:
            continue
        j = get(s)
        if not j or not (j.get("chart") or {}).get("result"):
            print("FAIL", s)
            continue
        json.dump(j, open(p, "w"))
        print(s, len(j["chart"]["result"][0].get("timestamp") or []))
        time.sleep(0.4)
