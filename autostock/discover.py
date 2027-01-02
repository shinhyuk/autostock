"""AI 종목 발굴 (가상 포트폴리오).

하루 4번(미국 동부 07:30 · 10:30 · 13:30 · 16:30, 휴장일 제외) Claude 가 웹 검색으로 '아직 덜 알려졌지만 오를 만한' 미국 상장 종목을
찾는다 — 예: 비상장 유명 기업(뉴럴링크·앤트로픽·스페이스X 등)의 상장 협력사·부품사·비슷한 사업, 최근 상장 종목, 새 테마.
후보마다 '저점' 매수가·손절가·목표가·보유 기간을 받고, 실제 시세로 걸러낸 뒤(가격·거래대금·매수가 위치),
가상 포트폴리오가 그 가격 이하로 내려오면 사고 손절·목표·기간 만료에 판다. 성적은 같은 기간 QQQ 와 비교한다.

실계좌: LIVE__DISCOVER_LIVE_KRW(예산, 0=끔)가 있으면 같은 추천을 실계좌 장부(data/discover_live)에도 걸어 두고,
저점에 오면 한국투자증권으로 실제 매수, 손절·목표·기간 만료에 실제 매도한다. 종목당 예산의 25%, 최대 4종목,
정규장에서만, 이 장부가 산 종목만 판다(봇의 SOXL/SOXS 나 사용자가 직접 산 종목은 건드리지 않음).
기록: data/discover*/state.json (현금·보유·대기 주문), picks.jsonl (추천과 API 사용량), trades.jsonl (체결).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta

from typing import Literal

from pydantic import BaseModel, Field

from . import adapt, filings, market_hours

log = logging.getLogger("discover")
START_KRW = 10_000_000
MAX_POS = 8
POS_FRAC = 0.10                  # 종목당 자산의 10%
ORDER_DAYS = 3                   # 매수 대기 주문 유효 기간(거래일 근사: 달력 4일)
RUN_AT_ET = ((8, 30),)
# 12/7 사용자: "추천은 장 시작 1시간 전에 한 번만 하고 사고팔지 정하고, 나머지는 기사 보고 계속 트래킹"
#   → 개장 1시간 전 1번: 새 추천(살 것) + 보유 종목 점검(팔 것). 그 뒤는 속보 감시가 사고(호재)·팔기(보유 종목 악재)
BUY_PER_RUN, MIN_CONF = 3, 0.6                           # 회차마다 확신도 높은 순으로 최대 3개를 바로 삼 (12/10 사용자: 확신 60% 이상만, 보수적으로)
MODEL_PRICE = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0),
               "claude-fable-5-2": (8.0, 40.0)}               # 달러, 입력·출력 100만 토큰당 (Haiku 5.5 는 10만 토큰 이하 요청 기준)
SEARCH_USD = 10.0 / 1000                                      # 웹 검색 1회


def usage_usd(u: dict, model: str = "") -> float:
    pin, pout = MODEL_PRICE.get(u.get("model") or model, MODEL_PRICE["claude-opus-5-5"])
    return round((u.get("in", 0) * pin + u.get("out", 0) * pout) / 1e6 + u.get("search", 0) * SEARCH_USD, 4)


def month_cost(folder: str, model: str = "", month: str | None = None) -> tuple[float, int]:
    """이번 달 Claude 사용료(달러, 토큰·검색 수로 다시 계산)와 호출 횟수."""
    month = month or datetime.now().strftime("%Y-%m")
    tot, n = 0.0, 0
    for name in ("picks.jsonl", "long_picks.jsonl", "news.jsonl"):
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                for ln in f:
                    try:
                        r = json.loads(ln)
                    except ValueError:
                        continue
                    if str(r.get("ts", ""))[:7] == month and r.get("usage"):
                        tot += usage_usd(r["usage"], model); n += 1
        except FileNotFoundError:
            pass
    return tot, n

# 12/8 사용자: "인버스 상품도 있으니 악재도 확인하고 구매해" → 시장·업종·초대형주 악재면 아래 인버스 상품을 삼.
# 레버리지 인버스는 오래 들면 녹으므로 최대 INV_DAYS 일만 보유. (거래대금·시세 확인은 다른 종목과 똑같이 거침)
INVERSE_US = {"SQQQ": "나스닥100 하락 3배", "PSQ": "나스닥100 하락 1배", "SPXU": "S&P500 하락 3배", "SH": "S&P500 하락 1배",
              "SOXS": "반도체 하락 3배", "LABD": "바이오 하락 3배", "FAZ": "금융 하락 3배", "TZA": "소형주(러셀2000) 하락 3배",
              "TSLQ": "테슬라 하락", "NVDQ": "엔비디아 하락", "AAPD": "애플 하락"}
INVERSE_KR = {"114800": "KODEX 인버스 (코스피200 하락 1배)", "252670": "KODEX 200선물인버스2X (코스피200 하락 2배)",
              "251340": "KODEX 코스닥150선물인버스 (코스닥 하락 1배)"}
INV_DAYS = 5
LEVER_US = {"SOXL": "반도체 상승 3배"}   # 3배 레버리지(상승)도 오래 들면 녹으므로 인버스처럼 최대 INV_DAYS 일


def hold_days(sym: str) -> int:
    return INV_DAYS if sym in INVERSE_US or sym in INVERSE_KR or sym in LEVER_US else 84  # = RULE_DAYS


def inverse_text(d: dict) -> str:
    return ", ".join(f"{k}({v})" for k, v in d.items())


SYSTEM = """\
당신은 미국 주식에서 '아직 크게 알려지지 않았지만 앞으로 오를 만한' 종목을 찾는 리서치 담당입니다.
웹 검색으로 최근 2주 뉴스·공시·발표를 확인하고, 아래 조건을 지켜 후보를 반드시 5개 고르세요 (빈 목록 금지. 근거가 약하면 빼지 말고
확신도를 낮게 적으면 됩니다 — 살지 말지는 서버가 확신도로 정합니다).

찾는 방향:
- 비상장 유명 기업(예: 뉴럴링크, 앤트로픽, 오픈AI, 스페이스X)과 거래·협력·납품하는 상장사, 또는 같은 사업을 하는 작은 상장사
- 최근 1년 안에 상장한 기업 중 사업이 빠르게 크는 곳
- 새로 뜨는 테마(뇌-컴퓨터 인터페이스, AI 인프라·전력, 우주, 양자, 원전·SMR, 로봇 등)의 초기 수혜주
- 대형주(브로드컴·엔비디아·마이크론 등)도 뚜렷한 재료(실적·수주·신제품·가이던스 상향)가 있으면 후보로 고르세요 (12/17 사용자)
- 레버리지 ETF, 장외(OTC) 종목은 제외
- 예외: 시장·업종 전체에 분명한 악재가 보이면 후보 하나를 인버스 상품으로 할 수 있음 (최대 5일 보유). 쓸 수 있는 것만:
  {INV}

규칙:
- 미국 거래소(NYSE·NASDAQ·NYSE American) 상장 종목의 티커만. 주가 2달러 이상, 하루 거래대금이 충분한 종목
- 뒤쫓아 사지 말 것: buy_below 는 지금 가격 이하의 '저점' 가격(최근 지지선·눌림 구간)
- stop 은 buy_below 보다 낮게, target 은 buy_below 보다 높게. 근거 없는 큰 목표 금지
- 이미 보유·대기 중인 종목은 다시 추천하지 말 것
- 직전 분기 실적이 크게 나빴던 종목(EPS 가 1년 전보다 평소 변동폭의 2배 넘게 줄어듦)은 고르지 말 것: 서버가 안 삼
  (12/23 백테스트: 그 뒤 20~60일 동안 지수보다 1~2% 약함)
- 근거(thesis)는 한국어 두세 문장, 어떤 뉴스에 근거했는지 포함
- 검색은 뉴스·공시 확인에만 쓰세요. 현재가를 찾으려고 검색하지 마세요: 가격(buy_below·stop·target)은 아는 범위에서 대략 적으면
  되고, 서버가 실제 시세로 다시 맞춥니다. 티커만은 정확해야 합니다.
