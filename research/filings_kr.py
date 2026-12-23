"""한국 DART 공시 백테스트 — H2(잠정실적) · H3(회사 스스로 내는 호재/악재 공시).
사용: python research/filings_kr.py <dart lists 폴더> <한국 일봉 폴더> [symbols 만 뽑기: --list <출력>]
사건 = 정정·자회사 공시를 뺀 원 공시. 같은 회사 같은 날 여러 건이면 하나로.
DART 목록에는 접수 '날짜'만 있어서 다음 거래일 시가에 산다고 봄 (장중 공시면 그날 움직임은 놓침 → day0 칸에 따로 표시).
지수 대비 = 코스피 종목은 ^KS11, 코스닥 종목은 ^KQ11 의 같은 기간 시가→종가."""
import json, os, sys
import numpy as np
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filings_bt as F

TRAIN = (pd.Timestamp("2016-01-01"), pd.Timestamp("2021-12-31"))
TEST = (pd.Timestamp("2022-01-01"), pd.Timestamp("2026-12-31"))
TYPES = {
    "자사주 취득 결정": "list_주요사항보고서_자기주식취득결정_.jsonl",
    "주식 소각 결정": "list_주식소각결정.jsonl",
    "공급계약 체결": "list_단일판매ㆍ공급계약체결.jsonl",
    "유상증자 결정": "list_주요사항보고서_유상증자결정_.jsonl",
    "전환사채 발행 결정": "list_주요사항보고서_전환사채권발행결정_.jsonl",
    "무상증자 결정": "list_주요사항보고서_무상증자결정_.jsonl",
    "잠정실적 (영업이익)": ("list_연결재무제표기준영업_잠정_실적_공정공시_.jsonl", "list_영업_잠정_실적_공정공시_.jsonl"),
}


def load_events(folder):
    cc = json.load(open(os.path.join(folder, "corp_codes.json")))
    out = []
    for name, fns in TYPES.items():
      for fn in (fns if isinstance(fns, tuple) else (fns,)):
        p = os.path.join(folder, fn)
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8"):
            r = json.loads(line)
            if r["mkt"] not in ("KS", "KQ") or "정정" in r["title"] or "자회사" in r["title"] or "철회" in r["title"]:
                continue
            code = cc.get(r["corp_code"], "")
            if not code:
                continue
            out.append({"type": name, "rcp": r["rcp"], "date": r["date"], "code": code, "mkt": r["mkt"], "corp": r["corp"],
                        "title": r["title"]})
    ev = pd.DataFrame(out)
    ev = ev.drop_duplicates(["type", "code", "date"])
    ev["sym"] = ev.code + np.where(ev.mkt == "KS", ".KS", ".KQ")
    ev["when"] = ev.date
    ev["filed"] = pd.to_datetime(ev.date)
    ev["bench_key"] = ev.mkt
    return ev


def perf_docs(folder):
    """잠정실적 본문. perf3 = 고친 파서(표 모양 5칸/7칸 구분). 옛 파서 결과는 표 모양을 확실히 아는 것만
    (yoy 칸이 숫자로 읽힌 것 = 7칸 또는 '증감액(증감율)' 모양 → 당기·전년동기 위치가 맞음)."""
    rows = []
    for k in ("perf3", "perf2", "perf"):
        p = os.path.join(folder, f"doc_{k}.jsonl")
        if not os.path.exists(p):
            continue
        for l in open(p, encoding="utf-8"):
            r = json.loads(l)
            op = r.get("op") or {}
            if r.get("v") == 2 or op.get("yoy") is not None:
                rows.append(r)
    return pd.DataFrame(rows).drop_duplicates("rcp") if rows else pd.DataFrame()


def join_docs(ev, folder):
    p = os.path.join(folder, "doc_contract.jsonl")
    if os.path.exists(p):
        d = pd.DataFrame([json.loads(l) for l in open(p, encoding="utf-8")]).drop_duplicates("rcp")
        ev = ev.merge(d[["rcp"] + [c for c in ("pct", "amt") if c in d]], on="rcp", how="left")
    d = perf_docs(folder)
    if len(d):
        get = lambda o, k: o.get(k) if isinstance(o, dict) and o.get(k) is not None else np.nan
        d["op_cur"] = d["op"].apply(lambda o: get(o, "cur"))
        d["op_ly"] = d["op"].apply(lambda o: get(o, "ly"))
        d["sales_g"] = d["sales"].apply(lambda o: get(o, "yoy") / 100)
        c, l = d.op_cur, d.op_ly
        g = np.where(l > 0, c / l.where(l > 0) - 1, np.nan)
        d["perf"] = np.select([c.isna() | l.isna(), (l <= 0) & (c > 0), c <= 0, g >= 0.5, g <= -0.3],
                              ["", "흑자 전환", "적자", "흑자 · +50% 이상", "흑자 · -30% 이하"], "흑자 · -30~+50%")
        ev = ev.merge(d[["rcp", "op_cur", "op_ly", "sales_g", "perf"]], on="rcp", how="left")
    return ev


