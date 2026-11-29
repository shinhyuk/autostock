"""Massive(옛 Polygon.io) 에서 몇 년치 1분봉을 받아 Yahoo 와 같은 모양([초, 시가, 고가, 저가, 종가, 거래량])으로 저장하고,
같은 자료로 5분봉도 만들어 둔다. 무료 키: 분당 5회, 과거 2년.

키는 환경 변수 MASSIVE_API_KEY (또는 소문자 massive_api_key) 에서 읽어 Authorization: Bearer 헤더로 보낸다.
키 값은 화면·파일에 남기지 않는다.

사용: python fetch_massive.py <1분봉 폴더> <5분봉 폴더> [종목,종목,...] [시작 YYYY-MM-DD]
예:   python research/fetch_massive.py long1 long5 SOXL,SOXS,SOXX,NVDA,AVGO,AMD,TQQQ 2024-12-01
"""
import json, os, sys, time, datetime, urllib.request, urllib.error

BASE = "https://api.massive.com"
SYMS = ["SOXL", "SOXS", "SOXX", "NVDA", "AVGO", "AMD", "TQQQ", "TSM", "MU"]
GAP = 12.5                                   # 무료: 분당 5회


def key() -> str:
    k = os.environ.get("MASSIVE_API_KEY") or os.environ.get("massive_api_key") or ""
    if not k:
        sys.exit("환경 변수 MASSIVE_API_KEY(또는 massive_api_key)가 없음 — 새 세션에서 다시 실행")
    return k.strip()


_last = [0.0]


def get(url: str, k: str) -> dict:
    for attempt in range(6):
        wait = GAP - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {k}", "User-Agent": "autostock-research"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                print("  요청 한도 — 60초 쉼", file=sys.stderr); time.sleep(60); continue
            if e.code in (401, 403):
                sys.exit(f"인증 실패 HTTP {e.code} — 키 또는 플랜 확인")
            print(f"  HTTP {e.code}, 다시 시도", file=sys.stderr); time.sleep(10)
        except Exception as e:
            print(f"  {type(e).__name__}: {e}, 다시 시도", file=sys.stderr); time.sleep(10)
    raise SystemExit("여러 번 실패: " + url.split("?")[0])


def fetch(sym: str, start: str, end: str, k: str) -> list[list]:
    rows: dict[int, list] = {}
    # 한 번에 5만 봉까지 → 두 달씩 나눠 요청 (장전·장후 포함 하루 최대 960봉)
    d0 = datetime.date.fromisoformat(start); d1 = datetime.date.fromisoformat(end)
    while d0 <= d1:
        e = min(d1, d0 + datetime.timedelta(days=45))
        url = f"{BASE}/v2/aggs/ticker/{sym}/range/1/minute/{d0}/{e}?adjusted=true&sort=asc&limit=50000"
        while url:
            j = get(url, k)
            for b in j.get("results") or []:
                rows[int(b["t"] // 1000)] = [int(b["t"] // 1000), b["o"], b["h"], b["l"], b["c"], b.get("v", 0)]
            url = j.get("next_url")
        print(f"  {sym} {d0}~{e}: 누적 {len(rows)}봉", file=sys.stderr)
        d0 = e + datetime.timedelta(days=1)
    return [rows[t] for t in sorted(rows)]


def to5(rows: list[list]) -> list[list]:
    out: dict[int, list] = {}
    for t, o, h, l, c, v in rows:
        b = t - t % 300
        x = out.get(b)
        if x is None:
            out[b] = [b, o, h, l, c, v]
        else:
            x[2] = max(x[2], h); x[3] = min(x[3], l); x[4] = c; x[5] += v
    return [out[t] for t in sorted(out)]


if __name__ == "__main__":
    d1m, d5m = sys.argv[1], sys.argv[2]
    syms = sys.argv[3].split(",") if len(sys.argv) > 3 else SYMS
    start = sys.argv[4] if len(sys.argv) > 4 else str(datetime.date.today() - datetime.timedelta(days=730))
    end = str(datetime.date.today())
    os.makedirs(d1m, exist_ok=True); os.makedirs(d5m, exist_ok=True)
    k = key()
    for s in syms:
        p1 = os.path.join(d1m, f"{s}_1m.json")
        if os.path.exists(p1):
            print(f"{s}: 이미 있음, 건너뜀"); continue
        rows = fetch(s, start, end, k)
        json.dump(rows, open(p1, "w")); json.dump(to5(rows), open(os.path.join(d5m, f"{s}_5m.json"), "w"))
        print(f"{s}: 1분봉 {len(rows)}개 저장")