- confidence 는 '보유 기간 안에 손절가보다 목표가에 먼저 닿을 확률'. 부풀리지 말 것 (0.6 미만이면 사지 않음)
- scores 4개(0~10)를 반드시 채우고, confidence 가 그 점수와 맞게: 재료·신선도·근거가 높고 위험이 낮을수록 높게
- 먼저 거시 환경을 확인하세요: 최근 FOMC 결정(금리·점도표·의장 발언), 다음 FOMC·CPI·고용지표 발표일, 미 국채 10년 금리·달러 흐름.
  market_note 에 '거시: …' 로 두세 문장 쓰고 후보 판단에 반영: 금리 인상·긴축 국면이면 고평가 성장주·적자 소형주는 확신도를 낮추고,
  큰 발표(FOMC·CPI) 하루 이틀 전이면 그 영향을 thesis 에 적으세요. 시장 전체가 나빠 보이면 인버스 후보를 고려""".replace("{INV}", inverse_text(INVERSE_US))


class Scores(BaseModel):
    catalyst: int = Field(description="재료 강도 0~10: 이 뉴스·사건이 실적·주가에 주는 영향 크기")
    fresh: int = Field(description="신선도 0~10: 아직 주가에 덜 반영됐나 (이미 급등했으면 낮게)")
    evidence: int = Field(description="근거 신뢰 0~10: 공시·공식 발표 등 확인된 사실이면 높게, 소문·추측이면 낮게")
    risk: int = Field(description="위험 0~10 (높을수록 위험): 변동성·희석·적자·소송 등")


CONF_DESC = "확신도 0~1 = 보유 기간 안에 손절가보다 목표가에 먼저 닿을 확률 (솔직하게, 보통 0.4~0.8)"


class Pick(BaseModel):
    symbol: str = Field(description="미국 상장 티커 (예: ABCD)")
    name: str = Field(description="회사 이름")
    theme: str = Field(description="테마 (한국어 짧게)")
    thesis: str = Field(description="오를 만한 근거, 한국어 2~3문장, 근거 뉴스 포함")
    buy_below: float = Field(description="이 가격 이하로 내려오면 매수 (달러, 지금가 이하)")
    stop: float = Field(description="손절 가격 (달러, buy_below 보다 낮게)")
    target: float = Field(description="목표 가격 (달러, buy_below 보다 높게)")
    confidence: float = Field(description=CONF_DESC)
    horizon_days: int = Field(description="예상 보유 기간(일), 5~60")
    scores: Scores | None = Field(default=None, description="확신도의 근거 점수 4개")


class Picks(BaseModel):
    market_note: str = Field(description="거시(금리·FOMC·물가·달러) 판단과 오늘 시장·테마 요약, 2~4문장 (한국어)")
    picks: list[Pick] = Field(description="후보 정확히 5개 (빈 목록 금지)")


# ── 시세 (Yahoo) ───────────────────────────────────────────
def chart(sym: str, rng: str = "5d", interval: str = "5m", prepost: bool = False) -> dict | None:
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval={interval}"
           f"&includePrePost={'true' if prepost else 'false'}")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
            res = (json.load(r).get("chart") or {}).get("result") or []
    except Exception as e:
        log.info("시세 실패 %s: %s", sym, e)
        return None
    if not res:
        return None
    j = res[0]; q = j["indicators"]["quote"][0]
    bars = [(t, o, h, l, c, v or 0) for t, o, h, l, c, v in zip(j.get("timestamp") or [], q["open"], q["high"], q["low"], q["close"], q["volume"])
            if c is not None and h is not None and l is not None]
    return {"meta": j.get("meta") or {}, "bars": bars}


def check(p: Pick, quote_fn=chart, market: str = "us") -> tuple[bool, str, float | None, str]:
    """실제 시세로 추천을 거른다. (통과, 사유, 지금가, 바로 사기도 안 되는 이유 — 시세 없음·$2 미만·거래대금 부족이면 그 이름, 아니면 '')."""
    d = quote_fn(p.symbol.upper(), "1mo", "1d")
    if not d or not d["bars"]:
        return False, "시세 없음 (미국 상장 아님?)" if market == "us" else "시세 없음 (상장 종목 코드 확인)", None, "nodata"
    last = d["bars"][-1][4]
    vols = [b[4] * b[5] for b in d["bars"][-10:]]
    dollar = sum(vols) / len(vols) if vols else 0
    if market == "kr":
        if last < 1000:
            return False, f"주가 {last:,.0f}원 < 1,000원", last, "price"
        if dollar < 3e9:
            return False, f"하루 거래대금 {dollar / 1e8:,.0f}억원 너무 작음", last, "liquidity"
    elif last < 2:
        return False, f"주가 ${last:.2f} < $2", last, "price"
    elif dollar < 3_000_000:
        return False, f"하루 거래대금 ${dollar / 1e6:.1f}M 너무 작음", last, "liquidity"
    if not (p.stop < p.buy_below < p.target):
        return False, "손절 < 매수가 < 목표 순서가 아님", last, ""
    if p.buy_below > last * 1.02:
        return False, f"매수가 ${p.buy_below:.2f} 가 지금가 ${last:.2f} 보다 높음 (뒤쫓기)", last, ""
    if p.buy_below < last * 0.7:
        return False, f"매수가가 지금가보다 30% 넘게 낮음 (올 일 없음)", last, ""
    return True, "", last, ""


# ── 장전 추천에 넘길 최신 소식 ───────────────────────────────
def market_brief(folder: str, now: datetime, tz, hours: float = 48, n: int = 60) -> str:
    """12/9: 웹 검색이 1월 옛날 기사만 줘서 후보 0개 → 속보 감시가 모은 최근 제목과 오늘 급등락주를 같이 넘기고,
    검색할 때 날짜를 넣으라고 알려 준다."""
    st = news_state(folder)
    cut = now.timestamp() - hours * 3600
    rec = [r for r in st.get("recent") or [] if (r.get("ts") or 0) >= cut][-n:]
    mv = sorted(st.get("movers") or [], key=lambda m: -abs(m.get("pct") or 0))[:20]
    out = [f"웹 검색어에는 날짜를 넣으세요 (예: '{now:%B %Y}', '{now:%Y년 %m월}'). {now:%Y-%m-%d} 기준 2주보다 오래된 기사는 근거로 쓰지 마세요."]
    if mv:
        out.append("오늘(최근 조회) 크게 움직인 종목: " + ", ".join(
            f"{m.get('name') or m['symbol']}({m['symbol']}) {m['pct']:+.1f}%" for m in mv))
    if rec:
        out.append(f"서버가 최근 {hours:.0f}시간 모은 뉴스 제목 {len(rec)}개 (시각, 출처, 제목):")
        out += [f"- {datetime.fromtimestamp(r['ts'], tz):%m-%d %H:%M} · {r.get('p', '')} · {r['t']}" for r in rec]
    return "\n".join(out) + "\n"


# ── Claude 호출 ────────────────────────────────────────────
def ask_claude(model: str, context: str, client=None, system: str = SYSTEM, fmt=None, max_uses: int = 8):
    import anthropic
    client = client or anthropic.Anthropic(timeout=300.0, max_retries=1)
    messages = [{"role": "user", "content": context}]
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": max_uses}]
    fmt = fmt or Picks
    usage = {"in": 0, "out": 0, "search": 0}
    for _ in range(4):                                    # 서버 검색 루프가 길면 pause_turn → 이어서 다시 요청
        resp = client.messages.parse(model=model, max_tokens=16000, system=system, tools=tools,
                                     messages=messages, output_format=fmt)
        u = resp.usage
        usage["in"] += u.input_tokens or 0; usage["out"] += u.output_tokens or 0
        stu = getattr(u, "server_tool_use", None)
        usage["search"] += (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
        if resp.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": resp.content})
            continue
        if resp.stop_reason == "refusal":
            raise ValueError("Claude 가 답하지 않음 (refusal)")
        if resp.parsed_output is None:
            raise ValueError(f"추천 응답 없음 (stop_reason={resp.stop_reason})")
        usage["model"] = model
        usage["usd"] = usage_usd(usage, model)
        return resp.parsed_output, usage
    raise ValueError("검색이 끝나지 않음 (pause_turn 반복)")


# ── 가상 포트폴리오 ────────────────────────────────────────
# ── 데이터로 정한 매수·매도 규칙 (research/exits.py: 미국 243종목 10년, 이벤트 4,504건) ──
#   목표가에서 파는 것보다 '최고가에서 4×ATR 내려오면 파는 추적 손절'이 가장 많이 벌었다 (거래당 +5.2% vs 목표 +8% 고정 ≈0%).
#   첫 손절은 3×ATR (2×ATR 보다 나음), 최대 60거래일(약 84일) 보유. 같은 위험(손절까지 잃는 돈) 기준으로 금액을 조절.
RULE_K, RULE_S0, RULE_DAYS = 4.0, 3.0, 84

STOP_MIN, STOP_MAX, RISK_REF = 0.08, 0.25, 0.18


def atr_pct(sym: str, quote_fn=None) -> float | None:
    """최근 14거래일 평균 하루 변동폭(ATR) ÷ 지금가."""
    d = (quote_fn or chart)(sym, "3mo", "1d")
    b = (d or {}).get("bars") or []
    if len(b) < 16:
        return None
    tr = [max(b[j][2], b[j - 1][4]) - min(b[j][3], b[j - 1][4]) for j in range(len(b) - 14, len(b))]
    return sum(tr) / 14 / b[-1][4] if b[-1][4] else None


def rule_plan(entry: float, a: float | None) -> dict:
    """산 값과 ATR(비율)로 첫 손절·추적 폭·금액 배수를 정한다."""
    a = a if a and a > 0 else 0.06                    # 모르면 이벤트 종목 중간값(약 6%)
    sp = min(max(RULE_S0 * a, STOP_MIN), STOP_MAX)
    return {"stop": round(entry * (1 - sp), 4), "stop_pct": sp, "atr": round(a * entry, 4),
            "size_mult": min(max(RISK_REF / sp, 0.5), 1.5)}


DAILY_ORDERS = 8              # 하루 실주문(매수) 최대 횟수 — 잘못된 반복 매수를 막는 안전장치 (12/4 사고 뒤)
FULL_MSG = "보유 종목 수가 한도 {m}개에 참 (지금 {n}개) → 자리 나면 삼"
CASH_USE = 0.97               # 주문 가능 금액 중 실제로 쓰는 비율 (수수료·가격 변동 여유)
ALL_CASH_FRAC = 0.5           # 계좌 현금 전부 모드: 종목당 기준 = (AI 보유 + 주문 가능 현금)의 50% × 위험·확신도 배수 (12/17 사용자: 더 크게, 0.25 → 0.5)
CORE_ALL_MSG = "핵심 ETF 전략이 돈 100% 사용 → AI 새 매수 안 함"
DOWN_MULT = 1.0               # 시장 하락 추세(QQQ < 200일선)일 때 AI 종목 금액 배수 (12/17 사용자: 줄이지 말 것, 0.5 → 1.0)
MAX_ONE_FRAC = 1.0             # 실계좌: 한 종목 상한 (12/17 사용자: 종목별 제한 없이 → 0.5 → 1.0)


def conf_mult(c) -> float:
    """확신도에 따라 금액 배수: 0.6 → 0.7배, 0.75 → 1배, 0.9 이상 → 1.3~1.4배."""
    try:
        return min(max(1 + (float(c) - 0.75) * 2, 0.7), 1.4)
    except (TypeError, ValueError):
        return 1.0


REVIEW_RETRY_MIN = 10           # 목표 도달 판단이 실패하면 이만큼 뒤 다시
NEXT_TARGET_MIN, NEXT_TARGET_MAX = 5.0, 60.0   # 계속 들고 갈 때 다음 점검 가격: 지금 가격 위 %
UNCERTAIN_DAYS = 3              # 증권사에 들어갔는데 체결 확인이 안 된 주문: 그 종목은 이 기간 다시 주문하지 않고 계좌에서 확인
GONE_CHECKS = 5                  # 장부엔 있는데 계좌에 없다는 확인이 연달아 이만큼이면 장부에서 뺌 (조회 순간 오류 대비)


class Book:
    def __init__(self, folder: str, usdkrw: float = 1400.0, start_krw: float = START_KRW, frac: float = POS_FRAC,
                 max_pos: int = MAX_POS, trader=None, rules: bool = False, atr_fn=None, account_fn=None, adopt=(),
                 reviewer=None, cash_fn=None, market: str = "us", regime_fn=None, no_buy: str = ""):
        """trader(side, symbol, qty, ref_price) → (체결 수량, 체결가) 또는 None. 없으면 가상 체결.
        rules=True 면 Claude 가 적은 손절·목표 대신 데이터로 정한 규칙(ATR 첫 손절·추적 손절·60거래일·같은 위험 금액)을 쓴다.
        account_fn() → {"holdings": [{symbol, qty, avg, last}], "open": [{symbol, side, qty, price}]} 실계좌 잔고·미체결.
        실계좌에서는 사기 전에 이걸로 '이미 있는지·주문이 걸려 있는지·예산 안인지' 확인하고, 늦게 체결된 것을 장부에 넣는다.
        adopt: 계좌에 이미 있는 종목 중 이 장부가 맡아서 손절·추적 매도할 종목 (사용자가 정함).
        reviewer(sym, pos, last) → TargetCall: 추적 종목이 목표가에 닿으면 AI 가 들고 갈지·절반 팔지·다 팔지 정한다 (없으면 목표는 참고값)."""
        self.dir = folder
        self.frac, self.max_pos, self.trader, self.rules = frac, max_pos, trader, rules
        self.atr_fn = atr_fn or atr_pct
        self.budget_usd = start_krw / usdkrw
        self.account_fn = account_fn or getattr(trader, "account", None)
        self.adopt = [x.strip().upper() for x in adopt if x.strip()]
        self.reviewer = reviewer
        self.market = market            # "us" 또는 "kr" (kr 이면 금액 단위가 원: usdkrw=1 로 만든다)
        self.no_buy = no_buy            # 12/12: 핵심 ETF 전략이 돈 100% → AI 새 매수 안 함 (보유 종목 손절·추적 매도는 계속)
        self.regime_fn = regime_fn      # regime_fn() → {"above": QQQ 가 200일선 위?} — 하락 추세면 AI 매수 금액 절반 (12/12 백테스트)
        self.cash_fn = cash_fn          # cash_fn(sym, price) → 지금 주문 가능한 달러. 있으면 예산 = AI 보유 평가액 + 이 돈 (계좌 현금 전부)
        self.lock = threading.Lock()
        os.makedirs(folder, exist_ok=True)
        try:
            with open(self.p("state.json"), encoding="utf-8") as f:
                self.s = json.load(f)
        except (FileNotFoundError, ValueError):
            self.s = {"start": datetime.now().astimezone().isoformat(), "cash": start_krw / usdkrw, "start_usd": start_krw / usdkrw,
                      "usdkrw": usdkrw, "positions": {}, "orders": [], "bench": None, "last_run": "", "cost_usd": 0.0}

    def p(self, name: str) -> str:
        return os.path.join(self.dir, name)

    def save(self) -> None:
        tmp = self.p("state.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.s, f, ensure_ascii=False)
        os.replace(tmp, self.p("state.json"))

    def log(self, name: str, row: dict) -> None:
        with open(self.p(name), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def equity(self, prices: dict) -> float:
        return self.s["cash"] + sum(x["qty"] * prices.get(s, x["entry"]) for s, x in self.s["positions"].items())

    def context(self) -> str:
        held = ", ".join(self.s["positions"]) or "없음"
        wait = ", ".join(o["symbol"] for o in self.s["orders"]) or "없음"
        now = market_hours.now_et()
        return (f"오늘(미국 동부) {now:%Y-%m-%d %H:%M}. 지금 보유: {held}. 매수 대기: {wait}.\n"
                + market_brief(self.dir, now, market_hours.ET) +
                "위 제목·급등락주에서 먼저 후보를 찾고, 웹 검색은 그 근거를 확인하는 데 쓰세요.")

    def add_picks(self, picks: Picks, usage: dict, now: datetime, quote_fn=chart) -> list[dict]:
        out = []
        for p in picks.picks[:5]:
            sym = p.symbol.upper().strip()
            ok, why, last, hard = check(p, quote_fn, self.market)
            if sym in self.s["positions"] or any(o["symbol"] == sym for o in self.s["orders"]):
                # 가상 기록에만 이미 있는 것 — 실계좌 매수 판단(buy_now)은 시세·확신도로 따로 하므로 last·hard 는 남김
                out.append({**p.model_dump(), "symbol": sym, "ok": False, "why": "가상 기록에 이미 있음", "last": last, "hard": hard})
                continue
            row = {**p.model_dump(), "symbol": sym, "ok": ok, "why": why, "last": last, "hard": hard}
            out.append(row)
            if ok:
                self.s["orders"].append({"symbol": sym, "buy_below": p.buy_below, "stop": p.stop, "target": p.target,
                                         "horizon_days": max(5, min(60, p.horizon_days)), "ts": now.isoformat(),
                                         "expires": (now + timedelta(days=ORDER_DAYS + 1)).isoformat(), "thesis": p.thesis,
                                         "theme": p.theme, "confidence": p.confidence})
        self.s["cost_usd"] = round(self.s.get("cost_usd", 0) + usage.get("usd", 0), 4)
        self.log("picks.jsonl", {"ts": now.isoformat(), "note": picks.market_note, "usage": usage, "picks": out})
        self.save()
        return out

    # ── 실계좌 안전장치 ──────────────────────────────────────────
    def _account(self):
        """실계좌 잔고·미체결. 확인 수단이 없으면 None(가상·시험), 조회 실패면 False(사지 않음)."""
        if not (self.trader and self.account_fn):
            return None
        try:
            a = self.account_fn()
            self.s["acct_snap"] = {"ts": time.time(), "holdings": list(a.get("holdings") or [])}   # 화면용 (국내 잔고)
            return {"hold": {h["symbol"]: h for h in a.get("holdings") or [] if h.get("qty", 0) > 0},
                    "open": list(a.get("open") or [])}
        except Exception as e:
            log.warning("AI 발굴 실계좌: 계좌 조회 실패 %s", e)
            return False

    def _today_sent(self, now: datetime) -> list[dict]:
        tz = market_hours.KST if self.market == "kr" else market_hours.ET
        d = now.astimezone(tz).date().isoformat()
        return [x for x in self.s.get("sent", []) if x["ts"][:10] == d]

    def buy_block(self, sym: str, amount_usd: float, now: datetime, acct, all_in: bool = False) -> tuple[str, bool]:
        """실계좌 매수 전 점검. (막는 이유 또는 '', 그 주문을 아예 버릴지)."""
        if acct is False:
            return "계좌 조회 실패 — 안전을 위해 안 삼", False
        today = self._today_sent(now)
        if any(x["symbol"] == sym for x in today):
            return "오늘 이미 주문한 종목", True
        hold = (self.s.get("hold_off") or {}).get(sym)
        if hold and now < datetime.fromisoformat(hold):
            return "체결 확인 안 된 주문이 있어 계좌 확인 중", True
        if acct:
            if sym in acct["hold"]:
                return "이미 계좌에 있는 종목", True
            if any(o["symbol"] == sym for o in acct["open"]):
                return "미체결 주문이 걸려 있는 종목", True
        if len(today) >= DAILY_ORDERS and not all_in:  # 12/10: 보유 종목 수 한도는 없앴지만(사용자), 하루 주문 횟수 안전 한도는 따로 둠
            return f"오늘 주문 {len(today)}번 — 하루 한도", False
        if self.cash_fn:
            return "", False                                  # 계좌 현금 전부 모드: 예산 한도는 증권사 주문 가능 금액으로 (매수 직전 확인)
        if sum(x["qty"] * x["px"] for x in today) + amount_usd > self.budget_usd * 1.05:
            return "오늘 주문 금액 한도", False
        prices = self.s.get("prices", {})
        expo = sum(p["qty"] * prices.get(s_, p["entry"]) for s_, p in self.s["positions"].items())
        if acct:
            expo += sum(o["qty"] * o["price"] for o in acct["open"] if o["side"] == "buy")
        if expo + amount_usd > self.budget_usd * 1.05:
            return "AI 예산을 다 씀", False
        return "", False

    def _adopt(self, sym: str, qty: int, h: dict, now: datetime, why: str, info: dict | None = None) -> None:
        """계좌에 있는 종목을 장부에 넣어 손절·추적 매도로 관리한다. 손절선은 지금 가격 기준 규칙으로."""
        last = h.get("last") or h.get("avg")
        entry = h.get("avg") or last
        if not last or not entry:
            return
        pl = rule_plan(last, self.atr_fn(sym))
        info = info or {}
        self.s["positions"][sym] = {"qty": qty, "entry": entry, "stop": pl["stop"], "stop0": pl["stop"], "atr": pl["atr"],
                                    "high": max(entry, last), "plan": "trail",
                                    "target": info.get("target") or round(last * (1 + 2 * pl["stop_pct"]), 4),
                                    "ts": now.isoformat(), "until": (now + timedelta(days=hold_days(sym))).isoformat(),
                                    "thesis": info.get("thesis", ""), "theme": info.get("theme", ""), "adopted": why}
        self.s["cash"] -= qty * entry
        self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "buy", "symbol": sym, "qty": qty, "price": entry, "note": why})

    def _review(self, sym: str, pos: dict, last: float, now: datetime):
        """목표가 도달 점검. 반환: (매도 이유, 가격) 이면 전량 매도, (None, None) 이면 계속 보유(절반 매도는 여기서 처리)."""
        if pos.get("review_after") and now < datetime.fromisoformat(pos["review_after"]):
            return None, None
        try:
            call = self.reviewer(sym, pos, last)
        except Exception as ex:                                   # 판단 실패 → 10분 뒤 다시 (그동안은 추적 손절이 지킴)
            pos["review_after"] = (now + timedelta(minutes=REVIEW_RETRY_MIN)).isoformat()
            self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "review_fail", "symbol": sym, "err": str(ex)[:120]})
            return None, None
        pos.pop("review_after", None)
        old_t = pos["target"]
        pct = min(max(call.next_target_pct, NEXT_TARGET_MIN), NEXT_TARGET_MAX)
        pos["target"] = round(last * (1 + pct / 100), 4)           # 다음 점검 가격
        action = call.action
        if action == "sell_half" and pos["qty"] < 2:
            action = "hold"                                       # 1주는 반으로 못 나눔 → 들고 가고 손절선만 올림
        rec = {"ts": now.isoformat(), "kind": "review", "symbol": sym, "price": last, "target": old_t, "action": action,
               "reason": call.reason, "next_target": pos["target"]}
        pos["reviews"] = (pos.get("reviews", []) + [{k: rec[k] for k in ("ts", "price", "action", "reason", "next_target")}])[-5:]
        self.log("trades.jsonl", rec)
        why, px = self._act(sym, pos, last, now, action, "목표 도달 · AI 판단")
        if why is False:
            pos["target"] = old_t                                 # 주문이 안 들어감 → 다음 확인 때 다시 판단
            pos["review_after"] = (now + timedelta(minutes=REVIEW_RETRY_MIN)).isoformat()
            return None, None
        if why:
            return why, px
        pos["stop"] = round(max(pos["stop"], pos["entry"]), 4)    # 목표까지 왔으면 최소한 본전은 지키게
        return None, None

    def _act(self, sym: str, pos: dict, last: float, now: datetime, action: str, label: str):
        """AI 판단 실행. sell_all → (이유, 가격) 돌려주면 호출부가 전량 매도. sell_half → 여기서 절반 매도.
        반환 (None, None)=보유(또는 절반 매도 끝), (False, None)=절반 매도 주문 실패."""
        if action == "sell_half" and pos["qty"] < 2:
            action = "sell_all" if label.startswith("[") else "hold"   # 속보 악재·장전 점검은 1주면 다 팖
        if action == "sell_all":
            return f"{label} 전량 매도", last
        if action == "sell_half":
            q = pos["qty"] // 2
            got = self.trader("sell", sym, q, last) if self.trader else (q, last)
            if not got or got[0] < 1:
                return False, None
            q_, px = got
            pos["qty"] -= q_; self.s["cash"] += q_ * px
            self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "sell_part", "symbol": sym, "qty": q_, "price": px,
                                      "pnl_pct": round((px / pos["entry"] - 1) * 100, 2), "why": f"{label} 절반 매도",
                                      "entry": pos["entry"], "entry_ts": pos.get("ts")})
        return None, None

    def reconcile(self, acct, now: datetime) -> None:
        """실계좌와 장부 맞추기: 늦게 체결된 주문·넘겨받을 종목은 장부에 넣고, 계좌에서 사라진 종목은 뺀다."""
        if not acct:
            return
        hold = acct["hold"]
        for x in self.s.get("sent", []):
            if x.get("res") != "uncertain":
                continue
            sym, h = x["symbol"], hold.get(x["symbol"])
            if sym not in self.s["positions"] and h:
                self._adopt(sym, h["qty"], h, now, "늦게 체결된 것 확인", x)
                x["res"] = "late_fill"
            elif not h and not any(o["symbol"] == sym for o in acct["open"]) and \
                    now >= datetime.fromisoformat(self.s.get("hold_off", {}).get(sym, now.isoformat())):
                x["res"] = "none"
        for sym in self.adopt:
            if sym in self.s["positions"] or sym in self.s.get("adopted", []):
                continue
            if hold.get(sym):
                self._adopt(sym, hold[sym]["qty"], hold[sym], now, "넘겨받음")
                self.s.setdefault("adopted", []).append(sym)
        for sym, pos in list(self.s["positions"].items()):
            q = (hold.get(sym) or {}).get("qty", 0)
            if q >= pos["qty"]:
                pos.pop("missing", None)
            elif q > 0:
                self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "sell_part", "symbol": sym, "qty": pos["qty"] - q,
                                          "price": hold[sym].get("last") or pos["entry"], "note": "계좌 수량에 맞춤",
                                          "entry": pos["entry"], "entry_ts": pos.get("ts")})
                self.s["cash"] += (pos["qty"] - q) * (hold[sym].get("last") or pos["entry"])
                pos["qty"] = q
            else:
                pos["missing"] = pos.get("missing", 0) + 1
                if pos["missing"] >= GONE_CHECKS:
                    px = self.s.get("prices", {}).get(sym, pos["entry"])
                    self.s["cash"] += pos["qty"] * px
                    self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "sell", "symbol": sym, "qty": pos["qty"], "price": px,
                                              "pnl_pct": round((px / pos["entry"] - 1) * 100, 2), "why": "계좌에 없음",
                                              "entry": pos["entry"], "entry_ts": pos["ts"]})
                    del self.s["positions"][sym]

    def step(self, now: datetime, quote_fn=chart, ext: bool = False) -> None:
        """대기 주문 체결·만료, 보유 종목 손절·목표·기간 만료. 최근 5분봉 고가·저가로 판단.
        ext=True (프리·애프터장, 12/9 사용자 '뭐든 다 바로 사'): 사기와 장전 점검·속보 악재 매도만 한다.
        손절·추적·목표·기간 매도는 거래가 얇은 시간외 가격에 잘못 걸리지 않게 정규장에서만."""
        acct = None
        if self.trader and self.account_fn and (self.s["positions"] or self.s["orders"] or self.adopt
                                                or any(x.get("res") == "uncertain" for x in self.s.get("sent", []))):
            acct = self._account()
            self.reconcile(acct, now)
        gone = [o for o in self.s["orders"] if datetime.fromisoformat(o["expires"]) <= now]
        for o in gone:                                    # 기한 지난 주문은 사기 전에 먼저 지움 (주말 넘긴 속보 주문을 월요일에 사지 않게)
            self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "expire", "symbol": o["symbol"]})
        self.s["orders"] = [o for o in self.s["orders"] if o not in gone]
        for o in self.s["orders"]:                        # 12/11: 한도를 올렸는데 지난 '한도' 표시가 남아 있던 것 지움
            if str(o.get("err") or "").startswith("보유 종목 수가 한도") and len(self.s["positions"]) < self.max_pos:
                o.pop("err", None)
        syms = {o["symbol"] for o in self.s["orders"]} | set(self.s["positions"])
        if self.s.get("bench") is None:
            d = quote_fn("QQQ", "1d", "5m")
            if d and d["bars"]:
                self.s["bench"] = {"QQQ": d["bars"][-1][4], "ts": now.isoformat()}
        since = self.s.get("checked", 0)
        prices = {}
        for sym in syms:
            d = quote_fn(sym, "5d", "5m")
            if not d or not d["bars"]:
                continue
            new = [b for b in d["bars"] if b[0] > since] or d["bars"][-1:]
            lo, hi, last = min(b[3] for b in new), max(b[2] for b in new), new[-1][4]
            prices[sym] = last
            pos = self.s["positions"].get(sym)
            if pos:
                why, px = None, None
                trail = pos.get("plan") == "trail"
                if ext:
                    pass                                      # 시간외: 손절·목표·기간은 정규장 가격으로만 판단
                elif lo <= pos["stop"]:
                    why, px = ("추적 매도" if trail and pos["stop"] > pos["entry"] else "손절"), min(pos["stop"], new[0][1])
                elif not trail and hi >= pos["target"]: why, px = "목표 도달", pos["target"]
                elif now >= datetime.fromisoformat(pos["until"]): why, px = "보유 기간 끝", last
                if trail and not why and not ext:                         # 최고 종가에서 4×ATR 아래로 손절선을 끌어올림 (내리지는 않음)
                    pos["high"] = max(pos.get("high", pos["entry"]), max(b[4] for b in new))
                    pos["stop"] = round(max(pos["stop"], pos["high"] - RULE_K * pos["atr"]), 4)
                selling = bool(self.trader and acct and any(o["symbol"] == sym and o["side"] == "sell" for o in acct["open"]))
                if trail and not why and not ext and not selling and self.reviewer and pos.get("target") and hi >= pos["target"]:
                    why, px = self._review(sym, pos, last, now)    # 목표 도달 → AI 가 들고 갈지·절반·전부 매도 판단
                pt = pos.get("plan_today") or {}
                tz_ = market_hours.KST if self.market == "kr" else market_hours.ET
                today_ = now.astimezone(tz_).date()
                if pt.get("regular_only"):                    # 12/12: 속보 악재 매도는 정규장에서만 (시간외 헐값 매도 손실), 표시 뒤 3일 안
                    try:
                        day_ok = not ext and 0 <= (today_ - datetime.fromisoformat(pt["day"]).date()).days <= 3
                    except (KeyError, ValueError):
                        day_ok = False
                else:
                    day_ok = pt.get("day") == today_.isoformat()
                if (not why and not selling and day_ok and not pt.get("done")
                        and pt.get("action") in ("sell_all", "sell_half")):
                    w_, p_ = self._act(sym, pos, last, now, pt["action"], pt.get("label") or "[장전 점검]")
                    if w_:
                        why, px = w_, p_                      # 전량 매도 (아래에서 실행)
                    elif w_ is None:
                        pt["done"] = True                     # 절반 매도 끝
                if why and selling:
                    why = None                                # 이미 매도 주문이 걸려 있음 → 겹쳐 내지 않음
                if why and self.trader:                       # 실계좌: 실제로 팔고 체결가로 기록 (안 팔리면 다음에 다시)
                    got = self.trader("sell", sym, pos["qty"], last)
                    if not got:
                        why = None
                    else:
                        q_, px = got
                        if q_ < pos["qty"]:
                            pos["qty"] -= q_; self.s["cash"] += q_ * px
                            self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "sell_part", "symbol": sym, "qty": q_, "price": px,
                                                                     "why": f"{why} (일부 체결)", "entry": pos["entry"], "entry_ts": pos.get("ts")})
                            why = None
                if why:
                    self.s["cash"] += pos["qty"] * px
                    pnl = (px / pos["entry"] - 1) * 100
                    self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "sell", "symbol": sym, "qty": pos["qty"], "price": px,
                                              "pnl_pct": round(pnl, 2), "why": why, "entry": pos["entry"], "entry_ts": pos["ts"],
                                              "thesis": (pos.get("thesis") or "")[:100], "conf": pos.get("confidence")})   # 12/24: 자기 점검용
                    del self.s["positions"][sym]
            for o in [o for o in self.s["orders"] if o["symbol"] == sym]:
                full = FULL_MSG.format(n=len(self.s["positions"]), m=self.max_pos)
                if o.get("err", "").startswith("보유 종목 수가 한도") and (len(self.s["positions"]) < self.max_pos or o["err"] != full):
                    o.pop("err", None)                        # 자리가 났거나 숫자가 바뀜
                if lo <= o["buy_below"] and len(self.s["positions"]) >= self.max_pos and sym not in self.s["positions"]:
                    if o.get("err") != full:                  # 12/10: 살 구간인데 한도가 차서 조용히 안 사던 것 → 이유를 남김
                        self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "block", "symbol": sym, "why": full})
                    o["err"] = full
                    continue
                if self.no_buy and self.trader:
                    o["err"] = self.no_buy
                    continue
                if lo <= o["buy_below"] and len(self.s["positions"]) < self.max_pos and sym not in self.s["positions"]:
                    eq = self.equity(prices)
                    entry = o["buy_below"]
                    plan = rule_plan(last, self.atr_fn(sym)) if self.rules else None
                    mult = plan["size_mult"] * conf_mult(o.get("confidence")) if plan else 1.0
                    if self.regime_fn:                        # 12/12: QQQ 200일선 아래에서 산 급등주는 평균 +2.1% (위에서는 +5.1%) → 절반만
                        try:
                            rg = self.regime_fn()
                        except Exception:
                            rg = None
                        if rg and not rg.get("above", True):
                            mult *= DOWN_MULT
                    if self.trader:                           # 12/24: 자기 점검 — 이 방식(장전 추천·속보)이 최근 확실히 나쁘면 0.5배, 좋으면 1.25배
                        mult *= adapt.mult(self.market, o.get("thesis"))
                    amount = min(eq * self.frac * mult, self.s["cash"], self.budget_usd * MAX_ONE_FRAC if self.trader else 1e18)
                    if o.get("all_in"):
                        amount = max(min(self.s["cash"], self.budget_usd if self.trader else 1e18), 0) * o.get("cash_frac", 1.0)
                    if self.trader and self.cash_fn:          # 계좌 현금 전부 모드: 장부 예산 대신 지금 주문 가능한 돈으로
                        if last > entry * 1.01 or time.time() - o.get("tried", 0) < 240:
                            continue
                        try:
                            power = self.cash_fn(sym, last)
                        except Exception as ex:
                            power, o["err"] = None, f"주문 가능 금액 조회 실패: {ex}"[:120]
                        if not power or power <= 0:
                            raw, fr = getattr(self.cash_fn, "raw", None), getattr(self.cash_fn, "frac", 0.0)
                            why = (f"AI 몫 {(1 - fr) * 100:.0f}% 다 씀 · 남은 달러는 핵심 ETF 몫" if raw and raw > 0 and fr > 0
                                   else "주문 가능한 돈 없음")    # 12/14 사용자: '돈 없음'이 무슨 말인지 헷갈림 → 둘을 구분
                            if not o.get("err"):
                                self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "block", "symbol": sym, "why": why})
                            if o.get("err") in (None, "", "주문 가능한 돈 없음") or str(o.get("err", "")).startswith("AI 몫"):
                                o["err"] = why
                            o["tried"] = time.time()
                            continue
                        if o.get("err") == "주문 가능한 돈 없음" or str(o.get("err", "")).startswith(("주문 가능 금액 조회 실패", "AI 몫")):
                            o.pop("err", None)                # 돈이 생겼으면 화면의 '돈 없음' 표시를 지움
                        cap = sum(p_["qty"] * prices.get(s_, self.s.get("prices", {}).get(s_, p_["entry"]))
                                  for s_, p_ in self.s["positions"].items()) + power
                        amount = min(cap * self.frac * mult, cap * MAX_ONE_FRAC, power * CASH_USE)
                        if o.get("all_in"):                   # FOMC: 주문 가능한 돈 × cash_frac (12/12: 절반)
                            amount = power * CASH_USE * o.get("cash_frac", 1.0)
                    qty = int(amount / entry)
                    if qty >= 1 and self.trader:              # 실계좌: 지금가 근처 지정가로 실제 매수 (저점 아래로 내려온 뒤라 지금가 ≤ 대략 저점)
                        if last > entry * 1.01:
                            continue                          # 이미 저점 위로 반등 → 다음 기회까지 대기 주문 유지
                        if time.time() - o.get("tried", 0) < 240:
                            continue                          # 실패 뒤 다시 시도는 4분 간격
                        want = int(amount / last)
                        if acct is None and self.account_fn:
                            acct = self._account()
                        block, drop = self.buy_block(sym, want * last, now, acct, bool(o.get("all_in")))
                        if block:
                            if o.get("err") != block:             # 같은 이유는 한 번만 기록
                                self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "block", "symbol": sym, "why": block})
                            o["err"] = block
                            if drop:
                                self.s["orders"].remove(o)
                                self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "skip", "symbol": sym, "why": block})
                            continue
                        o["tried"] = time.time()
                        rec = {"ts": now.astimezone(market_hours.KST if self.market == "kr" else market_hours.ET).isoformat(), "symbol": sym, "qty": want, "px": last,
                               "target": o.get("target"), "thesis": o.get("thesis", ""), "theme": o.get("theme", "")}
                        self.s.setdefault("sent", []).append(rec)
                        self.save()                           # 주문 보내기 전에 기록 (도중에 꺼져도 다시 안 보냄)
                        got = self.trader("buy", sym, want, last)
                        qty, entry = got if got else (0, entry)
                        if not qty:
                            o["err"] = getattr(self.trader, "last_error", "") or "주문 실패"
                            self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "fail", "symbol": sym, "qty": want, "why": o["err"]})
                            if getattr(self.trader, "sent", True):   # 증권사에 들어갔는데 체결 확인 안 됨 → 다시 주문하지 않음
                                rec["res"] = "uncertain"
                                self.s.setdefault("hold_off", {})[sym] = (now + timedelta(days=UNCERTAIN_DAYS)).isoformat()
                                self.s["orders"].remove(o)
                                self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "uncertain", "symbol": sym, "qty": want,
                                                          "why": o["err"]})
                            else:                             # 증권사가 거절(주문 없음) → 기록 지우고 4분 뒤 다시, 세 번이면 포기
                                self.s["sent"].remove(rec)
                                o["fails"] = o.get("fails", 0) + 1
                                if o["fails"] >= 3:
                                    self.s["orders"].remove(o)
                                    self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "give_up", "symbol": sym})
                            continue
                        rec["res"] = "filled"
                    if qty < 1 and self.trader:              # 12/11: 1주 값도 안 되는 돈이라 조용히 지워지던 것 → 이유 기록
                        self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "skip", "symbol": sym,
                                                  "why": f"쓸 수 있는 돈 {amount:,.0f}이 1주 값보다 적음"})
                    if qty >= 1:
                        self.s["cash"] -= qty * entry
                        pos = {"qty": qty, "entry": entry, "stop": o["stop"], "target": o["target"],
                               "ts": now.isoformat(), "until": (now + timedelta(days=o["horizon_days"])).isoformat(),
                               "thesis": o["thesis"], "theme": o["theme"], "confidence": o.get("confidence")}
                        if plan:                              # 실제 산 값으로 다시 계산
                            pl = rule_plan(entry, plan["atr"] / last if last else None)
                            pos.update(plan="trail", stop=pl["stop"], stop0=pl["stop"], atr=pl["atr"], high=entry,
                                       until=(now + timedelta(days=hold_days(sym))).isoformat())
                        self.s["positions"][sym] = pos
                        self.log("trades.jsonl", {"ts": now.isoformat(), "kind": "buy", "symbol": sym, "qty": qty, "price": entry})
                    self.s["orders"].remove(o)
        self.s["orders"] = [o for o in self.s["orders"] if datetime.fromisoformat(o["expires"]) > now]
        self.s["checked"] = time.time()
        self.s["prices"] = {**self.s.get("prices", {}), **prices}
        self.save()

    def summary(self, quote_fn=chart) -> dict:
        prices = self.s.get("prices", {})
        eq = self.equity(prices)
        trades = []
        try:
            with open(self.p("trades.jsonl"), encoding="utf-8") as f:
                trades = [json.loads(x) for x in f if x.strip()]
        except FileNotFoundError:
            pass
        sells = [t for t in trades if t["kind"] == "sell"]
        bench = None
        if self.s.get("bench"):
            d = quote_fn("QQQ", "1d", "5m")
            if d and d["bars"]:
                bench = (d["bars"][-1][4] / self.s["bench"]["QQQ"] - 1) * 100
        return {"equity_usd": eq, "ret_pct": (eq / self.s["start_usd"] - 1) * 100, "bench_pct": bench,
                "krw": eq * self.s["usdkrw"], "wins": sum(t["pnl_pct"] > 0 for t in sells), "n": len(sells),
                "positions": self.s["positions"], "orders": self.s["orders"], "sells": sells[-10:][::-1],
                "cost_usd": self.s.get("cost_usd", 0.0), "start": self.s["start"], "prices": prices}

    def last_picks(self, n: int = 3) -> list[dict]:
        try:
            with open(self.p("picks.jsonl"), encoding="utf-8") as f:
                rows = [json.loads(x) for x in f if x.strip()]
        except FileNotFoundError:
            return []
        return rows[-n:][::-1]


YAHOO_EXCH = {"NMS": "NAS", "NGM": "NAS", "NCM": "NAS", "NAS": "NAS", "NYQ": "NYS", "NYS": "NYS",
              "ASE": "AMS", "PCX": "AMS", "AMX": "AMS", "BATS": "AMS"}


def exch_code(sym: str, quote_fn=chart) -> str | None:
    """Yahoo 거래소 이름 → 한국투자증권 시세 코드(NAS/NYS/AMS). 모르면 None(주문 안 함)."""
    d = quote_fn(sym, "1d", "1d")
    return YAHOO_EXCH.get(((d or {}).get("meta") or {}).get("exchangeName", "")) if d else None


def kis_trader(broker, quote_fn=chart):
    """한국투자증권 실주문 함수. 종목의 거래소를 Yahoo 에서 알아내 주문 코드표에 넣고 사고판다."""
    from .brokers import kis

    def trade(side: str, sym: str, qty: int, ref: float):
        trade.last_error, trade.sent = "", False
        broker.order_state = ""
        if qty < 1:
            trade.last_error = "수량 0 (예산·주가 확인)"
            return None
        if sym not in kis.EXCD_QUOTE:
            code = exch_code(sym, quote_fn)
            if not code:
                log.warning("AI 발굴 실매매: %s 거래소를 몰라 주문 안 함", sym)
                trade.last_error = "거래소를 몰라 주문 안 함"
                return None
            kis.EXCD_QUOTE[sym] = code
        try:
            if side == "buy":                         # 늦지 않게: 매도호가에 바로 체결되는 지정가 (사실상 시장가)
                f = broker.buy_now(sym, qty, ref) if hasattr(broker, "buy_now") else broker.buy(sym, qty, ref)
            else:
                f = broker.sell(sym, qty, ref)
        except Exception as e:
            log.warning("AI 발굴 실매매 %s %s 실패: %s", side, sym, e)
            trade.last_error = f"{type(e).__name__}: {e}"[:120]
            trade.sent = getattr(broker, "order_state", "sending") in ("sending", "sent")
            return None
        trade.sent = getattr(broker, "order_state", "sent") in ("sending", "sent")
        if not f:
            trade.last_error = "체결 확인 안 됨 — 같은 종목은 다시 주문하지 않고 계좌에서 확인"
        return (f.qty, f.price) if f else None

    def account():
        return {"holdings": broker.holdings(), "open": broker.open_orders()}
    trade.last_error, trade.sent, trade.account = "", False, account
    return trade


def mirror(paper: Book, live: Book, since: int) -> None:
    """가상 장부에 새로 걸린 대기 주문을 실계좌 장부에도 건다 (같은 종목이 이미 있으면 건너뜀)."""
    for o in paper.s["orders"][since:]:
        if o["symbol"] not in live.s["positions"] and all(x["symbol"] != o["symbol"] for x in live.s["orders"]):
            live.s["orders"].append(dict(o))
    live.save()


def buy_now(rows: list[dict], live: Book, now: datetime, n: int = BUY_PER_RUN, min_conf: float = MIN_CONF) -> list[str]:
    """이번 회차 추천 중 확신도 높은 순으로 최대 n 개를 '지금 가격 근처'(추천 때 가격 +1% 이하)에 바로 사도록 실계좌 장부에 건다.
    저점을 기다리지 않는다 (좋은 추천일수록 저점을 안 주고 올라가 실제로는 하나도 못 샀음). 다음 회차까지 안 사지면 취소.
    12/24: 나쁜 공시(국내 유상증자·CB 90일, 미국 직전 실적 SUE ≤ -2) 종목은 빼고 (filings.py)."""
    rows = filings.guard(rows, now)
    fixed = []
    for r in rows:                                    # AI 가 가격을 잘못 알았으면(손절<지금<목표 아님) 실제 가격 기준 규칙으로 다시 잡음
        if r.get("last") and not r.get("hard") and not (r["stop"] < r["last"] < r["target"]):
            sp = rule_plan(r["last"], None)["stop_pct"]
            r = {**r, "stop": round(r["last"] * (1 - sp), 4), "target": round(r["last"] * (1 + 2 * sp), 4), "repriced": True}
        fixed.append(r)
    cands = [r for r in fixed if r.get("last") and not r.get("hard") and r["confidence"] >= min_conf
             and r["stop"] < r["last"] < r["target"]]
    cands.sort(key=lambda r: -r["confidence"])
    picked = []
    if getattr(live, "no_buy", ""):
        return picked                                 # 핵심 ETF 전략이 돈 100%
    for r in cands:
        sym = r["symbol"]
        if len(picked) >= n:
            break
        if sym in live.s["positions"] or any(o["symbol"] == sym for o in live.s["orders"]):
            continue
        live.s["orders"].append({"symbol": sym, "buy_below": round(r["last"] * 1.03, 4), "stop": r["stop"], "target": r["target"],
                                 "horizon_days": max(5, min(60, r["horizon_days"])), "ts": now.isoformat(),
                                 "expires": (now + timedelta(hours=20)).isoformat(), "thesis": r["thesis"],
                                 "theme": r["theme"], "confidence": r["confidence"], "now": True})
        live.log("trades.jsonl", {"ts": now.isoformat(), "kind": "queue", "symbol": sym, "confidence": r["confidence"],
                                  "why": (r.get("thesis") or "")[:100]})
        picked.append(sym)
    live.save()
    return picked


HARD_WHY = (("시세 없음", "nodata"), ("< $2", "price"), ("거래대금", "liquidity"))


def seed_from_recent(folder: str, live: Book, now: datetime, quote_fn=chart, n: int = BUY_PER_RUN, max_age_h: float = 36,
                     require_empty: bool = True) -> list[str]:
    """실계좌 장부에 보유도 주문도 없으면, 최근 추천(36시간 안) 중 확신도 높은 것을 '지금 가격'으로 바로 사도록 건다.
    추천 뒤 가격이 움직였으므로 지금 가격으로 다시 확인한다 (손절 < 지금 < 목표 일 때만)."""
    if require_empty and (live.s["positions"] or live.s["orders"]):
        return []
    rows = []
    try:
        with open(os.path.join(folder, "picks.jsonl"), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if r.get("error") or (now - datetime.fromisoformat(r["ts"])).total_seconds() > max_age_h * 3600:
                    continue
                rows += [{**p, "ts": r["ts"]} for p in r.get("picks") or []]
    except FileNotFoundError:
        return []
    best: dict[str, dict] = {}
    for p in rows:                                    # 같은 종목은 가장 최근 추천만
        best[p["symbol"]] = p
    fresh = []
    for p in sorted(best.values(), key=lambda x: -x.get("confidence", 0)):
        if len(fresh) >= n * 2:
            break
        hard = p.get("hard")
        if hard is None:                              # 예전 기록: 사유 글로 판단
            hard = next((k for w, k in HARD_WHY if w in (p.get("why") or "")), "")
        if hard or p.get("confidence", 0) < MIN_CONF:
            continue
        d = quote_fn(p["symbol"], "5d", "5m")
        if not d or not d["bars"]:
            continue
        fresh.append({**p, "last": d["bars"][-1][4], "hard": ""})
    return buy_now(spike_guard(fresh, quote_fn), live, now, n)


def force_one(folder: str, live: Book, now: datetime, quote_fn=chart) -> list[str]:
    """'아무거나 1개': 지금까지 추천 중 가장 최근 것부터, 시세가 있고 $2 이상이면 지금 가격으로 산다.
    손절·목표가 지금 가격과 안 맞으면 지금 가격 기준 -10% / +15% 로 다시 잡는다."""
    rows = []
    try:
        with open(os.path.join(folder, "picks.jsonl"), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                rows += [{**p, "ts": r["ts"]} for p in r.get("picks") or []]
    except FileNotFoundError:
        return []
    held = set(live.s["positions"]) | {o["symbol"] for o in live.s["orders"]}
    for p in reversed(rows):
        if p["symbol"] in held:
            continue
        d = quote_fn(p["symbol"], "5d", "5m")
        if not d or not d["bars"] or d["bars"][-1][4] < 2:
            continue
        last = d["bars"][-1][4]
        stop, tgt = p.get("stop") or 0, p.get("target") or 0
        if not (stop < last < tgt):
            stop, tgt = round(last * 0.90, 2), round(last * 1.15, 2)
        got = buy_now([{**p, "last": last, "hard": "", "stop": stop, "target": tgt, "confidence": max(p.get("confidence", 0), 1.0)}],
                      live, now, n=1, min_conf=0)
        if got:
            return got
    return []


def next_run_kst(now_et: datetime) -> datetime | None:
    """다음 단기 추천 회차 (한국시간)."""
    for k in range(0, 8):
        d = (now_et + timedelta(days=k)).date()
        if not market_hours.trading_day(d):
            continue
        for h, m in RUN_AT_ET:
            t = datetime.combine(d, datetime.min.time(), market_hours.ET).replace(hour=h, minute=m)
            if t > now_et:
                return t.astimezone(market_hours.KST)
    return None


def ext_quote(quote_fn=chart):
    """시간외 포함 시세 (프리·애프터장에 지금 가격으로 사려고)."""
    return lambda sym, rng="5d", interval="5m", prepost=True: quote_fn(sym, rng, interval, prepost=True)


def live_step(live: "Book", now: datetime, quote_fn=chart) -> None:
    """실계좌 한 번 점검: 정규장은 전부, 프리·애프터장은 사기·장전 점검·속보 매도만 (시간외 가격으로)."""
    sess = tradable(now)
    if sess == "regular":
        live.step(now, quote_fn)                      # 정규장 시세로 (시간외 봉이 섞이면 새벽 급락에 손절이 잘못 걸림)
    elif sess in ("pre", "post"):
        live.step(now, ext_quote(quote_fn), ext=True)


def tradable(now_et: datetime) -> str:
    """지금 사고팔 수 있는 세션: 'pre' · 'regular' · 'post' 또는 ''. 주간거래(한국 낮)는 거래가 얇고 종목 지원이 불확실해 뺀다."""
    d = now_et.date()
    if not market_hours.trading_day(d):
        return ""
    t = now_et.time()
    if market_hours.OPEN <= t < market_hours.close_time(d):
        return "regular"
    if datetime.strptime("04:00", "%H:%M").time() <= t < market_hours.OPEN:
        return "pre"
    if market_hours.close_time(d) <= t < market_hours.post_close_time(d):
        return "post"
    return ""


def due(now_et: datetime, last_run: str) -> str:
    """지금 돌릴 회차 이름(예: 2026-11-30 08:45) 또는 빈 문자열. 휴장일·주말 제외, 회차마다 한 번."""
    if not market_hours.trading_day(now_et.date()):
        return ""
    for h, m in RUN_AT_ET:
        t = now_et.replace(hour=h, minute=m, second=0, microsecond=0)
        key = f"{t:%Y-%m-%d %H:%M}"
        # 12/9: 서버 재시작(자동 업데이트)으로 장전 판단이 죽었는데 다시 안 돌았음 → 정규장 끝날 때까지는 따라잡아 돌린다
        if t <= now_et < datetime.combine(now_et.date(), market_hours.close_time(now_et.date()), now_et.tzinfo) and key > last_run:
            return key
    return ""


RUN_TRIES = 3


def run_left(folder: str, last_run: str, now: datetime, tz) -> str:
    """last_run 회차가 오늘 것인데 결과(picks.jsonl 의 장전 판단 기록)가 없으면 '' (도중에 꺼진 회차 → 다시 돌게)."""
    if not last_run or last_run[:10] != now.astimezone(tz).date().isoformat():
        return last_run
    t0 = datetime.strptime(last_run, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    try:
        with open(os.path.join(folder, "picks.jsonl"), encoding="utf-8") as f:
            for line in f.readlines()[-200:]:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not str(r.get("note", "")).startswith("[속보]") and datetime.fromisoformat(r["ts"]) >= t0:
                    return last_run
    except FileNotFoundError:
        pass
    return ""


def claim_run(s: dict, key: str) -> bool:
    """회차를 시작해도 되는지 (도중에 서버가 꺼지면 다음에 다시, 같은 회차는 최대 RUN_TRIES 번까지). 시작 표시를 남긴다.
    끝난 회차는 finish_run 으로 last_run 에 적는다 — 전에는 시작할 때 적어서, 도중에 꺼지면 그날 판단이 아예 없었다."""
    if not key:
        return False
    tr = s.get("run_try") or {}
    n = tr.get("n", 0) if tr.get("key") == key else 0
    if n >= RUN_TRIES:
        return False
    s["run_try"] = {"key": key, "n": n + 1, "ts": time.time()}
    return True


# ── 장기 추천: 1~5년 뒤 대장주가 될 만한 종목 (하루 한 번, 추천만, 1·3·6·12개월 성적 기록) ──
LONG_AT_ET = (12, 30)
LONG_HORIZONS = {"1개월": 21, "3개월": 63, "6개월": 126, "1년": 252}

LONG_SYSTEM = """\
당신은 1~5년 뒤 자기 분야의 대장주가 될 만한 미국 상장 기업을 찾는 장기 투자 리서치 담당입니다.
웹 검색으로 최근 실적·공시·계약·기술 발전을 확인하고, 아래 조건으로 후보를 0~3개 고르세요.