def show(rows, h):
    print(f"{'':<40}{'건수':>7}{f'{h}일 평균':>10}{'중앙값':>8}{'지수 대비':>9}{'t':>6}{'이긴 비율':>9}{'공시날':>8}{'다음날 갭':>9}")
    for s, d0, gp in rows:
        print(f"{s['label']:<40}{s['n']:>7}{s['r'] * 100:>9.2f}%{s['med'] * 100:>7.2f}%{s['x'] * 100:>8.2f}%{s['t']:>6.1f}"
              f"{s['win'] * 100:>8.0f}%{d0 * 100:>7.2f}%{gp * 100:>8.2f}%")


def main(folder, pxdir):
    ev = join_docs(load_events(folder), folder)
    px = F.PX(pxdir)
    bench = {"main": px.get("^KS11"), "KS": px.get("^KS11"), "KQ": px.get("^KQ11")}
    t = F.event_table(ev, px, "KR", bench=bench)
    t["filed"] = pd.to_datetime(t.filed)
    print(f"공시 {len(ev):,}건 → 주가·거래 조건 맞는 것 {len(t):,}건")
    print(t.groupby("type").size().to_string())
    groups = {
        "자사주 취득 결정": lambda x: x.type == "자사주 취득 결정",
        "주식 소각 결정": lambda x: x.type == "주식 소각 결정",
        "공급계약 체결 (전체)": lambda x: x.type == "공급계약 체결",
        "공급계약 · 매출액의 30% 이상": lambda x: (x.type == "공급계약 체결") & (x.get("pct", np.nan) >= 30),
        "공급계약 · 매출액의 10% 미만": lambda x: (x.type == "공급계약 체결") & (x.get("pct", np.nan) < 10),
        "잠정실적 · 흑자 전환": lambda x: x.get("perf") == "흑자 전환",
        "잠정실적 · 영업이익 +50% 이상": lambda x: x.get("perf") == "흑자 · +50% 이상",
        "잠정실적 · 영업이익 -30~+50%": lambda x: x.get("perf") == "흑자 · -30~+50%",
        "잠정실적 · 영업이익 -30% 이하": lambda x: x.get("perf") == "흑자 · -30% 이하",
        "잠정실적 · 적자": lambda x: x.get("perf") == "적자",
        "잠정실적 · 흑자전환+50%↑ · 갭 0~5%": lambda x: x.get("perf").isin(["흑자 전환", "흑자 · +50% 이상"]) & x.gap.between(0, 0.05),
        "유상증자 결정": lambda x: x.type == "유상증자 결정",
        "전환사채 발행 결정": lambda x: x.type == "전환사채 발행 결정",
        "무상증자 결정": lambda x: x.type == "무상증자 결정",
    }
    for per, (a, b) in (("앞 기간 2016~2021 (규칙 고르기)", TRAIN), ("뒤 기간 2022~2026 (확인)", TEST)):
        for h in (1, 5, 20, 60):
            print(f"\n== {per} · {h}거래일 보유 · 비용·세금 뺀 수익 · 다음 거래일 시가 매수 ==")
            rows = []
            for name, f in groups.items():
                x = t[(t.filed >= a) & (t.filed <= b)]
                try:
                    x = x[f(x)]
                except Exception:
                    continue
                rows.append((F.summarize(x, name, h), x["day0"].mean() if "day0" in x else np.nan, x["gap"].mean()))
            show(rows, h)
    # 잠정실적: 본문 숫자는 2024~2026 만 (고친 파서). 그 구간만 따로.
    x = t[(t.type == "잠정실적 (영업이익)") & (t.filed >= pd.Timestamp("2024-01-01"))]
    if "perf" in x:
        print(f"\n== 한국 잠정실적 2024~2026 · 다음 거래일 시가 매수 · 비용 뺀 수익 (본문 숫자 읽은 {x.perf.fillna('').ne('').sum():,}건 / {len(x):,}건) ==")
        for h in (1, 5, 20, 60):
            rows = []
            for name in ("흑자 전환", "흑자 · +50% 이상", "흑자 · -30~+50%", "흑자 · -30% 이하", "적자"):
                y = x[x.perf == name]
                rows.append((F.summarize(y, name, h), y["day0"].mean(), y["gap"].mean()))
            y = x[x.perf.isin(["흑자 전환", "흑자 · +50% 이상"]) & x.gap.between(0, 0.05)]
            rows.append((F.summarize(y, "흑자전환·+50%↑ 이면서 갭 0~5%", h), y["day0"].mean(), y["gap"].mean()))
            print(f"-- {h}거래일 --")
            show(rows, h)
    # 대조군: 같은 종목들의 같은 해 아무 날 (한국 소형주 전체가 지수보다 약했던 몫을 빼려고)
    rng = np.random.default_rng(1)
    p = ev[["sym", "mkt", "filed"]].copy()
    p["bench_key"] = p.mkt
    p["filed"] = [pd.Timestamp(f.year, 1, 1) + pd.Timedelta(days=int(rng.integers(0, 365))) for f in p.filed]
    p = p[p.filed < pd.Timestamp("2026-12-15")]
    p["when"] = p.filed.dt.strftime("%Y-%m-%d")
    pl = F.event_table(p, px, "KR", bench=bench)
    pl["filed"] = pd.to_datetime(pl.filed)
    print("\n== 대조군(같은 종목 아무 날)보다 얼마나 나았나 · 지수 대비 수익의 차이 ==")
    for per, (a, b) in (("2016~2021", TRAIN), ("2022~2026", TEST)):
        base = {h: F.summarize(pl[(pl.filed >= a) & (pl.filed <= b)], "p", h)["x"] for h in (1, 5, 20, 60)}
        print(f"[{per}] 대조군 지수 대비: " + "  ".join(f"{h}일 {base[h] * 100:+.2f}%" for h in (1, 5, 20, 60)))
        for name, f in groups.items():
            x = t[(t.filed >= a) & (t.filed <= b)]
            try:
                x = x[f(x)]
            except Exception:
                continue
            if len(x) < 20:
                continue
            print(f"  {name:<36} n{len(x):>5}  " + "  ".join(
                f"{h}일 {(F.summarize(x, name, h)['x'] - base[h]) * 100:+6.2f}%" for h in (1, 5, 20, 60)))
    t.to_csv(os.path.join(folder, "kr_table.csv"), index=False)
    return t, px


