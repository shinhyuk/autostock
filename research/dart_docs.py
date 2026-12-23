"""DART 공시 본문에서 숫자 뽑기 — 잠정실적(영업이익 전년 대비), 공급계약(매출액 대비 %).
사용: python research/dart_docs.py <lists 폴더> <종류: perf|contract> [시작일 YYYY-MM-DD]
결과: <lists 폴더>/doc_<종류>.jsonl (rcp 마다 한 줄). 이미 받은 rcp 는 건너뜀. 1초에 한 번만 요청."""
import html, json, os, re, sys, threading, time, urllib.request

UA = {"User-Agent": "Mozilla/5.0"}
_last = [0.0]
_lk = threading.Lock()
GAP = 0.4                     # 요청 사이 최소 간격(초): 응답이 1~4초라 일꾼 4명이 나눠 씀 → 실제로는 초당 1~2회


def get(url, tries=4):
    for i in range(tries):
        with _lk:
            w = GAP - (time.time() - _last[0])
            if w > 0:
                time.sleep(w)
            _last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                b = r.read()
            for enc in ("utf-8", "cp949"):
                try:
                    return b.decode(enc)
                except UnicodeDecodeError:
                    pass
            return b.decode("cp949", "replace")
        except Exception as e:
            print("retry", url, e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    return ""


def cells(rcp):
    m = get(f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcp}")
    v = re.search(r'viewDoc\("(\d+)",\s*"(\d+)",\s*"(\d+)",\s*"(\d+)",\s*"(\d+)",\s*"(\w+)"', m)
    if not v:
        return []
    h = get("https://dart.fss.or.kr/report/viewer.do?rcpNo={}&dcmNo={}&eleId={}&offset={}&length={}&dtd={}".format(*v.groups()))
    h = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", h, flags=re.S | re.I)
    t = html.unescape(re.sub(r"<[^>]+>", "|", h))
    return [c for c in (re.sub(r"\s+", " ", x).strip() for x in t.split("|")) if c]


def num(s):
    s = s.replace(",", "").replace("△", "-").strip()
    try:
        return float(s)
    except ValueError:
        return None


VALWORDS = ("흑자전환", "적자전환", "적자지속", "흑자지속", "적자확대", "적자축소", "-")


def row_tokens(c, i):
    """'영업이익' 같은 줄 이름 뒤 '당해실적' 칸들. '(12.3%)' 처럼 괄호 친 증감율은 앞 칸에 붙임."""
    j = i + 1
    if j < len(c) and c[j].startswith("당해"):
        j += 1
    out = []
    while j < len(c) and len(out) < 12:
        x = c[j]
        if x.startswith("누계") or (re.search("[가-힣]", x) and x.replace(" ", "") not in VALWORDS):
            break
        if x.startswith("(") and out:
            out[-1] = out[-1] + " " + x
        else:
            out.append(x)
        j += 1
    return out


def parse_perf(c):
    """해마다 표 모양이 다름: 5칸 [당기, 전기, 전기대비, 전년동기, 전년동기대비] 또는
    7칸 [당기, 전기, 전기대비%, 전환, 전년동기, 전년동기대비%, 전환] (2025 하반기부터)."""
    out = {}
    for key, name in (("op", "영업이익"), ("sales", "매출액"), ("ni", "당기순이익")):
        for i, x in enumerate(c):
            if x.replace(" ", "").startswith(name):
                t = row_tokens(c, i)
                first = lambda s: num(s.split(" ")[0]) if s else None
                if len(t) == 7:
                    out[key] = {"cur": first(t[0]), "prev": first(t[1]), "ly": first(t[4]), "turn": t[6], "raw": t}
                elif len(t) == 5:
                    out[key] = {"cur": first(t[0]), "prev": first(t[1]), "ly": first(t[3]), "turn": t[4], "raw": t}
                else:
                    out[key] = {"cur": None, "ly": None, "raw": t}
                break
    unit = next((x for x in c if "단위" in x), "")
    out["unit"] = unit[:30]
    out["v"] = 2
    return out


def parse_contract(c):
    out = {}
    for i, x in enumerate(c):
        k = x.replace(" ", "")
        if k.startswith("매출액대비") and "pct" not in out:
            for y in c[i + 1:i + 3]:
                v = num(y)
                if v is not None:
                    out["pct"] = v
                    break
        elif k.startswith("계약금액") and "amt" not in out:
            for y in c[i + 1:i + 3]:
                v = num(y)
                if v is not None:
                    out["amt"] = v
                    break
        elif k.startswith("최근매출액") and "rev" not in out:
            for y in c[i + 1:i + 3]:
                v = num(y)
                if v is not None:
                    out["rev"] = v
                    break
        elif k.startswith("계약상대") and "who" not in out and i + 1 < len(c):
            out["who"] = c[i + 1][:40]
    return out


LISTS = {"perf": "list_영업_잠정_실적_공정공시_.jsonl", "contract": "list_단일판매ㆍ공급계약체결.jsonl",
         "perf2": "list_연결재무제표기준영업_잠정_실적_공정공시_.jsonl"}       # perf2 = 연결 기준 (큰 회사 대부분)


def main(folder, kind, since="2016-01-01"):
    out = os.path.join(folder, f"doc_{kind}.jsonl")
    done = set()
    if os.path.exists(out):
        done = {json.loads(l)["rcp"] for l in open(out, encoding="utf-8")}
    if kind == "perf3":                                   # 고친 파서로 다시: 2024~ 거래 가능한 종목만 (목록은 미리 만든 파일)
        rows = [json.loads(l) for l in open(os.path.join(folder, "todo_perf3.jsonl"), encoding="utf-8")]
    else:
        rows = [json.loads(l) for l in open(os.path.join(folder, LISTS[kind]), encoding="utf-8")]
    rows = [r for r in rows if r["mkt"] in ("KS", "KQ") and "정정" not in r["title"] and "자회사" not in r["title"]
            and r["date"] >= since and r["rcp"] not in done]
    rows.sort(key=lambda r: r["date"], reverse=True)              # 최근 것부터
    print(f"{kind}: {len(rows)}건 받을 것", flush=True)
    fn = parse_perf if kind.startswith("perf") else parse_contract
    it, lk, wl = iter(enumerate(rows)), threading.Lock(), threading.Lock()
    f = open(out, "a", encoding="utf-8")

    def work():
        while True:
            with lk:
                try:
                    n, r = next(it)
                except StopIteration:
                    return
            try:
                d = fn(cells(r["rcp"]))
            except Exception as e:
                d = {"err": str(e)[:80]}
            d["rcp"] = r["rcp"]
            with wl:
                f.write(json.dumps(d, ensure_ascii=False) + "\n")
                f.flush()
            if n % 100 == 0:
                print(f"  {n}/{len(rows)} {r['date']}", flush=True)
    th = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in th]
    [t.join() for t in th]
    f.close()

if __name__ == "__main__":
    main(*sys.argv[1:])