찾는 방향:
- 지금은 시가총액이 작거나 중간(대략 5천억 원~30조 원)이지만, 커지는 시장에서 앞서가는 기업
  (예: 뇌-컴퓨터 인터페이스, AI 인프라·전력·냉각, 우주 발사·위성, 양자컴퓨팅, 소형원전, 로봇·자율주행, 바이오 플랫폼, 사이버보안)
- 비상장 선두 기업(뉴럴링크·앤트로픽·오픈AI·스페이스X 등)이 커질 때 같이 커질 상장 기업
- 매출이 실제로 빠르게 늘고 있거나(근거 수치), 기술·계약·규제 승인 같은 확인 가능한 우위가 있을 것
- 이미 거대한 기업(엔비디아·애플·마이크로소프트 등), 레버리지 ETF, 장외(OTC), 주가 2달러 미만은 제외

규칙:
- 미국 거래소 상장 티커만. 이미 추천한 종목(목록 제공)은 새 근거가 크지 않으면 다시 고르지 말 것
- 왜 '대장주'가 될 수 있는지(경쟁 우위), 앞으로의 계기, 가장 큰 위험, 어떤 일이 생기면 생각을 접을지 적을 것
- 분할로 모아갈 가격대(buy_zone_low~buy_zone_high, 달러)를 지금 가격 근처로 현실적으로
- 확실한 후보가 없으면 빈 목록. 모든 설명은 한국어"""


class LongPick(BaseModel):
    symbol: str = Field(description="미국 상장 티커")
    name: str = Field(description="회사 이름")
    theme: str = Field(description="분야 (한국어 짧게)")
    thesis: str = Field(description="왜 앞으로 대장주가 될 수 있나, 한국어 2~3문장, 근거 수치·뉴스 포함")
    moat: str = Field(description="경쟁 우위 한 문장")
    catalysts: str = Field(description="앞으로 1~2년 계기 한 문장")
    risks: str = Field(description="가장 큰 위험 한 문장")
    invalidation: str = Field(description="이런 일이 생기면 생각을 접음 한 문장")
    buy_zone_low: float = Field(description="모아갈 가격대 아래 (달러)")
    buy_zone_high: float = Field(description="모아갈 가격대 위 (달러)")
    horizon_years: float = Field(description="보는 기간(년) 1~5")
    confidence: float = Field(description="확신도 0~1")


class LongPicks(BaseModel):
    note: str = Field(description="오늘 장기 관점 한 줄 (한국어)")
    picks: list[LongPick] = Field(description="후보 0~3개")


def long_context(folder: str) -> str:
    prev = []
    try:
        with open(os.path.join(folder, "long_picks.jsonl"), encoding="utf-8") as f:
            for ln in f:
                try:
                    prev += [p["symbol"] for p in json.loads(ln).get("picks") or []]
                except ValueError:
                    continue
    except FileNotFoundError:
        pass
    seen = ", ".join(dict.fromkeys(prev[-40:])) or "없음"
    return f"오늘(미국 동부) {market_hours.now_et():%Y-%m-%d}. 이미 추천한 종목: {seen}.\n웹 검색으로 확인하고 조건에 맞는 장기 후보를 골라 주세요."


def add_long(folder: str, picks: LongPicks, usage: dict, now: datetime, quote_fn=chart) -> list[dict]:
    out = []
    for p in picks.picks[:3]:
        sym = p.symbol.upper().strip()
        d = quote_fn(sym, "1mo", "1d")
        last = d["bars"][-1][4] if d and d["bars"] else None
        why = "" if last else "시세 없음 (미국 상장 아님?)"
        if last and last < 2:
            why = f"주가 ${last:.2f} < $2"
        out.append({**p.model_dump(), "symbol": sym, "last": last, "why": why})
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "long_picks.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": now.isoformat(), "note": picks.note, "usage": usage, "picks": out}, ensure_ascii=False) + "\n")
    return out


def track_long(folder: str, quote_fn=chart) -> dict:
    """장기 추천 채점: 추천 때 가격 기준 1·3·6·12개월 수익과 나스닥(QQQ) 대비, 지금까지, 최고·최저."""
    rows = []
    try:
        with open(os.path.join(folder, "long_picks.jsonl"), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                rows += [{**p, "ts": r["ts"]} for p in r.get("picks") or [] if p.get("last")]
    except FileNotFoundError:
        pass
    cache: dict = {}
    def daily(sym):
        if sym not in cache:
            d = quote_fn(sym, "5y", "1d"); cache[sym] = d["bars"] if d else []
        return cache[sym]
    qqq = daily("QQQ"); out = []; seen = set()
    for p in rows:
        if p["symbol"] in seen:                       # 같은 종목은 처음 추천한 때 기준으로만 채점
            continue
        seen.add(p["symbol"])
        t0 = datetime.fromisoformat(p["ts"]).timestamp(); ref = p["last"]
        after = [b for b in daily(p["symbol"]) if b[0] > t0]; qa = [b for b in qqq if b[0] > t0]
        q0 = next((b[4] for b in reversed(qqq) if b[0] <= t0), None)
        x = {k: p.get(k) for k in ("ts", "symbol", "name", "theme", "thesis", "moat", "catalysts", "risks", "invalidation",
                                     "buy_zone_low", "buy_zone_high", "horizon_years", "confidence", "last")}
        x["days"] = len(after)
        if after:
            x["now"] = round((after[-1][4] / ref - 1) * 100, 2)
            x["max"] = round((max(b[2] for b in after) / ref - 1) * 100, 2)
            x["min"] = round((min(b[3] for b in after) / ref - 1) * 100, 2)
            if q0 and qa:
                x["now_x"] = round(x["now"] - (qa[-1][4] / q0 - 1) * 100, 2)
            for lab, n in LONG_HORIZONS.items():
                if len(after) >= n:
                    x[lab] = round((after[n - 1][4] / ref - 1) * 100, 2)
                    if q0 and len(qa) >= n:
                        x[lab + "_x"] = round(x[lab] - (qa[n - 1][4] / q0 - 1) * 100, 2)
        out.append(x)
    def rate(key):
        v = [x[key] for x in out if key in x]
        return (sum(a > 0 for a in v) / len(v) * 100, len(v)) if v else (None, 0)
    summ = {"n": len(out), "beat_now": rate("now_x"), **{f"beat_{k}": rate(k + "_x") for k in LONG_HORIZONS}}
    res = {"summary": summ, "picks": out[::-1]}
    with open(os.path.join(folder, "long_track.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    return res


def due_long(now_et: datetime, last: str) -> str:
    if not market_hours.trading_day(now_et.date()):
        return ""
    t = now_et.replace(hour=LONG_AT_ET[0], minute=LONG_AT_ET[1], second=0, microsecond=0)
    key = f"{t:%Y-%m-%d}"
    return key if t <= now_et < t + timedelta(minutes=50) and key > last else ""


LIVE_FRAC, LIVE_MAX_POS = 0.25, 4
_live = {}


class TargetCall(BaseModel):
    action: Literal["hold", "sell_half", "sell_all"] = Field(description="hold=계속 보유, sell_half=절반 매도, sell_all=전부 매도")
    reason: str = Field(description="판단 이유 한두 문장 (한국어)")
    next_target_pct: float = Field(description="계속 들고 갈 경우 다음에 다시 점검할 가격: 지금 가격보다 몇 % 위 (5~60)")


TARGET_SYSTEM = """\
당신은 주식 보유 종목을 관리하는 트레이더입니다. 이 종목이 처음 정한 목표가에 닿았습니다. 지금 들고 갈지, 절반만 팔아 이익을
챙길지, 전부 팔지 정하세요. 목표가는 '점검 시점'일 뿐 반드시 팔 가격이 아닙니다.
- 계속 들고 갈 이유: 산 이유(사건·테마)가 아직 진행 중, 새 호재, 강한 추세(거래량 동반 상승), 아직 시장이 다 반영 안 함.
- 팔 이유: 재료 소진(뉴스 다 나옴), 하루 이틀에 너무 급하게 오름, 추세 꺾임, 악재, 산 이유가 사라짐.
- 애매하면 절반 매도(sell_half). 남은 절반은 추적 손절선이 지킵니다 (최고가에서 4×ATR 아래, 본전 이하로는 안 내려감).
- next_target_pct: 계속 들고 갈 때 다음 점검 가격. 출렁임(ATR)과 재료 크기에 맞게, 보통 10~30.
- 모든 설명은 한국어."""


def review_target(model: str, sym: str, pos: dict, last: float, client=None, quote_fn=None, news_fn=None,
                  money=lambda v: f"${v:,.2f}", system: str = "", macro: str = "") -> TargetCall:
    """목표가에 닿은 종목: 최근 뉴스 제목과 가격 흐름을 보고 계속 보유·절반 매도·전부 매도를 정한다 (웹 검색 없이, 몇 초)."""
    import anthropic
    client = client or anthropic.Anthropic(timeout=45.0, max_retries=1)
    d = (quote_fn or chart)(sym, "3mo", "1d")
    closes = [(datetime.fromtimestamp(b[0], market_hours.ET).strftime("%m-%d"), round(b[4], 2), int(b[5] or 0))
              for b in (d or {}).get("bars", [])[-25:]] if d else []
    heads = (news_fn or (lambda q: news_headlines(q, max_age_min=4 * 24 * 60)))([sym])
    held = (market_hours.now_et() - datetime.fromisoformat(pos["ts"])).days if pos.get("ts") else "?"
    txt = (f"종목 {sym}\n산 값 {money(pos['entry'])} · 지금 {money(last)} ({(last / pos['entry'] - 1) * 100:+.1f}%) · 보유 {held}일 · "
           f"{pos['qty']}주\n목표가 {money(pos['target'])} · 지금 손절선 {money(pos['stop'])} · 하루 출렁임(ATR) 약 {money(pos.get('atr') or 0)}\n"
           f"산 이유: {pos.get('thesis') or '(없음)'}\n이전 판단: {json.dumps(pos.get('reviews', [])[-2:], ensure_ascii=False)}\n"
           f"최근 일봉(날짜, 종가, 거래량): {closes}\n최근 뉴스 제목:\n"
           + ("\n".join(f"- {datetime.fromtimestamp(h['ts'], market_hours.ET):%m-%d %H:%M} · {h['title']}" for h in heads[:15]) or "(없음)")
           + (f"\n오늘 장전 시장 판단(거시): {macro}" if macro else ""))
    resp = client.messages.parse(model=model, max_tokens=3000, system=system or TARGET_SYSTEM, output_format=TargetCall,
                                 messages=[{"role": "user", "content": txt}])
    if resp.parsed_output is None:
        raise ValueError(f"목표 판단 응답 없음 ({resp.stop_reason})")
    return resp.parsed_output


PREOPEN_SYSTEM = """\
당신은 주식 보유 종목을 관리하는 트레이더입니다. 1시간 뒤 장이 열립니다. 최근 뉴스 제목과 가격 흐름을 보고 오늘 이 종목을
계속 들고 갈지(hold), 절반 팔지(sell_half), 전부 팔지(sell_all) 정하세요.
- 팔 이유: 악재(실적 쇼크·소송·유상증자·계약 취소·규제), 산 이유가 사라짐, 재료 소진 뒤 추세가 꺾임.
- 들고 갈 이유: 산 이유가 아직 진행 중이거나 새 호재. 손절선은 따로 지켜지므로 단순한 하루 출렁임만으로 팔지 마세요.
- '오늘 장전 시장 판단(거시)' 이 있으면 반영: 긴축·금리 급등·큰 발표 직전에 이 종목이 특히 약한 종류(고평가 성장주·적자 소형주)면 절반 매도도 고려.
- next_target_pct 는 아무 값이나 (쓰지 않음). 모든 설명은 한국어."""


def preopen_calls(book: "Book", model: str, now: datetime, quote_fn=None, money=lambda v: f"${v:,.2f}", tz=None, macro: str = "") -> dict:
    """장 시작 1시간 전: 보유 종목마다 오늘 계속 들고 갈지·팔지 AI 판단 (잠금 밖에서 호출). {sym: TargetCall 또는 예외 글}"""
    tz = tz or market_hours.ET
    today = now.astimezone(tz).date().isoformat()
    out = {}
    acct = book._account()                            # 12/9 점검: 실제 계좌에 없는 종목(직접 판 것 등)은 판단하지 않음
    for sym, pos in list(book.s["positions"].items()):
        if (pos.get("plan_today") or {}).get("day") == today:
            continue
        if acct and sym not in acct["hold"]:
            continue
        last = book.s.get("prices", {}).get(sym) or pos["entry"]
        try:
            out[sym] = review_target(model, sym, pos, last, quote_fn=quote_fn, money=money, system=PREOPEN_SYSTEM, macro=macro)
        except Exception as e:
            out[sym] = f"{type(e).__name__}: {e}"[:120]
    return out


def apply_preopen(book: "Book", calls: dict, now: datetime, tz=None) -> None:
    """preopen_calls 결과를 (잠금 안에서 새로 읽은) 장부에 적는다. 매도는 개장 뒤 step 에서 실행."""
    tz = tz or market_hours.ET
    today = now.astimezone(tz).date().isoformat()
    for sym, c in calls.items():
        pos = book.s["positions"].get(sym)
        if not pos:
            continue
        if isinstance(c, str):
            book.log("trades.jsonl", {"ts": now.isoformat(), "kind": "review_fail", "symbol": sym, "err": "장전 점검 " + c})
            continue
        pos["plan_today"] = {"day": today, "action": c.action, "reason": c.reason, "label": "[장전 점검]"}
        book.log("trades.jsonl", {"ts": now.isoformat(), "kind": "pre_review", "symbol": sym, "action": c.action, "reason": c.reason})
    book.save()


NEWS_SELL_CONF = 0.8      # 12/12: 속보 악재 매도 7번 중 6번 손실(-21만) → 회사 자체의 분명한 큰 악재 + 확신 80% 이상만
NEWS_SELL_MIN_H = 24      # 산 지 하루 안에는 악재 매도 안 함 (APLD 55분 만에 -7.6% 매도) — 손절선은 그대로


def mark_news_sells(book: "Book", syms, reason: str, now: datetime, tz=None, min_age_h: float = NEWS_SELL_MIN_H,
                    label: str = "[속보 악재]") -> list[str]:
    """속보 악재: 보유 종목을 전량 매도로 표시. 12/12: 정규장 가격으로만 판다 (시간외에 표시되면 다음 정규장, 3일 안).
    산 지 min_age_h 시간이 안 된 종목은 건너뛴다 (그건 손절선에 맡김)."""
    tz = tz or market_hours.ET
    today = now.astimezone(tz).date().isoformat()
    got = []
    for sym in syms:
        pos = book.s["positions"].get(sym)
        try:
            young = now - datetime.fromisoformat(pos["ts"]) < timedelta(hours=min_age_h) if pos else False
        except (KeyError, ValueError, TypeError):
            young = False
        if young:
            book.log("trades.jsonl", {"ts": now.isoformat(), "kind": "block", "symbol": sym,
                                      "why": f"악재 매도 안 함: 산 지 {min_age_h:.0f}시간 안 (손절선에 맡김) · {reason}"[:160]})
            continue
        if pos and not ((pos.get("plan_today") or {}).get("action") == "sell_all" and pos["plan_today"].get("day") == today):
            pos["plan_today"] = {"day": today, "action": "sell_all", "reason": reason, "label": label, "regular_only": True}
            book.log("trades.jsonl", {"ts": now.isoformat(), "kind": "news_sell", "symbol": sym, "reason": reason})
            got.append(sym)
    book.save()
    return got


def ai_value(folder: str) -> float:
    """AI 실계좌 장부 보유 평가액 (달러, 마지막으로 본 가격)."""
    try:
        with open(os.path.join(folder, "state.json"), encoding="utf-8") as f:
            s = json.load(f)
    except (FileNotFoundError, ValueError):
        return 0.0
    px = s.get("prices") or {}
    return sum(p["qty"] * px.get(k, p["entry"]) for k, p in (s.get("positions") or {}).items())


def live_book(live_cfg_fn):
    """실계좌 장부 (예산이 0 이면 None). 한국투자증권 실전 키가 있어야 한다."""
    try:
        lc = live_cfg_fn()
    except Exception:
        return None
    budget = getattr(lc, "discover_live_krw", 0) or 0
    if budget <= 0 or not lc.kis_real.ok or len(lc.kis_real.account_no) != 8:
        return None
    if "trader" not in _live:
        _live["trader"] = kis_trader(_kis_broker(lc))
    adopt = [x for x in (getattr(lc, "discover_live_adopt", "") or "").split(",") if x.strip()]
    all_cash = getattr(lc, "discover_live_all_cash", False)
    cash_fn = None
    if all_cash:
        broker = _kis_broker(lc)

        def cash_fn(sym, price):
            from .brokers import kis
            if sym not in kis.EXCD_QUOTE:
                code = exch_code(sym)
                if not code:
                    return None
                kis.EXCD_QUOTE[sym] = code
            power = broker.buying_power(sym, price)
            cash_fn.raw, cash_fn.frac = power, 0.0
            frac = getattr(lc, "core_frac", 0.0) or 0.0
            if frac > 0 and power is not None:            # 12/12: 핵심 ETF 전략 몫은 남겨 두고 AI 몫만
                from . import core
                power = core.ai_room(lc.data_dir, frac, ai_value(os.path.join(lc.data_dir, "discover_live")), power)
                cash_fn.frac = frac
            return power
    return Book(os.path.join(lc.data_dir, "discover_live"), lc.usdkrw, budget, *live_sizing(lc), _live["trader"], rules=True,
                adopt=adopt, reviewer=lambda sym, pos, last: review_target(lc.model, sym, pos, last), cash_fn=cash_fn,
                regime_fn=_regime,
                no_buy=CORE_ALL_MSG if (getattr(lc, "core_frac", 0) or 0) >= 0.999 else "")


def _regime():
    from . import core
    return core.preview(chart)


def _kis_broker(lc):
    if "broker" not in _live:
        from .brokers.kis import KISBroker
        from . import webdata
        _live["broker"] = KISBroker(webdata._client(lc, lc.kis_real), lc.kis_real.account_no, lc.kis_real.account_product)
    return _live["broker"]


# ── 한 번만 정리 매도: 설정 LIQUIDATE 의 종목이 계좌에 있으면 전부 판다 (정규장, 개장 5분 뒤부터, AI 매수가 꺼져 있어도) ──
LIQ_FROM_MIN = 9 * 60 + 35


def liquidate_syms(lc) -> list[str]:
    return [x.strip().upper() for x in (getattr(lc, "liquidate", "") or "").split(",") if x.strip()]


def liquidate_state(lc) -> dict:
    try:
        with open(os.path.join(lc.data_dir, "liquidate.json"), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def liquidate_step(lc, now_et: datetime, broker, quote_fn=chart) -> dict | None:
    """계좌를 직접 확인해 남은 수량을 판다. 이미 매도 주문이 걸려 있으면 겹쳐 내지 않고, 다 팔린 게 확인되면 그 ID 는 끝."""
    from .brokers import kis
    syms, lid = liquidate_syms(lc), getattr(lc, "liquidate_id", "") or ""
    if not syms or not lid:
        return None
    st = liquidate_state(lc)
    if st.get("done") == lid or tradable(now_et) != "regular" or now_et.hour * 60 + now_et.minute < LIQ_FROM_MIN:
        return None
    if st.get("id") == lid and time.time() - st.get("last", 0) < 90:
        return None
    st.update(id=lid, last=time.time())
    hold = {h["symbol"]: h for h in broker.holdings() if h.get("qty", 0) > 0}
    opens = broker.open_orders()
    res = {"ts": now_et.isoformat(), "id": lid, "sold": [], "left": [s_ for s_ in syms if s_ in hold], "err": ""}
    for sym in res["left"]:
        h = hold[sym]
        if any(o["symbol"] == sym and o["side"] == "sell" for o in opens):
            continue                                          # 매도 주문이 이미 증권사에 있음
        if sym not in kis.EXCD_QUOTE:
            code = exch_code(sym, quote_fn)
            if not code:
                res["err"] = f"{sym} 거래소를 몰라 못 팖"; continue
            kis.EXCD_QUOTE[sym] = code
        ref = h.get("last")
        if not ref:
            d = quote_fn(sym, "1d", "5m")
            ref = d["bars"][-1][4] if d and d["bars"] else None
        if not ref:
            continue
        try:
            f = broker.sell(sym, h["qty"], ref)
        except Exception as e:
            res["err"] = f"{sym}: {type(e).__name__}: {e}"[:160]; continue
        if f:
            res["sold"].append({"symbol": sym, "qty": f.qty, "price": f.price, "avg": h.get("avg"),
                                "pnl_pct": round((f.price / h["avg"] - 1) * 100, 2) if h.get("avg") else None})
    if not res["left"]:
        st["done"] = lid                                      # 계좌에 하나도 안 남은 걸 확인한 뒤에만 끝
    with open(os.path.join(lc.data_dir, "liquidate.json"), "w", encoding="utf-8") as f:
        json.dump(st, f)
    if res["sold"] or res["err"] or not res["left"]:
        with open(os.path.join(lc.data_dir, "liquidate.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(res, ensure_ascii=False) + "\n")
    return res


def live_sizing(lc) -> tuple[float, int]:
    """(종목당 비율, 최대 종목 수). DISCOVER_LIVE_PER_KRW 가 있으면 종목당 그 금액, 없으면 예산의 25%·4종목."""
    budget = getattr(lc, "discover_live_krw", 0) or 0
    per = getattr(lc, "discover_live_per_krw", 0) or 0
    if getattr(lc, "discover_live_all_cash", False):
        return ALL_CASH_FRAC, max(1, int(getattr(lc, "discover_live_max", 0) or LIVE_MAX_POS))
    if budget > 0 and per > 0:
        return min(1.0, per / budget), max(1, int(getattr(lc, "discover_live_max", 0) or budget // per))
    return LIVE_FRAC, LIVE_MAX_POS


def loop(cfg_fn, stop: threading.Event, every: float = 300, live_cfg_fn=None) -> None:
    """웹 서버 백그라운드: 정해진 때 Claude 로 발굴, 정규장에 1분마다 사고팔기. 속보 감시는 news_loop 가 따로 (20초마다).
    장부는 LOCK 안에서만, 그 순간 디스크에서 새로 읽어 고친다 (오래 걸리는 Claude 호출 중에 속보 스레드가 주문해도 덮어쓰지 않게)."""
    while not stop.is_set():
        try:
            cfg = cfg_fn()
            folder = os.path.join(cfg.data_dir, "discover")
            now = market_hours.now_et()
            api = bool(os.environ.get("ANTHROPIC_API_KEY"))
            with LOCK:
                book = Book(folder, cfg.usdkrw)
                key = due(now, run_left(folder, book.s.get("last_run", ""), now, market_hours.ET)) if api else ""
                if not claim_run(book.s, key):
                    key = ""
                lk = ""                                   # 12/9 점검: 장기(1~5년) 추천은 화면에서도 뺐고 매매에 안 쓰므로 Claude 호출 안 함
                do_track = time.time() - book.s.get("tracked", 0) > 3600
                if lk:
                    book.s["last_long"] = lk
                if do_track:
                    book.s["tracked"] = time.time()
                book.save()
                ctx = book.context() + ("\n\n" + adapt.brief("us") if adapt.brief("us") else "")   # 12/24: 지난 실계좌 성적을 보고 고르게
            if live_cfg_fn:
                try:
                    lc_ = live_cfg_fn()
                    if liquidate_syms(lc_) and lc_.kis_real.ok and len(lc_.kis_real.account_no) == 8:
                        with LOCK:                            # 같은 증권사 연결을 속보 스레드와 번갈아 쓰도록
                            r = liquidate_step(lc_, now, _kis_broker(lc_))
                        if r and (r["sold"] or r["err"]):
                            log.info("정리 매도: 판 것 %s, 남은 것 %s %s", r["sold"], r["left"], r["err"])
                except Exception as e:
                    log.info("정리 매도 실패: %s", e)
                try:                                          # 12/12: 핵심 ETF 전략 — 하루 한 번 마감 10분 전
                    lc_ = live_cfg_fn()
                    from . import core
                    if (((getattr(lc_, "core_frac", 0) or 0) > 0 or core.load_state(lc_.data_dir).get("own"))
                            and lc_.kis_real.ok and len(lc_.kis_real.account_no) == 8):
                        with LOCK:
                            if "trader" not in _live:
                                _live["trader"] = kis_trader(_kis_broker(lc_))
                            r = core.core_step(lc_.data_dir, lc_.core_frac, now, _kis_broker(lc_), _live["trader"],
                                               ai_value(os.path.join(lc_.data_dir, "discover_live")), chart)
                        if r:
                            log.info("핵심 ETF: %s → %s %s", (r.get("sig") or {}).get("why"), r.get("orders"), r.get("err", ""))
                except Exception as e:
                    log.info("핵심 ETF 실패: %s", e)
            if key:
                try:
                    picks, usage = ask_claude(cfg.model, ctx, max_uses=12)   # 몇십 초~몇 분: 잠금 밖에서
                    if not picks.picks:                       # 12/8: 후보 0개로 끝난 적 있음 → 한 번 더 (검색 적게)
                        p2, u2 = ask_claude(cfg.model, ctx + "\n\n(지난번 답이 후보 0개였습니다. 근거가 약해도 확신도를 낮게 적어 "
                                            "반드시 5개를 주세요.)", max_uses=6)
                        usage = {k: usage.get(k, 0) + u2.get(k, 0) if isinstance(u2.get(k), (int, float)) else u2.get(k)
                                 for k in set(usage) | set(u2)}
                        picks = p2
                    with LOCK:
                        rows = Book(folder, cfg.usdkrw).add_picks(picks, usage, now)
                        live = live_book(live_cfg_fn) if live_cfg_fn else None
                        if live:
                            got = buy_now(spike_guard(rows), live, now)
                            log.info("AI 발굴 실매수 대기 등록: %s", ", ".join(got) or "없음")
                    if live:                                  # 보유 종목 점검 (팔지 말지) — AI 호출은 잠금 밖에서
                        calls = preopen_calls(live, cfg.model, now, macro=picks.market_note)
                        if calls:
                            with LOCK:
                                lv2 = live_book(live_cfg_fn)
                                if lv2:
                                    apply_preopen(lv2, calls, now)
                    log.info("AI 발굴 %s: 후보 %d개, 통과 %d개, 비용 약 $%.3f", key, len(rows), sum(r["ok"] for r in rows), usage.get("usd", 0))
                except Exception as e:
                    log.warning("AI 발굴 실패: %s", e)
                    _log(folder, "picks.jsonl", {"ts": now.isoformat(), "error": f"{type(e).__name__}: {e}"[:200], "picks": []})
                with LOCK:                                    # 끝까지 돌았을 때만 '이 회차 끝' (도중에 꺼지면 다시 돌게)
                    b_ = Book(folder, cfg.usdkrw)
                    b_.s["last_run"] = key; b_.save()
            if lk:
                try:
                    lp, usage = ask_claude(cfg.model, long_context(folder), system=LONG_SYSTEM, fmt=LongPicks, max_uses=10)
                    rows = add_long(folder, lp, usage, now)
                    with LOCK:
                        b_ = Book(folder, cfg.usdkrw)
                        b_.s["cost_usd"] = round(b_.s.get("cost_usd", 0) + usage.get("usd", 0), 4); b_.save()
                    log.info("장기 추천 %s: %d개, 비용 약 $%.3f", lk, len(rows), usage.get("usd", 0))
                except Exception as e:
                    log.warning("장기 추천 실패: %s", e)
            if do_track:                                      # 추천 성적표는 한 시간마다 다시 채점 (확신도가 맞는지 나중에 보려고 기록만)
                try:
                    track(folder)
                except Exception as e:
                    log.info("추천 채점 실패: %s", e)
            sess = tradable(now)
            if sess == "regular":
                with LOCK:
                    live = live_book(live_cfg_fn) if live_cfg_fn else None
                    tok = getattr(live_cfg_fn(), "discover_buy_now", "") if live else ""
                    if tok.lower() in ("off", "0", "none", "no"):
                        tok = ""                                      # '지금 아무거나 1개 사기' 끔
                    if live and tok and live.s.get("buy_now_done") != tok and len(live.s["positions"]) < live.max_pos:
                        got = (seed_from_recent(folder, live, now, n=1, require_empty=False)   # 설정으로 요청한 '지금 1개 사기'
                               or force_one(folder, live, now))                               # 조건 맞는 게 없으면 아무거나 1개
                        if got:
                            live.s["buy_now_done"] = tok; live.save()                        # 주문이 실제로 걸린 뒤에만 완료 처리
                            log.info("AI 발굴: 요청한 즉시 매수 %s", got[0])
                    # 12/9 점검: '보유가 비면 지난 추천을 지금 가격으로 자동 매수' 는 뺌 — 사는 결정은 장전 판단·속보로만 (사용자 12/7 지시)
                    Book(folder, cfg.usdkrw).step(now)            # 가상 장부는 정규장에서만
                    if live:
                        live.step(now)
            elif sess in ("pre", "post") and live_cfg_fn:         # 12/9 사용자: 프리·애프터도 바로 사기 (장전 판단 매수·속보 매도 포함)
                with LOCK:                                        # 중복 매수 방지(보내기 전 기록·미확인 주문 재전송 금지·계좌 대조)는 그대로
                    live = live_book(live_cfg_fn)
                    if live:
                        live_step(live, now)
            try:
                lv = live_book(live_cfg_fn) if live_cfg_fn else None
                nxt = next_run_kst(now)
                where = {"regular": "정규장 · 1분마다 사고팔기 점검", "pre": "프리장 · 바로 사고팔기 (손절은 정규장 가격으로)",
                         "post": "애프터장 · 바로 사고팔기 (손절은 정규장 가격으로)"}.get(sess, "장 쉬는 시간")
                beat(cfg.data_dir, "us", f"{where} · AI 보유 {len(lv.s['positions']) if lv else 0} · 주문 대기 "
                     f"{len(lv.s['orders']) if lv else 0}" + (f" · 다음 추천 {nxt:%m/%d %H:%M}" if nxt else ""))
            except Exception:
                pass
        except Exception as e:
            log.info("AI 발굴 루프 오류: %s", e)
            try:
                beat(cfg_fn().data_dir, "us", f"오류: {e}"[:150])
            except Exception:
                pass
        stop.wait(every)


# ── 추천 성적표: 추천만 하고, 그 뒤 실제로 맞았는지 기록 ─────────────
HORIZONS = (1, 5, 20, 60)        # 거래일


def score_pick(p: dict, bars: list, qqq: list, t0: float) -> dict:
    """추천 시점(t0, 초) 이후 일봉으로 성적 계산. bars/qqq: [(초, 시가, 고가, 저가, 종가, 거래량)] 일봉.
    기준가 = 추천 때 가격(last). 결과: N일 뒤 수익·QQQ 대비, 목표/손절 중 먼저 닿은 것, 저점 매수가 도달 여부, 최고·최저."""
    ref = p.get("last")
    after = [b for b in bars if b[0] > t0]
    qa = [b for b in qqq if b[0] > t0]
    out = {"days": len(after)}
    if not ref or not after:
        return out
    q0 = next((b[4] for b in reversed(qqq) if b[0] <= t0), qa[0][1] if qa else None)
    for h in HORIZONS:
        if len(after) >= h:
            r = (after[h - 1][4] / ref - 1) * 100
            out[f"r{h}"] = round(r, 2)
            if q0 and len(qa) >= h:
                out[f"x{h}"] = round(r - (qa[h - 1][4] / q0 - 1) * 100, 2)      # QQQ 를 이긴 만큼
    out["now"] = round((after[-1][4] / ref - 1) * 100, 2)
    out["max"] = round((max(b[2] for b in after) / ref - 1) * 100, 2)
    out["min"] = round((min(b[3] for b in after) / ref - 1) * 100, 2)
    out["dip_hit"] = any(b[3] <= p["buy_below"] for b in after)
    first = "진행 중"
    for b in after:
        hs, ht = b[3] <= p["stop"], b[2] >= p["target"]
        if hs or ht:
            first = "손절 먼저" if hs else "목표 먼저"   # 같은 날 둘 다면 보수적으로 손절
            break
    out["first"] = first
    return out


def track(folder: str, quote_fn=chart) -> dict:
    """picks.jsonl 의 모든 추천(시세가 있던 것)을 채점해 track.json 에 저장하고 돌려준다."""
    rows = []
    try:
        with open(os.path.join(folder, "picks.jsonl"), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                for p in r.get("picks") or []:
                    if p.get("last"):
                        rows.append({**p, "ts": r["ts"]})
    except FileNotFoundError:
        pass
    cache: dict[str, list] = {}
    def daily(sym):
        if sym not in cache:
            d = quote_fn(sym, "1y", "1d")
            cache[sym] = d["bars"] if d else []
        return cache[sym]
    qqq = daily("QQQ")
    seen, out = set(), []
    for p in rows:
        key = (p["symbol"], p["ts"][:10])
        if key in seen:                               # 같은 날 같은 종목은 한 번만 채점
            continue
        seen.add(key)
        t0 = datetime.fromisoformat(p["ts"]).timestamp()
        out.append({"ts": p["ts"], "symbol": p["symbol"], "name": p.get("name", ""), "theme": p.get("theme", ""),
                    "thesis": p.get("thesis", ""), "confidence": p.get("confidence"), "ok": p.get("ok"), "ref": p["last"],
                    "buy_below": p["buy_below"], "stop": p["stop"], "target": p["target"],
                    **score_pick(p, daily(p["symbol"]), qqq, t0)})
    def rate(key, cond):
        v = [x for x in out if key in x]
        return (sum(cond(x[key]) for x in v) / len(v) * 100, len(v)) if v else (None, 0)
    done = [x for x in out if x.get("first") in ("목표 먼저", "손절 먼저")]
    summ = {"n": len(out), "updated": datetime.now().astimezone().isoformat(),
            **{f"beat{h}": rate(f"x{h}", lambda v: v > 0) for h in HORIZONS},
            **{f"up{h}": rate(f"r{h}", lambda v: v > 0) for h in HORIZONS},
            **{f"avg{h}": (sum(x[f"r{h}"] for x in out if f"r{h}" in x) / max(1, sum(f"r{h}" in x for x in out))) for h in HORIZONS},
            "target_first": (sum(x["first"] == "목표 먼저" for x in done) / len(done) * 100 if done else None, len(done)),
            "dip_hit": rate("dip_hit", bool)}
    res = {"summary": summ, "picks": out[::-1]}
    with open(os.path.join(folder, "track.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    return res


def load_track(folder: str) -> dict | None:
    try:
        with open(os.path.join(folder, "track.json"), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return None


# ── 속보 감시: 20초마다 보도자료·백악관·뉴스 검색을 훑고, 시장을 움직일 속보면 웹 검색 없이 곧바로 수혜 종목을 골라 산다 ──
NEWS_QUERIES = ("^IXIC", "^DJI", "NVDA", "CRWD", "PANW", "PLTR", "LMT", "RTX", "LLY", "MRNA", "TSLA", "IONQ", "OKLO",
                "AMD", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "XOM", "JPM")   # 야후 뉴스 검색은 티커로만 기사가 나옴 (문장 검색은 0건)
NEWS_ALWAYS = "^GSPC"            # S&P500: 시장 전체 뉴스 — 매번 확인
NEWS_EVERY = 20                  # 초 (따로 도는 감시 스레드)
NEWS_PER_POLL = 3                # 한 번에 훑는 야후 검색어 수 (돌아가며 → 같은 검색어는 약 80초마다)
NEWS_MAX_AGE_MIN = 90            # 이보다 오래된 기사는 속보로 안 봄
EVENT_MAX_PER_DAY = 10
CHASE_MAX = 0.15                 # 미국: 전일 종가보다 이미 15% 넘게 오른 종목은 뒤쫓지 않음 (12/31 gap_entry.py: +15~25% 로 시작한 종목은
                                 # 네 기간 모두 당일 -1.1~-3.4%, 20일 뒤 IWM 대비 세 기간 -7~-8%. 전에는 25%)
CHASE_MAX_KR = 0.10              # 국내: 10% (2027-01-01 gap_entry_kr.py: +10% 넘게 시작한 종목은 네 기간 모두 당일 -1.5~-3.9%, 20일 뒤 지수 대비 -4~-11%. 전에는 25%)
FAST_MIN_CONF = 0.6              # 속보 종목을 바로 사는 확신도
FEEDS = (                        # (이름, 주소, 키워드로 거를지) — 보도자료는 하루 수천 건이라 시장을 움직일 만한 말이 있는 것만
    ("PR Newswire", "https://www.prnewswire.com/rss/news-releases-list.rss", True),
    ("GlobeNewswire", "https://www.globenewswire.com/RssFeed/orgclass/1/feedTitle/GlobeNewswire%20-%20News%20about%20Public%20Companies", True),
    ("Business Wire", "https://feed.businesswire.com/rss/home/?rss=G1QFDERJXkJeEFpRWQ==", True),
    ("백악관 행정명령", "https://www.whitehouse.gov/presidential-actions/feed/", False),
    ("백악관 뉴스", "https://www.whitehouse.gov/news/feed/", False),
)
WIRE_WORDS = re.compile(r"\b(?:contracts?|award(?:s|ed)?|acqui\w*|merger|definitive agreement|tender offer|FDA|approv\w*|clearance|"
                        r"breakthrough|Department of|DoD|Pentagon|Army|Navy|Air Force|Space Force|NASA|DARPA|government|federal|"
                        r"partnership|strategic|collaboration|record|guidance|raises|exclusive|tariffs?|executive order|"
                        r"buyback|repurchase|nuclear|quantum|AI|"
                        r"lawsuit|probe|investigation|subpoena|recall|downgrade|offering|dilut\w*|bankrupt\w*|default|delist\w*|halt\w*|"
                        r"warning|cuts?|layoffs?|sanctions?|export controls?|ban|tariff|miss(?:es|ed)?|plunge\w*|resign\w*|fraud)\b", re.I)
TICKER_RE = re.compile(r"\((?:NASDAQ|Nasdaq|NYSE American|NYSE Arca|NYSE|Cboe BZX|CBOE)\s*:\s*([A-Z][A-Z.]{0,5})\)")
LOCK = threading.RLock()         # 장부(state.json)를 읽고 고치고 저장하는 동안 다른 스레드가 끼지 않게

ALERT_SYSTEM = """\
당신은 미국 주식 속보 담당 단타 트레이더입니다. 방금 나온 뉴스 제목(보도자료·백악관·뉴스 검색) 목록을 보고, 미국 상장 종목을
몇 시간~며칠 동안 크게 움직일 '새로운' 사건(정부 성명·행정명령·규제·대형 계약 수주·인수합병·FDA 승인·대형 해킹·실적 쇼크 등)이
있는지 판단하고, 있으면 지금 바로 살 종목을 0~3개 고르세요. 빨리 사는 게 중요하므로 웹 검색 없이 제목과 알고 있는 지식으로 판단합니다.
- 이미 며칠 된 이야기, 일반 시황 요약, 의견 기사, 작은 회사 홍보성 보도자료(의미 없는 제휴·수상·참가 소식)는 사건이 아닙니다.
- '[ABC 오늘 +12%]' 처럼 시작하는 제목은 오늘 실제로 크게 움직이는 종목의 기사입니다 (몇 시간 전 기사일 수 있음). 그 움직임의
  원인이 며칠 더 이어질 재료면 사건으로 보세요 (전일보다 이미 15% 넘게 오른 종목은 서버가 알아서 안 삼).