def todo_perf3(folder, pxdir, since="2024-01-01"):
    """dart_docs.py perf3 가 받을 잠정실적 목록: since 이후, 거래 가능한 종목, 아직 믿을 만하게 안 읽힌 것."""
    ev = load_events(folder)
    ev = ev[(ev.type == "잠정실적 (영업이익)") & (ev.filed >= pd.Timestamp(since))]
    px, ok = F.PX(pxdir), []
    for r in ev.itertuples():
        d = px.get(r.sym)
        if d is None:
            continue
        i = int(np.searchsorted(d["d"], r.filed.toordinal(), side="right"))
        if 20 < i < len(d["d"]) and d["raw"][i - 1] >= F.MINPX["KR"] and d["dv20"][i] >= F.MINDV["KR"]:
            ok.append((r.rcp, r.date))
    good = set(perf_docs(folder).get("rcp", []))
    with open(os.path.join(folder, "todo_perf3.jsonl"), "w", encoding="utf-8") as f:
        for rcp, date in ok:
            if rcp not in good:
                f.write(json.dumps({"rcp": rcp, "date": date, "mkt": "KS", "title": ""}, ensure_ascii=False) + "\n")
    print(len(ev), len(ok))


if __name__ == "__main__":
    if "--todo-perf3" in sys.argv:
        todo_perf3(sys.argv[1], sys.argv[2])
    elif "--list" in sys.argv:
        ev = load_events(sys.argv[1])
        syms = sorted(set(ev.sym)) + ["^KS11", "^KQ11"]
        open(sys.argv[sys.argv.index("--list") + 1], "w").write("\n".join(syms) + "\n")
        print(len(syms))
    else:
        main(*sys.argv[1:3])