- 고를 종목: 그 사건의 직접 당사자나 직접 수혜 기업만 (발표한 회사, 계약을 따낸 회사, 규제·정책의 직접 수혜 업종 대표 종목).
  제목 끝 [티커]는 기사에 나온 종목. 인수되는 회사는 인수 가격 근처에서 멈추므로 제외. 레버리지 ETF·장외(OTC)·주가 2달러 미만 제외.
- confidence: '몇 시간~며칠 안에 오른다'는 확신 0~1. 애매하면 0.6 미만. 사건이 아니면 is_event=false, picks 는 빈 목록.
- 인버스·레버리지 ETF 는 고르지 마세요 (시장 전체 하락 판단은 장전 판단에서만 함). 시장 악재는 is_event=false.
- sells: 메시지 끝의 '지금 보유 중' 종목에 '그 회사 자체'의 분명하고 큰 악재가 '새로' 나왔을 때만 그 티커:
  유상증자·대규모 희석, 사기·회계 부정, 실적 가이던스 하향·대형 실적 쇼크, 대형 소송·규제 제재, 핵심 계약 취소, 상장폐지·거래정지 사유.
  주가가 떨어졌다는 기사, 애널리스트 의견·목표가 하향, 시장·업종 전체 약세, 루머, 며칠 된 이야기는 악재가 아닙니다 → 빈 목록.
- sell_confidence: 그 악재로 며칠 더 크게 떨어진다는 확신 0~1 (0.8 미만이면 서버가 안 팖, 애매하면 낮게).
- 모든 설명은 한국어."""


class FastPick(BaseModel):
    symbol: str = Field(description="미국 상장 티커")
    name: str = Field(description="회사 이름")
    reason: str = Field(description="이 사건으로 왜 오르는지 한 문장 (한국어)")
    confidence: float = Field(description="확신도 0~1")


class Alert(BaseModel):
    is_event: bool = Field(description="새롭고 주가를 크게 움직일 사건이면 true")
    headline: str = Field(description="가장 중요한 제목 (없으면 빈 문자열)")
    why: str = Field(description="왜 중요한지 한 문장 (한국어)")
    confidence: float = Field(description="사건이라는 확신도 0~1")
    picks: list[FastPick] = Field(default_factory=list, description="지금 바로 살 종목 0~3개")
    sells: list[str] = Field(default_factory=list, description="'지금 보유 중' 종목 가운데 이 뉴스(악재) 때문에 지금 팔아야 할 티커 (없으면 빈 목록)")
    sell_confidence: float = Field(default=0.0, description="sells 악재로 며칠 더 크게 떨어진다는 확신 0~1")


class EventPicks(BaseModel):
    market_note: str = Field(description="속보 한 줄 요약 (한국어)")
    picks: list[Pick] = Field(description="후보 0~3개")


def _ts(text: str) -> float | None:
    from email.utils import parsedate_to_datetime
    text = (text or "").strip()
    if not text:
        return None
    try:
        return parsedate_to_datetime(text).timestamp()
    except (TypeError, ValueError, IndexError):
        pass
    for fmt in (None, "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M"):
        try:
            d = datetime.fromisoformat(text.replace("Z", "+00:00")) if fmt is None else datetime.strptime(text, fmt)
        except ValueError:
            continue
        if d.tzinfo is None:                              # 시간대가 안 적힌 날짜는 한국 사이트 → 한국 시간
            d = d.replace(tzinfo=market_hours.KST)
        return d.timestamp()
    return None


def parse_feed(data: bytes, name: str, now_ts: float, max_age_min: float = NEWS_MAX_AGE_MIN) -> list[dict]:
    """RSS 2.0 / Atom → [{ts, publisher, title, tickers}] (max_age_min 분 안에 나온 것만)."""
    import html as html_
    import xml.etree.ElementTree as xe
    A, DC = "{http://www.w3.org/2005/Atom}", "{http://purl.org/dc/elements/1.1/}"
    root = xe.fromstring(data)
    out = []
    for it in (root.findall(".//item") or root.findall(f".//{A}entry"))[:80]:
        def txt(*tags):
            for t in tags:
                el = it.find(t)
                if el is not None and (el.text or "").strip():
                    return el.text.strip()
            return ""
        title = html_.unescape(txt("title", f"{A}title"))
        ts = _ts(txt("pubDate", f"{DC}date", f"{A}published", f"{A}updated"))
        if not title or not ts or ts < now_ts - max_age_min * 60:
            continue
        body = title + " " + txt("description", f"{A}summary", f"{A}content")
        out.append({"ts": ts, "publisher": name, "title": title, "tickers": list(dict.fromkeys(TICKER_RE.findall(body)))[:5]})
    return out


def _get(url: str, timeout: float) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=timeout) as r:
        return r.read(3_000_000)


def news_headlines(queries, timeout: float = 10, max_age_min: float = NEWS_MAX_AGE_MIN) -> list[dict]:
    """야후 뉴스 검색에서 최근 기사 제목."""
    import urllib.parse
    out, cut = [], time.time() - max_age_min * 60
    for q in queries:
        url = "https://query1.finance.yahoo.com/v1/finance/search?" + urllib.parse.urlencode({"q": q, "newsCount": 10, "quotesCount": 0})
        try:
            items = json.loads(_get(url, timeout)).get("news") or []
        except Exception as e:
            log.info("뉴스 검색 실패 %s: %s", q, e)
            continue
        for n in items:
            t, ts = (n.get("title") or "").strip(), n.get("providerPublishTime") or 0
            if t and ts >= cut:
                out.append({"ts": ts, "publisher": n.get("publisher", ""), "title": t,
                            "tickers": [x for x in (n.get("relatedTickers") or []) if isinstance(x, str)][:5]})
    return out


MOVER_MIN_PCT, MOVERS_EVERY, MOVER_PER_POLL = 5.0, 120, 3


def movers(timeout: float = 8) -> list[dict]:
    """야후 '오늘 많이 오른·내린·거래 많은' 미국 주식 (정규장 기준). 주가 $2 이상, ±5% 이상만. [{symbol, pct, price, name}]"""
    out = {}
    for scr in ("day_gainers", "day_losers", "most_actives"):
        try:
            j = json.loads(_get("https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved?count=25&scrIds=" + scr, timeout))
            for q in ((j.get("finance") or {}).get("result") or [{}])[0].get("quotes") or []:
                sym, pct, px = q.get("symbol"), q.get("regularMarketChangePercent"), q.get("regularMarketPrice")
                if sym and pct is not None and px and px >= 2 and abs(pct) >= MOVER_MIN_PCT:
                    out[sym] = {"symbol": sym, "pct": round(pct, 1), "price": px, "name": q.get("shortName") or ""}
        except Exception as e:
            log.info("야후 급등락 목록 실패 %s: %s", scr, e)
    return list(out.values())


def mover_heads(st: dict, day: str, fetch_movers=movers, fetch_news=None, src: str = "Yahoo 급등락주") -> list[dict]:
    """12/9 사용자: '전수조사가 맞나' → 고정 종목 뉴스만 보지 않고, 오늘 실제로 크게 움직이는 종목의 뉴스를 찾아 같이 판단."""
    if time.time() - st.get("movers_at", 0) >= MOVERS_EVERY:
        st["movers"], st["movers_at"] = fetch_movers(), time.time()
    done = st.get("mover_done") or {}
    if done.get("day") != day:
        done = {"day": day, "syms": []}
    todo = [m for m in sorted(st.get("movers") or [], key=lambda m: -abs(m["pct"])) if m["symbol"] not in done["syms"]][:MOVER_PER_POLL]
    heads = []
    for m in todo:
        done["syms"].append(m["symbol"])
        for h in (fetch_news or (lambda q: news_headlines(q, max_age_min=18 * 60)))([m["symbol"]])[:4]:
            lab = f"{m['name']} {m['symbol']}" if m.get("name") and m["symbol"].isdigit() else m["symbol"]
            heads.append({**h, "title": f"[{lab} 오늘 {m['pct']:+.0f}%] {h['title']}",
                          "tickers": list(dict.fromkeys([m["symbol"]] + h.get("tickers", [])))[:5]})
    st["mover_done"] = done
    st.setdefault("sources", {})[src] = {"at": time.time(), "n": len(st.get("movers") or []), "kept": len(heads),
                                         "err": st.get("movers_err", "")}
    return heads


def gather_news(queries, status: dict | None = None, feeds=FEEDS, timeout: float = 8, yahoo: bool = True) -> list[dict]:
    """보도자료·백악관 피드와 야후 검색을 한꺼번에(동시에) 받는다. status 에 출처별 마지막 결과를 적는다."""
    from concurrent.futures import ThreadPoolExecutor
    now_ts = time.time()

    def one(feed):
        name, url, filt = feed
        try:
            items = parse_feed(_get(url, timeout), name, now_ts)
            rx = filt if hasattr(filt, "search") else (WIRE_WORDS if filt else None)   # True=영어 키워드, 정규식=그걸로
            kept = [h for h in items if not rx or rx.search(h["title"])]
            return name, kept, {"at": now_ts, "n": len(items), "kept": len(kept), "err": ""}
        except Exception as e:
            return name, [], {"at": now_ts, "n": 0, "kept": 0, "err": type(e).__name__}

    with ThreadPoolExecutor(max_workers=len(feeds) + 1) as ex:
        yf = ex.submit(news_headlines, queries, timeout) if yahoo else None
        res = list(ex.map(one, feeds))
        yh = yf.result() if yf else []
    out = list(yh)
    if status is not None and yahoo:
        status["Yahoo 검색"] = {"at": now_ts, "n": len(yh), "kept": len(yh), "err": ""}
    for name, kept, st in res:
        out += kept
        if status is not None:
            status[name] = st
    return out


def screen_news(model: str, heads: list[dict], client=None, system: str = ALERT_SYSTEM, fmt=None, tz=None,
                tzname: str = "ET", held=()) -> tuple[Alert, dict]:
    """새 제목들 중 사건이 있는지, 있으면 바로 살 종목까지 (웹 검색 없이 한 번에, 몇 초)."""
    import anthropic
    client = client or anthropic.Anthropic(timeout=45.0, max_retries=1)
    tz = tz or market_hours.ET
    heads = sorted(heads, key=lambda h: -h["ts"])[:60]
    text = "\n".join(f"- {datetime.fromtimestamp(h['ts'], tz):%m-%d %H:%M} {tzname} · {h['publisher']} · {h['title']}"
                     + (f" [{', '.join(h['tickers'])}]" if h.get("tickers") else "") for h in heads)
    resp = client.messages.parse(model=model, max_tokens=3000, system=system, output_format=fmt or Alert,
                                 messages=[{"role": "user", "content": f"지금 {datetime.now(tz):%m-%d %H:%M} {tzname}. 방금 나온 뉴스 제목:\n{text}"
                                            + f"\n\n지금 보유 중: {', '.join(held) or '없음'}"}])
    if resp.parsed_output is None:
        raise ValueError(f"속보 판단 응답 없음 ({resp.stop_reason})")
    u = {"in": resp.usage.input_tokens or 0, "out": resp.usage.output_tokens or 0, "search": 0, "model": model}
    u["usd"] = usage_usd(u, model)
    return resp.parsed_output, u


SPIKE_MAX = 0.25                 # 2027-01-02 prevday_entry.py: 전날 25% 넘게 오른 종목을 다음 날 개장에 사면 20일 뒤 지수 대비
                                 # 미국 -2~-10%, 국내 -5~-9% (2016~2026 네 기간 모두) → 추천·속보 모두 안 삼


def daily_closes(sym: str, quote_fn=None) -> tuple[list[float], float | None]:
    """(오늘 봉을 뺀 지난 종가들, 오늘 종가 또는 None). 날짜는 그 거래소 현지 날짜로 나눈다."""
    d = (quote_fn or chart)(sym, "1mo", "1d")
    if not d or not d["bars"]:
        return [], None
    off = (d.get("meta") or {}).get("gmtoffset") or 0
    day = lambda t: int((t + off) // 86400)               # noqa: E731
    today = day(time.time())
    past = [b[4] for b in d["bars"] if day(b[0]) < today]
    now_ = [b[4] for b in d["bars"] if day(b[0]) >= today]
    return past, (now_[-1] if now_ else None)


def spike_guard(rows: list[dict], quote_fn=None) -> list[dict]:
    """직전 거래일(장이 열린 뒤면 오늘도) 하루에 SPIKE_MAX 넘게 오른 종목은 'hard=chased' 로 뺀다. 시세를 못 받으면 막지 않음."""
    out = []
    for r in rows:
        if r.get("last") and not r.get("hard"):
            past, cur = daily_closes(r["symbol"], quote_fn)
            c = past[-2:] + ([cur] if cur else [])
            up = max((b / a - 1 for a, b in zip(c, c[1:]) if a), default=0)
            if up > SPIKE_MAX:
                r = {**r, "hard": "chased", "why": f"직전 거래일 {up * 100:.0f}% 급등 → 안 삼"}
        out.append(r)
    return out


def chase_guard(rows: list[dict], quote_fn=chart, limit: float | None = None) -> list[dict]:
    """지금 가격(시간외 포함)으로 다시 확인하고, 전일 종가보다 이미 limit(기본 CHASE_MAX) 넘게 오른 종목은 'hard=chased' 로 뺀다."""
    limit = CHASE_MAX if limit is None else limit
    out = []
    for r in rows:
        d = quote_fn(r["symbol"], "1d", "5m", prepost=True) if r.get("last") else None
        if d and d["bars"]:
            last = d["bars"][-1][4]
            prev = (d.get("meta") or {}).get("chartPreviousClose") or (d.get("meta") or {}).get("previousClose")
            r = {**r, "last": last}
            if not prev and (d.get("meta") or {}).get("nxt"):  # 국내 시간외 시세에는 전일 종가가 없어 이 확인이 통째로 빠지던 것 (2027-01-02)
                past, _ = daily_closes(r["symbol"], quote_fn)
                prev = past[-1] if past else None
            if prev and last / prev - 1 > limit:
                r = {**r, "hard": "chased", "why": f"전일보다 이미 {(last / prev - 1) * 100:.0f}% 올라 안 삼"}
        out.append(r)
    return filings.guard(spike_guard(out, quote_fn))                         # 12/24: 나쁜 공시 종목도 여기서 표시 (안 산 이유 화면용)


def skip_reasons(rows: list[dict], guarded: list[dict], live, bought: list[str], min_conf: float) -> dict:
    """속보 후보마다 실계좌에서 안 산 이유 (화면 표시용)."""
    g = {r["symbol"]: r for r in guarded}
    out = {}
    for r in rows:
        sym = r["symbol"]
        if sym in bought:
            continue
        x = g.get(sym, r)
        c = r.get("confidence") or 0
        if live is None:
            out[sym] = "실매매 꺼짐"
        elif getattr(live, "no_buy", ""):
            out[sym] = live.no_buy
        elif sym in {h["symbol"] for h in (live.s.get("acct_snap") or {}).get("holdings") or [] if h.get("qty", 0) > 0}:
            out[sym] = "증권사 잔고에 이미 있음"
        elif sym in live.s["positions"]:
            out[sym] = "AI가 이미 사 둔 종목"
        elif any(o["symbol"] == sym for o in live.s["orders"]):
            out[sym] = "이미 매수 주문 대기 중"
        elif x.get("hard"):
            out[sym] = str(x.get("why") or x["hard"])[:40]
        elif not x.get("last"):
            out[sym] = "시세 없음"
        elif c < min_conf:
            out[sym] = f"확신 {c:.0%} < 기준 {min_conf:.0%}"
        else:
            out[sym] = "한 번에 3개까지라 순서 밀림"
    return out


def news_state(folder: str) -> dict:
    try:
        with open(os.path.join(folder, "news_state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _save_news_state(folder: str, st: dict) -> None:
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, "news_state.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(folder, "news_state.json"))


def beat(data_dir: str, name: str, msg: str) -> None:
    """스레드가 살아 있고 지금 뭘 하는지 화면에 보이도록 (data/discover/heartbeat.json)."""
    path = os.path.join(data_dir, "discover", "heartbeat.json")
    try:
        with open(path, encoding="utf-8") as f:
            hb = json.load(f)
    except (FileNotFoundError, ValueError):
        hb = {}
    hb[name] = {"ts": time.time(), "msg": msg}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(hb, f, ensure_ascii=False)
    os.replace(tmp, path)


def _log(folder: str, name: str, row: dict) -> None:
    with open(os.path.join(folder, name), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def event_picks(alert: Alert, quote_fn=chart, atr_fn=None) -> EventPicks:
    """빠른 판단의 종목에 지금 가격(시간외 포함)과 ATR 규칙으로 매수가·손절·참고 목표를 붙인다."""
    out = []
    for fp in alert.picks[:3]:
        sym = fp.symbol.upper().strip()
        if sym in INVERSE_US or sym in INVERSE_KR or sym in LEVER_US:
            continue                                      # 12/12: 속보로 인버스 사기 중단 (SOXS -16.8%) — 시장 하락 판단은 장전 판단에서만
        d = quote_fn(sym, "1d", "5m", prepost=True)
        if not d or not d["bars"]:
            continue
        last = d["bars"][-1][4]
        sp = rule_plan(last, (atr_fn or atr_pct)(sym))["stop_pct"]
        inv = sym in INVERSE_US or sym in INVERSE_KR
        out.append(Pick(symbol=sym, name=fp.name, theme="속보 인버스" if inv else "속보", thesis=f"[속보{' 악재→인버스' if inv else ''}] {fp.reason}",
                        buy_below=round(last, 4),
                        stop=round(last * (1 - sp), 4), target=round(last * (1 + 2 * sp), 4), confidence=fp.confidence,
                        horizon_days=10))
    return EventPicks(market_note=f"[속보] {alert.headline}", picks=out)


def news_step(cfg, folder: str, books, now: datetime, fetch=None, screen=None, quote_fn=chart, atr_fn=None) -> dict | None:
    """속보 감시 한 번: 새 제목 → (웹 검색 없이) 사건·종목 판단 → 시세 확인 → 바로 매수. books() → (가상 장부, 실계좌 장부 또는 None).
    뉴스 받기·판단은 잠금 없이, 장부를 고치는 부분만 LOCK 안에서 (그 순간의 장부를 새로 읽어서)."""
    st = news_state(folder)
    k = st.get("k", 0)
    qs = [NEWS_ALWAYS] + [NEWS_QUERIES[(k + i) % len(NEWS_QUERIES)] for i in range(NEWS_PER_POLL)]
    try:                                                  # 보유 종목 뉴스는 매번 (악재 매도용)
        with LOCK:
            lvq = books()[1]
        qs += [x for x in (lvq.s["positions"] if lvq else {}) if x not in qs][:6]
    except Exception:
        pass
    st["k"] = (k + NEWS_PER_POLL) % len(NEWS_QUERIES)
    srcs = st.setdefault("sources", {})
    heads = (fetch or (lambda q: gather_news(q, srcs)))(qs)
    day = now.strftime("%Y-%m-%d")
    if not fetch:
        try:
            heads = heads + mover_heads(st, day)
        except Exception as e:
            log.info("급등락주 뉴스 실패: %s", e)
    seen = set(st.get("seen", []))
    new = list({h["title"]: h for h in heads if h["title"] not in seen}.values())
    st["seen"] = (st.get("seen", []) + [h["title"] for h in new])[-3000:]
    st["recent"] = (st.get("recent", []) + [{"ts": h["ts"], "p": h.get("publisher", ""), "t": h["title"][:140]} for h in new])[-150:]
    st["polled"] = time.time()
    if st.get("event_day") != day:
        st["event_day"], st["event_n"] = day, 0
    ds = st.get("today") or {}
    if ds.get("day") != day:
        ds = {"day": day, "heads": 0, "judged": 0, "fail": 0}
    ds["heads"] += len(new)
    st["today"] = ds
    _save_news_state(folder, st)
    if not new:
        return None
    t0 = time.time()
    try:
        with LOCK:
            lv0 = books()[1]
        held = list(lv0.s["positions"]) if lv0 else []
    except Exception:
        held = []
    try:
        alert, u1 = (screen or (lambda h: screen_news(cfg.model, h, held=held)))(new)
        ds["judged"] += 1
        ds.pop("err", None)
    except Exception as ex:
        ds["fail"] += 1
        ds["err"] = str(ex)[:120]
        _save_news_state(folder, st)
        raise
    _save_news_state(folder, st)
    _log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "alert", "n_heads": len(new), "usage": u1, "is_event": alert.is_event,
                                "headline": alert.headline, "confidence": alert.confidence, "sec": round(time.time() - t0, 1)})
    sold = []
    if getattr(alert, "sells", None) and getattr(alert, "sell_confidence", 0) >= NEWS_SELL_CONF:
        with LOCK:
            live = books()[1]
            if live:
                sold = mark_news_sells(live, [x.upper().strip() for x in alert.sells], f"{alert.headline[:80]} · {alert.why}"[:160], now)
                if sold:
                    live_step(live, now, quote_fn)    # 12/9: 프리·애프터장에도 바로 팖
        if sold:
            _log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "sell_event", "headline": alert.headline, "sold": sold})
    if not alert.is_event or alert.confidence < 0.55 or not alert.picks or st["event_n"] >= EVENT_MAX_PER_DAY:
        return {"alert": alert.model_dump(), "bought": [], "sold": sold}
    st["event_n"] += 1
    _save_news_state(folder, st)
    picks = event_picks(alert, quote_fn, atr_fn)
    first = min((h["ts"] for h in new if h["title"] == alert.headline), default=None)
    with LOCK:
        book, live = books()
        rows = book.add_picks(picks, {"usd": 0}, now, quote_fn)
        bought, guarded = [], rows
        if live:
            guarded = chase_guard(rows, quote_fn)
            bought = buy_now(guarded, live, now, n=3, min_conf=FAST_MIN_CONF)
            if bought:                                      # 12/9 사용자: 프리·애프터 뭐든 바로 사 → 시간외에도 지금 가격으로 바로 주문
                live_step(live, now, quote_fn)
    _log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "event", "headline": alert.headline, "picks": [r["symbol"] for r in rows],
                                "bought": bought, "news_ts": first, "sec": round(time.time() - t0, 1),
                                "reasons": {p.symbol: p.thesis for p in picks.picks},
                                "conf": {r["symbol"]: r.get("confidence") for r in rows},
                                "skip": skip_reasons(rows, guarded, live, bought, FAST_MIN_CONF)})
    return {"alert": alert.model_dump(), "bought": bought}


def news_loop(cfg_fn, stop: threading.Event, live_cfg_fn=None, every: float = NEWS_EVERY) -> None:
    """웹 서버 백그라운드: 거래 시간(프리·정규·애프터)에 20초마다 속보 감시."""
    while not stop.is_set():
        t0 = time.time()
        try:
            cfg = cfg_fn()
            now = market_hours.now_et()
            if os.environ.get("ANTHROPIC_API_KEY") and tradable(now):
                folder = os.path.join(cfg.data_dir, "discover")
                r = news_step(cfg, folder, lambda: (Book(folder, cfg.usdkrw), live_book(live_cfg_fn) if live_cfg_fn else None), now)
                if r and r["alert"]["is_event"]:
                    log.info("속보: %s → 매수 %s", r["alert"]["headline"], ", ".join(r["bought"]) or "없음")
                ds = news_state(folder).get("today") or {}
                beat(cfg.data_dir, "news", f"{NEWS_EVERY}초마다 확인 중 · 오늘 새 제목 {ds.get('heads', 0)}개 · AI 판단 {ds.get('judged', 0)}번"
                     + (f" · 방금: {'사건! ' + r['alert']['headline'][:60] if r['alert']['is_event'] else '사건 아님'}" if r else " · 방금: 새 제목 없음"))
            else:
                beat(cfg.data_dir, "news", "미국장 시간 아님 · 대기 (한국 18:00 ~ 다음날 10:00 감시)"
                     if os.environ.get("ANTHROPIC_API_KEY") else "Claude API 키 없음 · 꺼짐")
        except Exception as e:
            log.info("속보 감시 실패: %s", e)
            try:
                beat(cfg_fn().data_dir, "news", f"실패: {e}"[:150])
            except Exception:
                pass
        stop.wait(max(1.0, every - (time.time() - t0)))


# ── FOMC: 결과(성명서)가 나오는 순간 읽고 SOXL(완화·호재) 또는 SOXS(긴축·악재)에 주문 가능한 돈의 절반 (12/10 사용자, 12/12 절반으로) ──
# 연준 보도자료 RSS 를 결정일 13:59:30~14:10 ET 에는 3초마다, 그 밖의 거래 시간엔 60초마다(예정에 없던 긴급 회의 대비) 확인.
# 날짜가 틀려도 60초 확인이 잡는다. 성명서 본문을 바로 읽어 Claude 가 방향·확신도를 정하고, 확신 60% 이상이면 산다.
FED_FEED = "https://www.federalreserve.gov/feeds/press_monetary.xml"
FOMC_DAYS = {"2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-22", "2027-11-17"}  # 결정일(ET, 잠정)
FOMC_FAST, FOMC_SLOW = 3, 60          # 초
FOMC_MIN_CONF = 0.6
FOMC_CASH_FRAC = 0.5                  # 12/12 사용자 승인: 올인 대신 주문 가능한 돈의 절반
FOMC_BULL, FOMC_BEAR = "SOXL", "SOXS"
FOMC_RE = re.compile(r"FOMC statement|Federal Open Market Committee (?:statement|issues)", re.I)
FOMC_SYSTEM = """\
당신은 FOMC 발표 직후 몇 초 안에 방향을 정하는 미국 반도체 단타 트레이더입니다. 방금 나온 FOMC 성명서와, 발표 전 최근 뉴스 제목(시장 기대)을 봅니다.
- 시장 기대와 비교해 성명서가 완화적(금리 인하·인하 예고·긴축 종료·예상보다 부드러운 문구)이면 direction="bull" → 반도체 3배 SOXL 을 삽니다.
- 긴축적(인상·인상 예고·예상보다 매파적·인하 기대 꺾임)이면 direction="bear" → 반도체 하락 3배 SOXS 를 삽니다.
- 예상과 똑같아 방향이 불분명하면 direction="none". 주문 가능한 돈의 절반을 넣는 거래라 애매하면 confidence 0.6 미만으로 주세요.
- confidence: 발표 뒤 몇 시간~하루 동안 그 방향으로 움직일 확신 0~1.
- 모든 설명은 한국어."""


class FomcCall(BaseModel):
    direction: Literal["bull", "bear", "none"] = Field(description="bull=SOXL, bear=SOXS, none=안 삼")
    confidence: float = Field(description="확신도 0~1")
    summary: str = Field(description="결정 내용 한 줄 (예: '0.25%p 인상, 4.25~4.50%') (한국어)")
    reason: str = Field(description="왜 그 방향인지 한두 문장, 시장 기대와 비교 (한국어)")


def fomc_window(now_et: datetime) -> bool:
    """오늘이 FOMC 결정일이고 발표(14:00 ET) 직전·직후인지."""
    t = now_et.hour * 60 + now_et.minute + now_et.second / 60
    return now_et.date().isoformat() in FOMC_DAYS and 13 * 60 + 59.5 <= t <= 14 * 60 + 10


def fed_items(timeout: float = 5) -> list[dict]:
    """연준 통화정책 보도자료 RSS → [{title, link, ts}]."""
    import xml.etree.ElementTree as xe
    root = xe.fromstring(_get(FED_FEED, timeout))
    out = []
    for it in root.findall(".//item")[:20]:
        title, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
        ts = _ts(it.findtext("pubDate") or "")
        if title and link:
            out.append({"title": title, "link": link, "ts": ts})
    return out


def page_text(url: str, timeout: float = 8, limit: int = 7000) -> str:
    """보도자료 페이지 → 본문 글자만 (성명서는 'Recent indicators' / 'Information received' 쯤부터)."""
    import html as html_
    raw = _get(url, timeout).decode("utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|nav|header|footer)\b.*?</\1>", " ", raw)
    txt = re.sub(r"\s+", " ", html_.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()
    i = min([j for j in (txt.find("Recent indicators"), txt.find("Information received"), txt.find("The Committee")) if j >= 0], default=0)
    return txt[i:i + limit]


def judge_fomc(model: str, title: str, text: str, recent: list[str], client=None) -> tuple[FomcCall, dict]:
    import anthropic
    client = client or anthropic.Anthropic(timeout=40.0, max_retries=1)
    msg = (f"지금 {market_hours.now_et():%Y-%m-%d %H:%M:%S} ET. 방금 나온 연준 보도자료: {title}\n\n성명서 본문:\n{text}\n\n"
           "발표 전 최근 뉴스 제목(시장 기대):\n" + "\n".join(f"- {x}" for x in recent[-40:]))
    resp = client.messages.parse(model=model, max_tokens=1500, system=FOMC_SYSTEM, output_format=FomcCall,
                                 messages=[{"role": "user", "content": msg}])
    if resp.parsed_output is None:
        raise ValueError(f"FOMC 판단 응답 없음 ({resp.stop_reason})")
    u = {"in": resp.usage.input_tokens or 0, "out": resp.usage.output_tokens or 0, "search": 0, "model": model}
    u["usd"] = usage_usd(u, model)
    return resp.parsed_output, u


def all_in_order(live: "Book", sym: str, conf: float, why: str, now: datetime, quote_fn=chart, atr_fn=None) -> str:
    """실계좌 장부에 '주문 가능한 돈 전부' 매수 주문을 건다. 막히면 이유(문자열), 걸리면 ''."""
    if sym in live.s["positions"]:
        return "AI가 이미 사 둔 종목"
    if getattr(live, "no_buy", ""):
        return live.no_buy
    d = quote_fn(sym, "1d", "5m", prepost=True)
    if not d or not d["bars"]:
        return "시세 없음"
    last = d["bars"][-1][4]
    sp = rule_plan(last, (atr_fn or atr_pct)(sym))["stop_pct"]
    live.s["orders"] = [o for o in live.s["orders"] if o["symbol"] != sym]
    live.s["orders"].append({"symbol": sym, "buy_below": round(last * 1.03, 4), "stop": round(last * (1 - sp), 4),
                             "target": round(last * (1 + 2 * sp), 4), "horizon_days": INV_DAYS, "ts": now.isoformat(),
                             "expires": (now + timedelta(hours=6)).isoformat(), "thesis": why, "theme": "FOMC",
                             "confidence": conf, "now": True, "all_in": True, "cash_frac": FOMC_CASH_FRAC})
    live.log("trades.jsonl", {"ts": now.isoformat(), "kind": "queue", "symbol": sym, "confidence": conf,
                              "why": (f"[FOMC 현금 {FOMC_CASH_FRAC:.0%}] " + why)[:100]})
    live.save()
    return ""


def fomc_step(cfg, folder: str, books, now: datetime, items_fn=fed_items, text_fn=page_text, judge=None, quote_fn=chart, atr_fn=None) -> dict | None:
    """연준 보도자료에 새 FOMC 성명서가 있으면: 본문 읽기 → 방향 판단 → 확신 60% 이상이면 SOXL/SOXS 올인 (반대쪽 보유는 매도)."""
    st = news_state(folder)
    done = st.get("fomc_done", [])
    new = [i for i in items_fn() if FOMC_RE.search(i["title"]) and i["link"] not in done
           and (i["ts"] is None or i["ts"] >= now.timestamp() - 30 * 60)]
    if not new:
        return None
    it = new[0]
    t0 = time.time()
    text = text_fn(it["link"])                          # 실패하면 예외 → 다음 확인 때 다시 (done 에 안 넣음)
    recent = [r["t"] for r in sorted(st.get("recent", []), key=lambda r: r["ts"])]
    call, u = (judge or (lambda: judge_fomc(cfg.model, it["title"], text, recent)))()
    st = news_state(folder)
    st["fomc_done"] = (st.get("fomc_done", []) + [it["link"]])[-50:]
    _save_news_state(folder, st)
    sym = {"bull": FOMC_BULL, "bear": FOMC_BEAR}.get(call.direction)
    other = FOMC_BEAR if sym == FOMC_BULL else FOMC_BULL
    head = f"[FOMC] {call.summary}"[:120]
    why = f"{call.summary} · {call.reason}"[:160]
    bought, skip, sold = [], {}, []
    if not sym:
        skip = {"-": "방향 불분명 → 안 삼"}
    elif call.confidence < FOMC_MIN_CONF:
        skip = {sym: f"확신 {call.confidence:.0%} < 기준 {FOMC_MIN_CONF:.0%}"}
    else:
        with LOCK:
            live = books()[1]
            if live is None:
                skip = {sym: "실매매 꺼짐"}
            else:
                sold = mark_news_sells(live, [other], f"FOMC 반대 방향: {why}"[:160], now, min_age_h=0, label="[FOMC]")
                block = all_in_order(live, sym, call.confidence, why, now, quote_fn, atr_fn)
                if block:
                    skip = {sym: block}
                else:
                    live_step(live, now, quote_fn)
                    bought = [sym]
    _log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "alert", "n_heads": 1, "usage": u, "is_event": bool(sym),
                                "headline": head, "confidence": call.confidence, "sec": round(time.time() - t0, 1)})
    _log(folder, "news.jsonl", {"ts": now.isoformat(), "kind": "event", "headline": head, "picks": [sym] if sym else [],
                                "bought": bought, "news_ts": it["ts"], "sec": round(time.time() - t0, 1),
                                "reasons": {sym: f"[FOMC 현금 {FOMC_CASH_FRAC:.0%}] {call.reason}"} if sym else {}, "conf": {sym: call.confidence} if sym else {},
                                "skip": skip, "sold": sold, "fomc": call.model_dump()})
    return {"call": call.model_dump(), "symbol": sym, "bought": bought, "sold": sold, "skip": skip}


def fomc_loop(cfg_fn, stop: threading.Event, live_cfg_fn=None) -> None:
    """웹 서버 백그라운드: FOMC 결정일 발표 직전·직후엔 3초마다, 그 밖의 거래 시간엔 60초마다 연준 보도자료 확인."""
    while not stop.is_set():
        now = market_hours.now_et()
        fast = fomc_window(now)
        try:
            if os.environ.get("ANTHROPIC_API_KEY") and (fast or tradable(now)):
                cfg = cfg_fn()
                folder = os.path.join(cfg.data_dir, "discover")
                r = fomc_step(cfg, folder, lambda: (None, live_book(live_cfg_fn) if live_cfg_fn else None), now)
                if r:
                    log.info("FOMC: %s → %s 매수 %s", r["call"]["summary"], r["symbol"], r["bought"] or r["skip"])
                    beat(cfg.data_dir, "fomc", f"FOMC 판단: {r['call']['summary']} → {r['symbol'] or '안 삼'}"
                         f" (확신 {r['call']['confidence']:.0%}) · 매수 {', '.join(r['bought']) or '안 함'}")
                elif fast:
                    beat(cfg.data_dir, "fomc", "FOMC 발표 대기 · 3초마다 연준 확인 중")
        except Exception as e:
            log.info("FOMC 확인 실패: %s", e)
        stop.wait(FOMC_FAST if fast else FOMC_SLOW)
