from __future__ import annotations

import json
import dataclasses
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx2 as httpx
import pytest

from autostock.brain import ClaudeBrain
from autostock.brokers.kis import KISBroker, KISClient, KISError, KISMarket
from autostock.brokers.paper import PaperBroker
from autostock.config import Settings
from autostock.engine import Engine
from autostock.market_hours import ET
from autostock.models import Bar, Decision, Quote
from autostock.risk import Risk
from autostock.state import DayState, OpenTrade


def dec(action="BUY", symbol="SOXL", conf=0.9, size=100, stop=1.0, take=2.0):
    return Decision(action=action, symbol=symbol, confidence=conf, size_pct=size,
                    stop_loss_pct=stop, take_profit_pct=take, reason="t")


class Market:
    def __init__(self, now):
        self.now, self.px = now, {"SOXL": 30.0, "SOXS": 15.0}

    def quote(self, s):
        return Quote(s, self.px[s], self.px[s])

    def bars(self, s, n=120):
        p = self.px[s]
        return [Bar(self.now - timedelta(minutes=i), p, p, p, p, 1000) for i in range(40, 0, -1)]


class Brain:
    def __init__(self, *ds):
        self.ds, self.snaps = list(ds), []

    def decide(self, snap):
        self.snaps.append(snap)
        return self.ds.pop(0) if self.ds else dec("HOLD", "")


@pytest.fixture
def rig(tmp_path):
    def make(*decisions, at=(11, 0), **over):
        cfg = dataclasses.replace(Settings(), **{"data_dir": str(tmp_path), "decision_interval_sec": 60,
                                                 "fee_pct": 0.0, **over})
        m = Market(datetime(2026, 1, 5, *at, tzinfo=ET))
        brain = Brain(*decisions)
        e = Engine(cfg, m, PaperBroker(slippage_pct=0), brain, clock=lambda: m.now)
        return e, m, brain
    return make


def step(e, m, minutes=1, **px):
    m.now += timedelta(minutes=minutes)
    m.px.update(px)
    e.tick()


def test_buy_then_stop_loss(rig):
    e, m, _ = rig(dec(stop=1.0))
    e.tick()
    assert e.st.open.symbol == "SOXL" and e.st.open.qty == 23       # $714 / $30
    step(e, m, SOXL=29.69)                                           # -1.03%
    assert e.st.open is None and e.st.losses == 1 and e.st.realized_usd < 0
    assert e.broker.position("SOXL") is None


def test_take_profit_and_daily_target_halts(rig):
    e, m, brain = rig(dec(take=9.0), dec(), daily_target_krw=20_000)  # 목표 ≈ $14.3
    e.tick()
    step(e, m, SOXL=30.7)                                            # +$16.1 → 목표 달성
    assert e.st.open is None and e.st.halted == "일일 목표 달성"
    step(e, m, 5)
    assert e.st.open is None and len(brain.snaps) == 1               # 종료 후엔 AI도 안 부름


def test_daily_loss_limit_caps_size_and_halts(rig):
    e, m, _ = rig(dec(stop=2.0), daily_max_loss_krw=7_000, max_stop_loss_pct=2.0)   # 한도 $5
    e.tick()
    assert e.st.open.qty == 8                                        # 5 / (30*2%) = 8주로 축소
    step(e, m, SOXL=29.3)
    assert e.st.halted == "일일 손실 한도" and e.st.realized_usd >= -6


def test_entry_guards(rig):
    for kw, d in [({"at": (9, 32)}, dec()), ({"at": (15, 50)}, dec()),
                  ({}, dec(conf=0.3)), ({}, dec(symbol="TSLA"))]:
        e, _, _ = rig(d, **kw)
        e.tick()
        assert e.st.open is None and "rejected" in e.recent_decisions[-1]


def test_stale_quotes_block_entry(rig):
    e, m, _ = rig(dec())
    m.bars = lambda s, n=120: [Bar(m.now - timedelta(minutes=30), 30, 30, 30, 30, 1)] * 30
    e.tick()
    assert e.st.open is None


def test_flatten_before_close_and_switch_side(rig):
    e, m, _ = rig(dec(), dec(symbol="SOXS"), at=(15, 0))
    e.tick()
    step(e, m)
    assert e.st.open.symbol == "SOXS" and e.st.trades == 1           # SOXL 청산 후 SOXS 진입
    step(e, m, 55)                                                   # 15:56
    assert e.st.open is None and e.st.history[-1]["reason"] == "장 마감 전 강제 청산"


def test_cooldown_after_loss_and_state_persists(rig):
    e, m, _ = rig(dec(stop=1.0), dec(), dec())
    e.tick()
    step(e, m, SOXL=29.6)
    step(e, m, 2)
    assert e.st.open is None and "쿨다운" in e.recent_decisions[-1]["rejected"]
    again = DayState.load(e.state_path)
    assert again.losses == 1 and again.realized_usd == e.st.realized_usd
    assert not again.roll(e.st.date) and again.roll("2026-01-06") and again.trades == 0


def test_fees_reduce_pnl():
    r = Risk(dataclasses.replace(Settings(), fee_pct=0.25))
    t = OpenTrade("SOXL", 10, 30.0, "", 1, 2, r.fee(30.0, 10))
    assert r.unrealized(t, 30.0) == pytest.approx(-1.5)             # 왕복 0.5%


# ── Claude ────────────────────────────────────────────────
def test_claude_brain_request_and_failsafe():
    calls = {}

    def parse(**kw):
        calls.update(kw)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=dec(),
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    b = ClaudeBrain(Settings(), client=client)
    assert b.decide({"a": 1}).action == "BUY"
    assert calls["model"] == "claude-opus-5-5" and calls["output_format"] is Decision
    assert calls["fallbacks"] == "default" and "thinking" not in calls

    def refuse(**kw):
        return SimpleNamespace(stop_reason="refusal", parsed_output=None, usage=None)

    def boom(**kw):
        raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))

    for fn in (refuse, boom):
        client.beta.messages.parse = fn
        assert b.decide({}).action == "HOLD"


def test_decision_schema_accepted_by_sdk():
    """SDK가 Decision 스키마를 구조화 출력용으로 변환할 수 있는지."""
    sent = {}

    def handler(req: httpx.Request):
        import json
        sent.update(json.loads(req.content))
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "text", "text": dec().model_dump_json()}]})

    c = anthropic.Anthropic(api_key="k", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    d = ClaudeBrain(Settings(), client=c).decide({"x": 1})
    assert d.action == "BUY" and d.symbol == "SOXL"
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert sent["output_config"]["effort"] == "medium" and sent["fallbacks"] == "default"

    sent.clear()                                                     # Haiku: fallbacks 없이 일반 엔드포인트
    cfg = dataclasses.replace(Settings(), model="claude-haiku-5-5", effort="high")
    assert ClaudeBrain(cfg, client=c).decide({"x": 1}).action == "BUY"
    assert sent["model"] == "claude-haiku-5-5" and "fallbacks" not in sent
    assert sent["output_config"]["effort"] == "high" and sent["output_config"]["format"]["type"] == "json_schema"


# ── KIS ───────────────────────────────────────────────────
class FakeHTTP:
    """KIS 서버 흉내: 주문하면 2번째 잔고 조회부터 체결된 것으로 보인다."""

    def __init__(self, fill=True):
        self.fill, self.qty, self.pending, self.calls = fill, 0, 0, []

    def _resp(self, j):
        return SimpleNamespace(status_code=200, json=lambda: {"rt_cd": "0", **j}, text="")

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append((url.rsplit("/", 1)[-1], (headers or {}).get("tr_id"), json))
        if url.endswith("tokenP"):
            return self._resp({"access_token": "T", "expires_in": 86400})
        if url.endswith("/order") or url.endswith("/daytime-order"):
            sell = json.get("SLL_TYPE") == "00" or (headers or {}).get("tr_id") == "TTTS6037U"
            self.pending = int(json["ORD_QTY"]) * (-1 if sell else 1)
            return self._resp({"output": {"ODNO": "77"}})
        self.pending = 0
        return self._resp({"output": {}})

    def get(self, url, headers=None, params=None, timeout=None):
        name = url.rsplit("/", 1)[-1]
        self.calls.append((name, headers["tr_id"], params))
        if name == "price":
            return self._resp({"output": {"last": "30.10", "base": "29.00"}})
        if name == "inquire-time-itemchartprice":
            return self._resp({"output2": [
                {"xymd": "20260105", "xhms": "100100", "open": "2", "high": "3", "low": "1", "last": "2.5", "evol": "9"},
                {"xymd": "20260105", "xhms": "100000", "open": "1", "high": "2", "low": "1", "last": "2", "evol": "5"}]})
        if name == "inquire-balance":
            if self.fill and self.pending:
                self.qty, self.pending = self.qty + self.pending, 0
            rows = [{"ovrs_pdno": "SOXL", "ovrs_cblc_qty": str(self.qty), "pchs_avg_pric": "30.15"}] if self.qty else []
            return self._resp({"output1": rows})
        if name == "inquire-asking-price":
            return self._resp({"output2": {}})
        if name == "inquire-present-balance":
            return self._resp(self.present)
        if name == "inquire-ccnl":
            return self._resp({"output": [{"odno": "77", "ft_ccld_unpr3": "30.05"}]})
        if name == "inquire-nccs":
            return self._resp({"output": [{"pdno": "SOXL", "sll_buy_dvsn_cd": "02", "nccs_qty": "5", "ft_ord_unpr3": "30.90", "odno": "77"},
                                          {"pdno": "EROC", "sll_buy_dvsn_cd": "01", "nccs_qty": "0", "ft_ord_unpr3": "7", "odno": "78"}]})
        raise AssertionError(name)


@pytest.fixture
def kis(tmp_path, monkeypatch):
    monkeypatch.setattr("autostock.brokers.kis.time.sleep", lambda s: None)

    def make(env="demo", fill=True):
        c = KISClient("key123456", "sec", env, str(tmp_path))
        c.http = FakeHTTP(fill)
        return c, KISBroker(c, "12345678", fill_timeout=0.05)
    return make


def test_kis_market_parsing(kis):
    c, _ = kis()
    m = KISMarket(c)
    assert m.quote("SOXL") == Quote("SOXL", 30.10, 29.00)
    bars = m.bars("SOXL")
    assert [b.close for b in bars] == [2.0, 2.5] and bars[0].ts.hour == 10
    assert c.http.calls[1][2]["EXCD"] == "AMS"


@pytest.mark.parametrize("env,buy_tr,sell_tr", [("demo", "VTTT1002U", "VTTT1001U"),
                                                ("real", "TTTT1002U", "TTTT1006U")])
def test_kis_order_round_trip(kis, env, buy_tr, sell_tr):
    c, b = kis(env)
    f = b.buy("SOXL", 5, 30.0)
    assert (f.qty, f.price) == (5, 30.15)                           # 잔고 평균단가
    f = b.sell("SOXL", 5, 30.0)
    assert (f.qty, f.price) == (5, 30.05)                           # 체결내역 단가
    orders = [x for x in c.http.calls if x[0] == "order"]
    assert [o[1] for o in orders] == [buy_tr, sell_tr]
    assert orders[0][2]["OVRS_ORD_UNPR"] == "30.09" and orders[0][2]["OVRS_EXCG_CD"] == "AMEX"
    assert orders[1][2]["OVRS_ORD_UNPR"] == "29.91" and orders[1][2]["SLL_TYPE"] == "00"


def test_kis_unfilled_order_is_cancelled(kis):
    c, b = kis(fill=False)
    assert b.buy("SOXL", 5, 30.0) is None
    cancel = [x for x in c.http.calls if x[0] == "order-rvsecncl"]
    assert cancel and cancel[0][1] == "VTTT1004U" and cancel[0][2]["ORGN_ODNO"] == "77"


def test_kis_unconfirmed_order_is_reported_as_sent(kis):
    """체결 확인 전에 취소를 요청해도 증권사에 주문이 남아 나중에 체결될 수 있다 → 'sent' 로 알려 다시 주문하지 않게 한다."""
    from autostock import discover as dc
    c, b = kis("real", fill=False)
    tr = dc.kis_trader(b, quote_fn=lambda *a, **k: {"meta": {"exchangeName": "NMS"}, "bars": []})
    assert tr("buy", "SOXL", 5, 30.0) is None and tr.sent and b.order_state == "sent"
    assert b.open_orders() == [{"symbol": "SOXL", "side": "buy", "qty": 5, "price": 30.9, "odno": "77"}]
    assert tr.account()["open"][0]["symbol"] == "SOXL"
    orig = c.call
    def reject(method, path, tr_id, body):
        if method == "POST" and path.endswith("order"):
            raise KISError("APBK0918 거절")
        return orig(method, path, tr_id, body)
    c.call = reject
    assert tr("buy", "SOXL", 5, 30.0) is None and not tr.sent and b.order_state == "rejected"   # 거절 = 주문 없음 → 다시 시도해도 됨
    assert "APBK0918" in tr.last_error


def test_run_exit_modes(rig):
    e, m, _ = rig(at=(16, 5))
    assert e.run(exit_when_closed=True) == "closed"                  # 장 종료 후
    e, m, _ = rig(at=(5, 0))
    assert e.run(exit_when_closed=True) == "closed"                  # 개장 4시간 반 전
    e, m, _ = rig(at=(11, 0))
    e.sleep = lambda s: None
    assert e.run(max_minutes=1e-9, exit_when_closed=True) == "handoff"


def test_kis_credential_profiles(monkeypatch):
    from autostock import config
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    for k in ("KIS_APP_KEY", "KIS_APP_SECRET", "KIS_ENV", "KIS_REAL_APP_KEY", "KIS_DEMO_APP_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("KIS_REAL_APP_KEY", "R")
    monkeypatch.setenv("KIS_REAL_APP_SECRET", "RS")
    monkeypatch.setenv("KIS_DEMO_APP_KEY", "D")
    monkeypatch.setenv("KIS_DEMO_APP_SECRET", "DS")
    monkeypatch.setenv("KIS_DEMO_ACCOUNT_NO", "50001234")
    c = config.load()
    assert c.kis_real.ok and c.kis_real.app_key == "R" and c.kis_real.env == "real"
    assert c.kis_demo.app_key == "D" and c.kis_demo.account_no == "50001234"
    monkeypatch.delenv("KIS_DEMO_APP_KEY")                 # 예전 방식도 인식
    monkeypatch.setenv("KIS_APP_KEY", "OLD")
    monkeypatch.setenv("KIS_APP_SECRET", "S")
    monkeypatch.setenv("KIS_ENV", "demo")
    c = config.load()
    assert c.kis_demo.app_key == "OLD" and c.kis_real.app_key == "R"


def test_kis_retries_on_rate_limit(kis):
    c, _ = kis()
    real_get, n = c.http.get, {"n": 0}

    def flaky(url, **kw):
        n["n"] += 1
        if n["n"] <= 2:
            return SimpleNamespace(status_code=500, text="", json=lambda: {
                "rt_cd": "1", "msg_cd": "EGW00201", "msg1": "초당 거래건수를 초과하였습니다."})
        return real_get(url, **kw)

    c.http.get = flaky
    assert KISMarket(c).quote("SOXL").last == 30.10 and n["n"] == 3


def test_web_page_renders_and_escapes(rig):
    from autostock import web
    e, m, _ = rig(dec(stop=1.0))
    e.tick()
    e.st.open = None
    e._journal("decision", action="HOLD", symbol="", confidence=0.5, reason="<script>x</script>")
    cfg = e.cfg
    page = web.render(cfg, "paper", "tok")
    assert "AI 판단 기록" in page and "&lt;script&gt;" in page and "<script>x" not in page
    assert "아직 기록이 없습니다" in web.render(cfg, "live", "tok")


def test_preflight_gates_real_order_modes(rig, monkeypatch):
    import os
    e, m, brain = rig(dec(), mode="live", modes=("kis-demo", "live"))
    e.tick()                                                         # 실계좌 테스트(1주 왕복) 후 매매 시작
    assert os.path.exists(e._ok_file("live")) and e.st.open and e.st.open.qty > 1

    e2, m2, brain2 = rig(dec(), mode="kis-demo", modes=("kis-demo",))
    assert not os.path.exists(e2._ok_file("kis-demo"))
    e2.broker.buy = lambda *a: None                                  # 매수 미체결
    e2.tick()
    assert e2.st.halted == "" and e2.st.test_attempts == 1 and not brain2.snaps
    step(e2, m2)
    assert e2.st.test_attempts == 2 and e2.st.halted == ""           # 1분 뒤 재시도
    e2.st.test_attempts = 199
    step(e2, m2)
    assert e2.st.halted == "주문 테스트 반복 실패"
    from autostock import web
    assert "주문 테스트 실패" in web.render(e2.cfg, "kis-demo", "t")
    assert e2.st.roll("2026-01-06") and e2.st.halted == "" and e2.st.test_attempts == 0


def test_snapshot_includes_sector_context(rig):
    e, m, brain = rig(context=("NVDA", "SOXX", "AMD", "BROKEN"), context_bars=2)
    m.px.update(NVDA=180.0, SOXX=250.0, AMD=160.0)
    e.tick()
    sec = brain.snaps[0]["sector"]
    assert set(sec) == {"NVDA", "SOXX", "AMD"}                       # 실패한 종목은 빠지고 판단은 계속
    assert "ret_15m_pct" in sec["NVDA"] and "ret_15m_pct" not in sec["AMD"]


def test_trailing_stop_locks_in_gain(rig):
    e, m, _ = rig(dec(stop=1.5, take=9.0))
    e.tick()
    assert e.st.open.trail_pct == 0.6                                # ATR 0 → 최소폭
    step(e, m, SOXL=30.12)                                           # +0.4%: 아직 발동 조건 전
    step(e, m, SOXL=29.95)
    assert e.st.open is not None                                     # 고점 수익이 추적폭 미만이면 그냥 보유
    step(e, m, SOXL=30.45)                                           # +1.5% 고점
    assert e.st.open.peak_price == 30.45
    step(e, m, SOXL=30.25)                                           # 고점 대비 -0.66%
    assert e.st.open is None and "추적 손절" in e.st.history[-1]["reason"] and e.st.realized_usd > 0


def test_price_move_and_exit_trigger_extra_decisions(rig):
    e, m, brain = rig(decision_interval_sec=600, surge_pct=1.0)
    e.tick()                                                         # 첫 판단 (HOLD)
    step(e, m, SOXL=30.1)
    assert len(brain.snaps) == 1                                     # 주기 전, 움직임 작음
    step(e, m, SOXL=30.4)                                            # 직전 판단 대비 +1.3%
    assert len(brain.snaps) == 2 and brain.snaps[1]["trigger"] == "price_move"

    e, m, brain = rig(dec(stop=1.0), dec(symbol="SOXS"), decision_interval_sec=600)
    e.tick()
    step(e, m, SOXL=29.6)                                            # 손절
    step(e, m)                                                       # 바로 다음 틱에 AI 호출 → 반대 종목 진입
    assert brain.snaps[1]["trigger"] == "after_exit" and e.st.open.symbol == "SOXS"


def test_old_state_file_still_loads(tmp_path):
    import json
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"date": "2026-01-05", "realized_usd": 1.0, "trades": 1, "wins": 1, "losses": 0,
                             "consecutive_losses": 0, "last_loss_ts": "", "halted": "", "history": [],
                             "open": {"symbol": "SOXL", "qty": 3, "entry_price": 30.0, "entry_ts": "x",
                                      "stop_pct": 2.0, "take_pct": 3.0, "buy_fee": 0.1}}))
    st = DayState.load(str(p))
    assert st.open.trail_pct == 0 and st.last_loss_symbol == ""


def test_sessions_regular_and_day(monkeypatch):
    from autostock import market_hours as mh
    from zoneinfo import ZoneInfo
    K = ZoneInfo("Asia/Seoul")
    monkeypatch.setattr(mh, "ENABLED", ("regular", "day"))
    at = lambda *a: datetime(*a, tzinfo=K)                           # noqa: E731
    s = mh.current(at(2026, 11, 23, 10, 30))                         # 월요일 낮 (겨울)
    assert s.name == "day" and s.key == "2026-11-23D"
    assert mh.minutes_since_open(at(2026, 11, 23, 10, 30)) == 30
    assert mh.current(at(2026, 11, 23, 9, 59)) is None
    assert mh.current(at(2026, 11, 23, 17, 14)).name == "day"        # 03:14 ET
    assert mh.current(at(2026, 11, 23, 17, 16)) is None
    r = mh.current(at(2026, 11, 23, 23, 45))
    assert r.name == "regular" and r.key == "2026-11-23"
    assert mh.current(at(2026, 11, 28, 11, 0)) is None               # 토요일
    assert mh.current(at(2026, 7, 6, 16, 14)).name == "day"          # 여름: 03:14 EDT
    assert mh.current(at(2026, 7, 6, 16, 16)) is None
    assert mh.next_open(at(2026, 11, 23, 17, 30)).astimezone(K).hour == 23
    monkeypatch.setattr(mh, "ENABLED", ("regular",))
    assert mh.current(at(2026, 11, 23, 10, 30)) is None


def test_kis_daytime_uses_separate_order_api(kis, monkeypatch):
    from autostock.brokers import kis as k
    monkeypatch.setattr(k, "_is_day", lambda: True)
    monkeypatch.setattr(k, "_extended", lambda: True)
    c, b = kis("real")
    f = b.buy("SOXL", 1, 30.0)
    assert f.qty == 1
    order = next(x for x in c.http.calls if x[0] == "daytime-order")
    assert order[1] == "TTTS6036U" and "SLL_TYPE" not in order[2] and order[2]["OVRS_ORD_UNPR"] == "30.15"
    KISMarket(c).quote("NVDA")
    assert c.http.calls[-1][2]["EXCD"] == "BAQ"
    KISMarket(c).quote("SOXL")
    assert c.http.calls[-1][2]["EXCD"] == "BAA"
    c2, b2 = kis("demo")
    with pytest.raises(k.KISError):
        b2.buy("SOXL", 1, 30.0)                                      # 모의투자는 주간거래 불가


def test_day_session_has_separate_day_state_and_order_test(rig, monkeypatch):
    import os
    from autostock import market_hours as mh
    monkeypatch.setattr(mh, "ENABLED", ("regular", "day"))
    e, m, _ = rig(dec(), mode="live", modes=("live",), at=(22, 0))  # 22:00 ET 일요일밤 = 월요일 12:00 KST
    m.now = datetime(2026, 1, 4, 22, 0, tzinfo=ET)
    open(e._ok_file("live"), "w").close()                            # 정규장 테스트 통과 상태여도
    e.tick()
    assert e.st.date == "2026-01-05D"
    assert os.path.exists(e._ok_file("live", "day")) and e.st.open   # 주간거래는 따로 테스트 후 진입


def test_kis_limit_follows_the_book_within_a_cap(kis):
    c, b = kis("real")
    b.book = lambda s: (29.90, 30.20)                                # 호가가 현재가 여유(30.09)보다 멀다
    assert b._limit("buy", "SOXL", 30.0) == 30.20 and b._limit("sell", "SOXL", 30.0) == 29.90
    b.book = lambda s: (28.0, 32.0)                                  # 너무 벌어지면 상한(0.8%)까지만
    assert b._limit("buy", "SOXL", 30.0) == 30.24 and b._limit("sell", "SOXL", 30.0) == 29.76
    b.book = lambda s: None
    assert b._limit("buy", "SOXL", 30.0) == 30.09
    assert KISMarket(c).book("SOXL") is None                         # 응답에 호가가 없으면 None


def test_premarket_session(monkeypatch):
    from autostock import market_hours as mh
    from zoneinfo import ZoneInfo
    K = ZoneInfo("Asia/Seoul")
    monkeypatch.setattr(mh, "ENABLED", ("regular", "day", "pre"))
    s = mh.current(datetime(2026, 11, 23, 18, 30, tzinfo=K))
    assert s.name == "pre" and s.key == "2026-11-23P"
    assert mh.current(datetime(2026, 11, 23, 23, 26, tzinfo=K)) is None      # 정규장 직전 5분은 비움
    assert mh.current(datetime(2026, 11, 23, 23, 31, tzinfo=K)).name == "regular"
    assert mh.current(datetime(2026, 11, 23, 17, 30, tzinfo=K)) is None


def test_account_requirement_rejection_halts_session(rig):
    e, m, brain = rig(dec(), mode="live", modes=("live",))

    def reject(*a):
        raise RuntimeError("[APBK1681] 해당종목은 기본예탁금 충족한 계좌만 매수주문가능합니다")
    e.broker.buy = reject
    e.tick()
    assert e.st.halted == "계좌 요건 미충족으로 주문 거절" and e.st.test_attempts == 1
    step(e, m, 5)
    assert e.st.test_attempts == 1 and not brain.snaps               # 같은 세션에서는 더 두드리지 않음


def test_single_symbol_long_only_mode(monkeypatch, rig):
    from autostock import config
    from autostock.brokers import kis as k
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    monkeypatch.setenv("BULL_SYMBOL", "nvda")
    monkeypatch.setenv("BEAR_SYMBOL", "NONE")
    c = config.load()
    assert c.symbols == ("NVDA",) and "NVDA" not in c.context and "SOXX" in c.context
    assert k.EXCD_ORDER["NVDA"] == "NASD" and k.EXCD_ORDER["SOXL"] == "AMEX" and k.EXCD_ORDER["TSM"] == "NYSE"
    b = ClaudeBrain(c, client=SimpleNamespace())
    assert "NVDA" in b.system and "매수만 가능" in b.system and "{" not in b.system

    e, m, brain = rig(dec(symbol="NVDA", stop=1.0), bull="NVDA", bear="", capital_krw=400_000)
    m.px["NVDA"] = 130.0
    e.tick()
    assert e.st.open.symbol == "NVDA" and e.st.open.qty == 2          # $285 / $130
    assert list(brain.snaps[0]["market"]) == ["NVDA"]
    e2, m2, _ = rig(dec(symbol="NVDA"), bull="NVDA", bear="", capital_krw=170_000,
                    data_dir=e.cfg.data_dir + "/b")                  # 17만원으로는 1주도 못 삼
    m2.px["NVDA"] = 130.0
    e2.tick()
    assert e2.st.open is None and "수량 0" in e2.recent_decisions[-1]["rejected"]


def test_per_mode_overrides(monkeypatch):
    from autostock import config
    monkeypatch.setattr(config, "load_dotenv", lambda: None)
    for k, v in {"MODE": "paper,kis-demo,live", "BULL_SYMBOL": "NVDA", "BEAR_SYMBOL": "NONE", "CAPITAL_KRW": "170000",
                 "DEMO__BULL_SYMBOL": "SOXL", "DEMO__BEAR_SYMBOL": "SOXS", "DEMO__CAPITAL_KRW": "1000000",
                 "PAPER__BULL_SYMBOL": "SOXL", "PAPER__BEAR_SYMBOL": "SOXS", "PAPER__STYLE": "aggressive",
                 "PAPER__DECISION_INTERVAL_SEC": "60"}.items():
        monkeypatch.setenv(k, v)
    live, demo, paper = config.load("live"), config.load("kis-demo"), config.load("paper")
    assert live.symbols == ("NVDA",) and live.capital_krw == 170000 and live.style == "normal"
    assert demo.symbols == ("SOXL", "SOXS") and demo.capital_krw == 1000000 and demo.decision_interval_sec == 180
    assert paper.style == "aggressive" and paper.decision_interval_sec == 60 and paper.capital_krw == 170000
    assert config.load().mode == "paper" and live.modes == ("paper", "kis-demo", "live")
    assert "초단타(스캘핑) 모드" in ClaudeBrain(paper, client=SimpleNamespace()).system
    assert "초단타(스캘핑) 모드" not in ClaudeBrain(demo, client=SimpleNamespace()).system


def test_order_test_symbol_and_rehalt_clears_when_symbol_changes(rig):
    e, m, _ = rig(mode="live", modes=("live",), order_test_symbol="INTC")
    m.px["INTC"] = 25.0
    e.st.halted, e.st.test_symbol = "계좌 요건 미충족으로 주문 거절", "SOXL"
    bought = []
    orig = e.broker.buy
    e.broker.buy = lambda s, q, p: bought.append((s, q)) or orig(s, q, p)
    e.tick()
    assert bought[0] == ("INTC", 1) and e.st.halted == "" and e.st.test_symbol == "INTC"
    import os
    assert os.path.exists(e._ok_file("live")) and e.broker.position("INTC") is None


def test_order_test_can_buy_and_hold(rig):
    e, m, brain = rig(mode="live", modes=("live",), bull="INTC", bear="", order_test_sell=False)
    m.px["INTC"] = 25.0
    e.tick()
    assert e.broker.position("INTC").qty == 1                        # 팔지 않고 보유
    assert e.st.open.symbol == "INTC" and e.st.open.qty == 1 and e.st.open.entry_price == 25.0
    step(e, m, INTC=24.4)                                            # -2.4% → 기본 손절로 관리됨
    assert e.st.open is None


def test_halt_is_reevaluated_with_new_settings(tmp_path):
    st = DayState(date="2026-01-05", consecutive_losses=4, losses=4, realized_usd=-3.0, halted="4연속 손실")
    st.save(str(tmp_path / "state_paper.json"))
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), max_consecutive_losses=100)
    e = Engine(cfg, Market(datetime(2026, 1, 5, 11, 0, tzinfo=ET)), PaperBroker(), Brain())
    assert e.st.halted == "" and DayState.load(e.state_path).halted == ""
    st.halted, st.realized_usd = "일일 목표 달성", 80.0                # 여전히 해당되면 유지
    st.save(str(tmp_path / "state_paper.json"))
    e = Engine(cfg, Market(datetime(2026, 1, 5, 11, 0, tzinfo=ET)), PaperBroker(), Brain())
    assert e.st.halted == "일일 목표 달성"


def test_scalp_exits(rig):
    e, m, _ = rig(dec(stop=1.0, take=3.0), take_profit_max_pct=1.2, max_hold_min=8)
    e.tick()
    assert e.st.open.take_pct == 1.2                                 # 익절 상한
    step(e, m, 9)                                                    # 9분 동안 제자리
    assert e.st.open is None and "시간 청산" in e.st.history[-1]["reason"]

    r = Risk(dataclasses.replace(Settings(), fee_pct=0.25))
    t = OpenTrade("SOXL", 10, 30.0, "2026-01-05T11:00:00-05:00", 1.0, 5.0, 0.0, 30.18, 0.3)
    st = DayState(open=t)
    now = datetime(2026, 1, 5, 11, 1, tzinfo=ET)
    assert r.exit_reason(st, now, 30.08) == ""                       # 고점 +0.6%: 수수료 감안 전이라 미발동
    t.peak_price = 30.27                                             # 고점 +0.9%
    assert "추적 손절" in r.exit_reason(st, now, 30.17)              # 고점에서 -0.33% → 청산, 여전히 +0.57%


def test_indicators_entry_timing_fields():
    from autostock import indicators
    bars = [Bar(datetime(2026, 1, 5, 10, i, tzinfo=ET), p, p, p, p, 1) for i, p in enumerate([30.0] * 20 + [30.6])]
    s = indicators.summarize(bars)
    assert s["ret_1m_pct"] == 2.0 and s["ext_ema9_pct"] > 1.5


def test_kis_get_retries_after_dropped_connection(kis):
    import requests
    c, _ = kis()
    real_get, n = c.http.get, {"n": 0}

    def drop_once(url, **kw):
        n["n"] += 1
        if n["n"] == 1:
            raise requests.ConnectionError("Remote end closed connection without response")
        return real_get(url, **kw)
    c.http.get = drop_once
    fake = c.http
    orig_session = requests.Session
    requests.Session = lambda: fake                                  # 재연결 시 같은 가짜 서버 사용
    try:
        assert KISMarket(c).quote("SOXL").last == 30.10 and n["n"] == 2
    finally:
        requests.Session = orig_session


class OrbMarket:
    """개장 후 20분 동안 SOXL 29.5~30.5 범위, 그 뒤 가격을 테스트가 정한다. 1분봉은 끝난 봉만 준다."""
    def __init__(self, now):
        self.now, self.px = now, {"SOXL": 30.0, "SOXS": 15.0, "NVDA": 130.0, "SOXX": 250.0}
        self.opens = {"NVDA": 129.0, "SOXX": 248.0}
        self.after = []                                              # 20분 이후 봉 종가

    def quote(self, s):
        return Quote(s, self.px[s], self.px[s])

    def bars(self, s, n=120):
        o = self.now.replace(hour=9, minute=30, second=0, microsecond=0)
        out = []
        for k in range(int((self.now - o).total_seconds() // 60)):
            ts = o + timedelta(minutes=k)
            if s == getattr(self, "bars_sym", "SOXL"):
                c = (30.5 if k % 2 else 29.5) if k < 20 else (self.after[k - 20] if k - 20 < len(self.after) else self.px[s])
                out.append(Bar(ts, c, c, c, c, 1000))
            else:
                p0 = self.opens.get(s, self.px[s])
                out.append(Bar(ts, p0 if k == 0 else self.px[s], self.px[s], self.px[s], self.px[s], 1000))
        return out[-n:]


@pytest.fixture
def orb_rig(tmp_path):
    def make(**over):
        cfg = dataclasses.replace(Settings(), **{"data_dir": str(tmp_path), "strategy": "orb", "fee_pct": 0.0,
                                                 "max_stop_loss_pct": 1.5, "take_profit_max_pct": 10, **over})
        m = OrbMarket(datetime(2026, 1, 5, 9, 50, 30, tzinfo=ET))
        brain = Brain(dec("HOLD", ""))
        return Engine(cfg, m, PaperBroker(slippage_pct=0), brain, clock=lambda: m.now), m, brain
    return make


def test_orb_enters_on_breakout_with_peers(orb_rig):
    e, m, brain = orb_rig()
    e.tick()
    assert e.orb["2026-01-05"]["hh"] == 30.5 and e.st.open is None and "돌파 대기" in e.orb_status
    m.after = [30.8]
    m.px["SOXL"] = 30.8
    m.now += timedelta(minutes=1)
    e.tick()                                                         # 9:51 — 9:50 봉 종가 30.8 > 30.5
    t = e.st.open
    assert t.symbol == "SOXL" and t.stop_pct == 1.5 and t.take_pct == 10 and t.trail_pct == 3
    assert brain.snaps and brain.snaps[0]["trigger"] == "orb_entry_review"
    import json
    ev = [json.loads(x) for x in open(e.log_path)]
    assert any(x.get("review") and x["action"] == "AGREE" for x in ev)


def test_orb_requires_peer_agreement_and_window(orb_rig):
    e, m, _ = orb_rig()
    m.opens["NVDA"] = 131.0                                          # 엔비디아는 개장가보다 아래
    m.after, m.px["SOXL"] = [30.8], 30.8
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and "동조 안 됨" in e.orb_status and "NVDA" in e.orb_status

    e2, m2, _ = orb_rig(orb_window_min=15, data_dir=e.cfg.data_dir + "/b")
    m2.after, m2.px["SOXL"] = [30.8], 30.8
    m2.now += timedelta(minutes=1)
    e2.tick()
    assert e2.st.open is None and "마감" in e2.orb_status


def test_orb_downside_buys_bear_and_respects_max_trades(orb_rig):
    e, m, _ = orb_rig(orb_max_trades=1)
    m.opens.update(NVDA=131.0, SOXX=251.0)                           # 동조 종목도 하락
    m.after, m.px["SOXL"] = [29.2], 29.2
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open.symbol == "SOXS"
    m.px["SOXS"] = 14.7                                              # -2% → 손절
    m.now += timedelta(seconds=10)
    e.tick()
    assert e.st.open is None and e.st.trades == 1
    m.after.append(29.0)
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and "모두 사용" in e.orb_status


def test_round_trips_pair_buys_and_sells():
    from autostock import webdata
    ev = [{"kind": "buy", "symbol": "SOXL", "qty": 10, "price": 30.0, "ts": "2026-01-05T10:00:00-05:00", "reason": "a"},
          {"kind": "decision", "action": "HOLD"},
          {"kind": "sell", "symbol": "SOXL", "qty": 4, "price": 31.0, "ts": "2026-01-05T10:10:00-05:00", "pnl_usd": 3.7},
          {"kind": "sell", "symbol": "SOXL", "qty": 6, "price": 29.0, "ts": "2026-01-05T10:30:00-05:00", "pnl_usd": -6.4},
          {"kind": "buy", "symbol": "SOXS", "qty": 5, "price": 15.0, "ts": "2026-01-05T11:00:00-05:00"},
          {"kind": "sell", "symbol": "INTC", "qty": 1, "price": 25.0, "ts": "2026-01-05T11:05:00-05:00", "pnl_usd": 0.1}]
    trips, still = webdata.round_trips(ev, 0.25)
    assert [(t["symbol"], t["qty"], t["buy_px"], t["sell_px"]) for t in trips] == \
        [("SOXL", 4, 30.0, 31.0), ("SOXL", 6, 30.0, 29.0), ("INTC", 1, None, 25.0)]
    assert trips[0]["hold_min"] == 10 and trips[1]["hold_min"] == 30
    assert trips[0]["buy_amt"] == 120 and round(trips[0]["fees"], 4) == round((120 + 124) * 0.0025, 4)
    assert trips[0]["pnl"] == 3.7 and trips[2]["pct"] is None
    assert still == [{"symbol": "SOXS", "qty": 5, "price": 15.0, "ts": "2026-01-05T11:00:00-05:00", "reason": ""}]


def test_bar_store_merges_and_chart_payload(tmp_path, monkeypatch):
    from autostock import market_hours, webdata
    store = webdata.BarStore(str(tmp_path / "bars.json"))
    d0 = datetime.now(ET) - timedelta(days=1)                        # 저장소는 4일 지난 봉을 지우므로 최근 평일 사용
    while d0.weekday() >= 5:
        d0 -= timedelta(days=1)
    t0 = d0.replace(hour=9, minute=30, second=0, microsecond=0)
    store.merge("SOXL", [Bar(t0 + timedelta(minutes=i), 30, 30.2, 29.9, 30 + i / 100, 100) for i in range(5)])
    store.merge("SOXL", [Bar(t0 + timedelta(minutes=i), 30, 30.2, 29.9, 31, 100) for i in range(3, 8)])
    store.save()
    again = webdata.BarStore(str(tmp_path / "bars.json"))
    bars = again.get("SOXL", 0)
    assert len(bars) == 8 and bars[3][4] == 31                       # 같은 분은 새 값으로 덮어씀
    monkeypatch.setattr(market_hours, "now_et", lambda: t0 + timedelta(minutes=8))
    monkeypatch.setattr(webdata, "market", lambda cfg: None)
    state = {"open": {"symbol": "SOXL", "qty": 10, "entry_price": 30.0, "entry_ts": t0.isoformat(), "stop_pct": 1.5,
                      "take_pct": 10.0, "buy_fee": 0, "peak_price": 31.2, "trail_pct": 3.0}}
    ev = [{"kind": "buy", "symbol": "SOXL", "qty": 10, "price": 30.0, "ts": (t0 + timedelta(minutes=1)).isoformat()}]
    d = webdata.chart(Settings(), "paper", "SOXL", 0, again, state, {"orb": {"hh": 30.5, "ll": 29.5, "symbol": "SOXL"}}, ev)
    assert len(d["bars"]) == 8 and d["vwap"][0] is not None and d["range"] == [29.5, 30.5]
    kinds = {x["k"]: x["v"] for x in d["lines"]}
    assert kinds["stop"] == 29.55 and kinds["take"] == 33.0 and kinds["trail"] == 30.264  # 고점 +4% → 청산선 31.2×0.97
    assert d["marks"][0]["k"] == "buy" and d["marks"][0]["q"] == 10
    assert webdata.chart(Settings(), "paper", "TSLA", 0, again, state, None, ev)["error"]


def test_kis_holdings_merge_and_page_renders(kis, tmp_path):
    from autostock import web, webdata
    c, b = kis("real")
    c.http.qty = 3
    h = b.holdings()
    assert h[0]["symbol"] == "SOXL" and h[0]["qty"] == 3 and h[0]["avg"] == 30.15
    assert [x[2]["OVRS_EXCG_CD"] for x in c.http.calls if x[0] == "inquire-balance"] == ["NASD"]   # 실전은 미국 전체 한 번
    c2, b2 = kis("demo")
    c2.http.qty = 2
    assert len(b2.holdings()) == 1
    assert [x[2]["OVRS_EXCG_CD"] for x in c2.http.calls if x[0] == "inquire-balance"] == ["NASD", "NYSE", "AMEX"]
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), modes=("paper",))
    webdata._acct_cache.clear()
    assert webdata.account(cfg, "live", None, None).get("loading")             # 아직 조회 전이면 기다리지 않고 바로 반환
    webdata._acct_cache["live"] = {"source": "x", "holdings": [{"symbol": "INTC", "qty": 2, "avg": 50.0}], "at": 0}
    acct = webdata.account(cfg, "live", {"open": {"symbol": "INTC", "qty": 2}}, None)
    assert acct["holdings"][0]["bot"] and "mismatch" not in acct
    assert "불러오는 중" in web.render(dataclasses.replace(cfg, modes=("live",)), "kis-demo", "t")
    page = web.render(cfg, "paper", "t")
    assert "보유 종목 없음" in page and 'id=chart' in page and "</main>" in page


def test_afterhours_session_and_per_session_strategy(monkeypatch, tmp_path):
    from autostock import market_hours as mh
    from zoneinfo import ZoneInfo
    K = ZoneInfo("Asia/Seoul")
    monkeypatch.setattr(mh, "ENABLED", ("regular", "pre", "post", "day"))
    s = mh.current(datetime(2026, 11, 24, 7, 0, tzinfo=K))          # 화 07:00 KST = 월 17:00 ET
    assert s.name == "post" and s.key == "2026-11-23A"
    assert mh.current(datetime(2026, 11, 24, 9, 58, tzinfo=K)) is None
    assert mh.current(datetime(2026, 11, 24, 10, 1, tzinfo=K)).name == "day"
    assert mh.session_of("2026-11-23T17:00:00-05:00") == "post" and mh.session_of("2026-11-23T10:00:00-05:00") == "regular"
    assert mh.last_session(datetime(2026, 11, 24, 9, 58, tzinfo=K)).name == "post"

    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", ext_strategy="ai",
                              sessions=("regular", "pre", "post", "day"))
    m = Market(datetime(2026, 1, 5, 17, 0, tzinfo=ET))               # 애프터마켓
    brain = Brain(dec())
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), brain, clock=lambda: m.now)
    e.tick()
    assert brain.snaps and brain.snaps[0]["session"] == "us_afterhours" and e.st.open   # Claude 가 판단해 진입
    m2 = Market(datetime(2026, 1, 5, 11, 0, tzinfo=ET))              # 정규장은 규칙 전략
    e2 = Engine(dataclasses.replace(cfg, data_dir=str(tmp_path / "b")), m2, PaperBroker(), Brain(dec()), clock=lambda: m2.now)
    assert e2._strategy(m2.now) == "orb" and e._strategy(m.now) == "ai"
    b = ClaudeBrain(cfg, client=SimpleNamespace())
    assert "규칙 전략 검토 모드" in b.review_system and "규칙 전략 검토 모드" not in b.system


def test_order_test_shared_between_regular_and_extended(rig):
    import os
    e, m, _ = rig(mode="live", modes=("live",))
    with open(e._ok_file("live", "pre"), "w") as f:                 # 프리마켓에서 같은 종목으로 통과했으면
        f.write("2026-11-20T05:00:00-05:00 SOXL")
    assert e.preflight(m.now) and not os.path.exists(e._ok_file("live"))   # 정규장은 다시 안 함
    assert e._test_passed("live", "pre", "SOXL") and not e._test_passed("live", "pre", "INTC")
    with open(e._ok_file("live", "pre"), "w") as f:                 # 예전 형식(종목 없음) = 인텔 때 통과 → 다시 확인
        f.write("2026-11-20T05:00:00-05:00")
    assert not e._test_passed("live", "pre", "SOXL")


def test_orb_long_only_skips_downside(orb_rig):
    e, m, _ = orb_rig(bull="INTC", bear="", orb_peers=("SOXX",))
    m.px["INTC"] = 30.0
    m.bars_sym = "INTC"
    m.opens["SOXX"] = 251.0
    m.after, m.px["INTC"] = [29.2], 29.2
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None


def test_activity_log_once_per_minute(orb_rig, rig):
    import json
    from autostock import web, webdata
    e, m, _ = orb_rig()
    e.tick()
    m.now += timedelta(seconds=20)
    e.tick()                                                         # 같은 분: 추가 기록 없음
    m.after, m.px["SOXL"] = [30.8], 30.8
    m.now += timedelta(minutes=1)
    e.tick()
    acts = [json.loads(x) for x in open(e.act_path)]
    assert len(acts) == 2 and "돌파 대기" in acts[0]["msg"] and "범위 $29.50~$30.50" in acts[0]["msg"]
    assert acts[1]["msg"].startswith("보유 SOXL") and acts[1]["strategy"] == "개장 범위 돌파"
    assert [a["msg"] for a in webdata.activity(e.cfg, "paper", 1)] == [acts[1]["msg"]]
    assert "활동 로그" in web.render(e.cfg, "paper", "t")

    e2, m2, _ = rig(data_dir=e.cfg.data_dir + "/ai")                 # AI 전략: 다음 판단 시각과 직전 판단
    e2.tick()
    m2.now += timedelta(minutes=1)
    e2.tick()
    last = json.loads(open(e2.act_path).read().splitlines()[-1])
    assert "현금 대기" in last["msg"] and "다음 판단" in last["msg"] and "직전 판단" in last["msg"]


def test_polls_faster_while_holding(rig):
    e, m, _ = rig(dec(), tick_sec=10, hold_tick_sec=3)
    waits = []

    def sleep(s):
        waits.append(s)
        if len(waits) >= 2:
            raise KeyboardInterrupt
    e.sleep = sleep
    with pytest.raises(KeyboardInterrupt):
        e.run()
    assert waits[0] == 3                                             # 첫 틱에서 진입 → 3초 간격


def test_box_trade_inside_range_and_mid_stop(orb_rig):
    import json
    # 범위 29.5~30.5 (폭 3.3%) → 박스권 최소 폭 3% 로 낮춰 시험
    e, m, _ = orb_rig(box=True, box_min_width=3.0, box_zone=0.2, box_target=0.8, box_stop=0.1, box_max=1,
                      orb_stop_mode="mid", max_stop_loss_pct=6)

    class B:  # 아래 경계 근처에서 반등한 봉
        def __init__(self, ts, o, h, l, c): self.ts, self.open, self.high, self.low, self.close, self.volume = ts, o, h, l, c, 1
    real_bars = m.bars

    def bars(s, n=120):
        out = real_bars(s, n)
        if s == "SOXL" and m.now.minute >= 51:
            out[-1] = B(out[-1].ts, 29.55, 29.75, 29.55, 29.70)
        return out
    m.bars = bars
    m.now += timedelta(minutes=1)
    m.px["SOXL"] = 29.70
    e.tick()
    t = e.st.open
    assert t.symbol == "SOXL" and t.kind == "box" and t.trail_pct == 0
    assert abs(t.take_pct - (30.30 / 29.70 - 1) * 100) < 0.01          # 아래 경계 + 폭의 80% = 30.30
    assert abs(t.stop_pct - (1 - 29.40 / 29.70) * 100) < 0.01          # 아래 경계 - 폭의 10% = 29.40
    m.px["SOXL"] = 30.35
    m.now += timedelta(seconds=10)
    e.tick()
    assert e.st.open is None and e.st.history[-1]["kind"] == "box" and e.st.realized_usd > 0
    ev = [json.loads(x) for x in open(e.log_path)]
    assert any(x.get("entry_kind") == "box" for x in ev if x["kind"] == "buy")
    # 같은 세션 두 번째 박스권은 없음
    m.px["SOXL"] = 29.70
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and "박스권 1회 모두 사용" in e.orb_status
    e._beat(m.now, "running")
    assert json.load(open(e.live_path))["orb"]["box_off"] == "오늘 박스권 1회 모두 사용"   # 차트에서 구간을 지움
    e.cfg = dataclasses.replace(e.cfg, box_max=0)                   # 0 = 횟수 제한 없음
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open and e.st.open.kind == "box"
    e._beat(m.now, "running")
    assert json.load(open(e.live_path))["orb"]["box"] == [29.7, 30.3]
    e._close("시험", 29.70)

    # 범위 돌파: 중간값 손절
    m.bars = real_bars
    m.after = [30.0, 30.0, 30.0, 31.0]
    m.px["SOXL"] = 31.0
    m.now = m.now.replace(minute=54, second=30)
    e.tick()
    t = e.st.open
    assert t.kind == "orb" and abs(t.stop_pct - (31.0 / 30.0 - 1) * 100) < 0.01 and t.trail_pct == 3.0


def test_box_skipped_when_range_narrow_or_broken(orb_rig):
    e, m, _ = orb_rig(box=True, box_min_width=5.0)
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and "박스권 안 함" in e.orb_status


def test_volatility_filter_and_risk_sizing(orb_rig, kis):
    import json
    # 증권사 일봉: 최근 5일 평균 4% → 기준 8% 미만이라 쉼
    e, m, _ = orb_rig(vol_filter_min=8)
    m.daily_ranges = lambda s, n=8: [("20260105", 20.0)] + [(f"2026010{d}", 4.0) for d in (2, 1)] + [("20251231", 4.0), ("20251230", 4.0)]
    m.after, m.px["SOXL"] = [30.8], 30.8
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and "오늘 쉼" in e.orb_status and "4.0%" in e.orb_status   # 오늘(1/5) 값은 제외

    # 일봉 조회 실패 → 봇 기록으로, 그것도 부족하면 필터 없이 매매
    e2, m2, _ = orb_rig(vol_filter_min=8, data_dir=e.cfg.data_dir + "/b")
    def boom(*a, **k):
        raise RuntimeError("no daily")
    m2.daily_ranges = boom
    m2.after, m2.px["SOXL"] = [30.8], 30.8
    m2.now += timedelta(minutes=1)
    e2.tick()
    assert e2.st.open is not None and "필터 없이" in e2.orb["2026-01-05"]["vol_src"]
    rec = json.load(open(e2._ranges_path()))
    assert rec["2026-01-05"] > 0                                     # 오늘 변동폭을 직접 기록
    json.dump({"2026-01-01": 12, "2026-01-02": 10, "2026-01-03": 11, **rec}, open(e2._ranges_path(), "w"))
    vol, src = e2._vol5(SimpleNamespace(open=datetime(2026, 1, 6, 9, 30, tzinfo=ET), key="2026-01-06"))
    assert src == "봇 기록" and vol > 8

    # 손절 폭에 맞춘 수량: 자본 $714, 손절 5% → 3% 위험이면 $21.4 / ($30 × 5%) = 14주
    r = Risk(dataclasses.replace(Settings(), risk_per_trade_pct=3, max_stop_loss_pct=6, fee_pct=0))
    assert r.size(DayState(), dec(stop=5.0), 30.0) == 14
    assert Risk(dataclasses.replace(Settings(), max_stop_loss_pct=6, fee_pct=0)).size(DayState(), dec(stop=5.0), 30.0) == 23

    # KIS 일봉 파싱
    c, _ = kis("real")
    orig = c.http.get
    c.http.get = lambda url, **kw: (SimpleNamespace(status_code=200, text="", json=lambda: {"rt_cd": "0", "output2": [
        {"xymd": "20260105", "open": "30", "high": "33", "low": "30"}, {"xymd": "20260102", "open": "0", "clos": "40", "high": "42", "low": "38"}]})
        if url.endswith("dailyprice") else orig(url, **kw))
    assert KISMarket(c).daily_ranges("SOXL") == [("20260105", 10.0), ("20260102", 10.0)]


def test_noise_book_sigma_and_engine_entry_exit(orb_rig, monkeypatch, tmp_path):
    from autostock.noise import NoiseBook
    b = NoiseBook(str(tmp_path / "n.json"))
    for k in range(14):                                              # 14일 모두 30분 시점에 +2% 움직였던 기록
        day = f"2025-12-{k + 10:02d}"
        b.record(day, open_=30.0, offset=30, price=30.6, close=30.0)
    b.save()
    assert abs(NoiseBook(str(tmp_path / "n.json")).sigma("2026-01-05", 30) - 0.02) < 1e-9
    assert b.sigma("2026-01-05", 60) is None and b.prev_close("2026-01-05") == 30.0

    e, m, _ = orb_rig(noise=True, max_stop_loss_pct=6)
    e.noise_book = b
    m.now = datetime(2026, 1, 5, 10, 0, 20, tzinfo=ET)                # 개장 후 30분 확인 시점
    m.after = [30.0] * 9 + [30.9]                                    # 9:59 봉 종가 30.9 > 30.0×1.02
    m.px["SOXL"] = 30.9
    e.tick()
    t = e.st.open
    assert t and t.kind == "noise" and t.symbol == "SOXL" and t.stop_pct == 6.0
    assert b.days["2026-01-05"]["m"]["30"] == 30.9                   # 오늘 기록도 남김
    m.now = datetime(2026, 1, 5, 10, 15, 20, tzinfo=ET)              # 확인 시점 아님: 그대로 보유
    e.tick()
    assert e.st.open and "노이즈" in e.orb_status
    for k in range(14):
        b.record(f"2025-12-{k + 10:02d}", offset=60, price=30.6)
    m.after = [30.0] * 39 + [30.3]                                   # 10:29 봉 30.3 < 상단 30.6 → 청산
    m.px["SOXL"] = 30.3
    m.now = datetime(2026, 1, 5, 10, 30, 20, tzinfo=ET)
    e.tick()
    assert e.st.open is None and "노이즈 영역 복귀" in e.st.history[-1]["reason"] and e.st.history[-1]["kind"] == "noise"


def test_noise_bootstrap_from_yahoo_payload(tmp_path, monkeypatch):
    import io
    import urllib.request
    from autostock.noise import NoiseBook
    t0 = int(datetime(2026, 1, 2, 9, 30, tzinfo=ET).timestamp())
    ts = [t0 + 300 * i for i in range(78)]
    payload = {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{
        "open": [30.0 + i * 0.01 for i in range(78)], "close": [30.0 + (i + 1) * 0.01 for i in range(78)]}]}}]}}
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(payload).encode()))
    b = NoiseBook(str(tmp_path / "n.json"))
    assert b.bootstrap_yahoo("SOXL") == 1
    d = b.days["2026-01-02"]
    assert d["open"] == 30.0 and d["m"]["30"] == 30.06 and d["m"]["360"] == 30.72 and d["close"] == 30.78


def test_ledger_compounds_and_resets_on_capital_change(rig):
    import json
    e, m, _ = rig(dec(stop=1.0), dec())
    e.tick()
    assert e.st.open.qty == 23                                       # $714 / $30
    step(e, m, SOXL=29.6)                                            # 손절
    loss = e.ledger["realized_usd"]
    assert loss < 0 and json.load(open(e.ledger_path))["realized_usd"] == loss
    e2 = Engine(e.cfg, m, PaperBroker(slippage_pct=0), Brain(dec()), clock=lambda: m.now)   # 다음 날·재시작
    assert e2.equity_usd == e.cfg.capital_usd + loss                 # 채우지 않음
    e2.st.roll("2026-01-06")
    m.px["SOXL"] = 30.0
    m.now += timedelta(days=1)
    e2.tick()
    assert e2.st.open.qty == int((e.cfg.capital_usd + loss) / 30.0)  # 줄어든 자산 기준 수량
    e3 = Engine(dataclasses.replace(e.cfg, capital_krw=2_000_000), m, PaperBroker(), Brain(), clock=lambda: m.now)
    assert e3.ledger["realized_usd"] == 0                            # 시작 자금이 바뀌면 새로 시작


def test_chart_shows_bounds_on_soxl_only(tmp_path, monkeypatch):
    from autostock import market_hours, webdata
    store = webdata.BarStore(str(tmp_path / "b.json"))
    d0 = datetime.now(ET) - timedelta(days=1)
    while d0.weekday() >= 5:
        d0 -= timedelta(days=1)
    t0 = d0.replace(hour=9, minute=30, second=0, microsecond=0)
    for s_ in ("SOXL", "SOXS"):
        store.merge(s_, [Bar(t0 + timedelta(minutes=i), 40, 40, 40, 40, 1) for i in range(5)])
    monkeypatch.setattr(market_hours, "now_et", lambda: t0 + timedelta(minutes=6))
    monkeypatch.setattr(webdata, "market", lambda cfg: None)
    live = {"orb": {"hh": 42.0, "ll": 38.0, "symbol": "SOXL", "box": [38.8, 41.2], "noise": [30.0, 50.0]}}
    d = webdata.chart(Settings(), "paper", "SOXS", 0, store, None, live, [])
    assert d["lines"] == [] and d["range"] is None
    d = webdata.chart(Settings(), "paper", "SOXL", 0, store, None, live, [])
    assert [x["k"] for x in d["lines"]] == ["rng", "rng", "bxs", "bxl"]              # 노이즈 선 없음
    assert d["bands"] == [{"lo": 38.0, "hi": 38.8, "k": "bl"}, {"lo": 41.2, "hi": 42.0, "k": "bs"}]   # 매수 시도 구간
    live["orb"]["box_off"] = "오늘 박스권 1회 모두 사용"
    d = webdata.chart(Settings(), "paper", "SOXL", 0, store, None, live, [])
    assert d["bands"] == [] and [x["k"] for x in d["lines"]] == ["rng", "rng"] and "1회 모두 사용" in d["note"]

def test_chart_draws_range_without_bot_state(tmp_path, monkeypatch):
    from autostock import market_hours, webdata
    from autostock.noise import NoiseBook
    store = webdata.BarStore(str(tmp_path / "b.json"))
    d0 = datetime.now(ET) - timedelta(days=1)
    while d0.weekday() >= 5 or not market_hours.trading_day(d0.date()):    # 12/27: 휴장일(크리스마스)도 건너뜀
        d0 -= timedelta(days=1)
    t0 = d0.replace(hour=9, minute=30, second=0, microsecond=0)
    store.merge("SOXL", [Bar(t0 + timedelta(minutes=i), 40, 40 + (i % 5) / 10, 40 - (i % 3) / 10, 40, 1) for i in range(40)])
    book = NoiseBook(str(tmp_path / "noise_SOXL.json"))
    for k in range(14):
        book.record((d0 - timedelta(days=20 - k)).strftime("%Y-%m-%d"), open_=40.0, offset=30, price=40.8, close=40.0)
    book.save()
    monkeypatch.setattr(market_hours, "now_et", lambda: t0 + timedelta(minutes=40))
    monkeypatch.setattr(webdata, "market", lambda cfg: None)
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", box=True, box_min_width=0.5, noise=True)
    d = webdata.chart(cfg, "paper", "SOXL", 0, store, None, None, [])      # 봇 상태 파일 없음
    v = {x["l"]: x["v"] for x in d["lines"]}
    assert d["range"] == [39.8, 40.4] and v["범위 상단"] == 40.4 and v["범위 하단"] == 39.8
    assert "SOXL 매수 시도 구간 (이 아래 ~ 범위 하단)" in v
    assert not any("노이즈" in k for k in v)


def _osc(t0, n, base, amp):
    """1분봉 옆걸음: 10분마다 위·아래 경계에 번갈아 닿는다 (박스 = base±amp)."""
    out = []
    for i in range(n):
        h = base + amp if i % 20 == 0 else base + amp * 0.1
        lo = base - amp if i % 20 == 10 else base - amp * 0.1
        out.append(Bar(t0 + timedelta(minutes=i), base, h, lo, base, 1))
    return out


def _ext_history(path):
    """매일 애프터 16:00 에 박스 하단으로 내려왔다가 다음 5분에 +1% 넘게 오르는 가짜 5분봉 40일."""
    rows, d = [], datetime(2026, 9, 1, tzinfo=ET)
    from autostock import market_hours as _mh
    while len({r[0] // 86400 for r in rows}) < 40:
        if _mh.trading_day(d.date()):
            t = d.replace(hour=15, minute=0)
            for i in range(12):                              # 위·아래 경계에 번갈아 닿는 옆걸음
                hl = (101, 99.8) if i % 2 == 0 else (100.2, 99)
                rows.append([int((t + timedelta(minutes=5 * i)).timestamp()), 100, hl[0], hl[1], 100])
            t16 = int(d.replace(hour=16).timestamp())
            rows.append([t16, 100, 100, 99.1, 99.2])
            rows.append([t16 + 300, 99.2, 100.3, 99.2, 100.2])
        d += timedelta(days=1)
    with open(path, "w") as f:
        json.dump(rows, f)


def test_ext_box_zone_and_history_odds(tmp_path):
    from autostock import extbox
    assert extbox.session(datetime(2026, 11, 23, 5, 0, tzinfo=ET))[0] == "pre"
    assert extbox.session(datetime(2026, 11, 23, 17, 0, tzinfo=ET))[0] == "post"
    assert extbox.session(datetime(2026, 11, 23, 12, 0, tzinfo=ET)) is None
    assert extbox.session(datetime(2026, 11, 22, 5, 0, tzinfo=ET)) is None                 # 일요일
    assert extbox.next_session(datetime(2026, 11, 23, 12, 0, tzinfo=ET))[0] == "post"
    assert [extbox.zone(p, 101, 99) for p in (101.5, 100.8, 100, 99.2, 98)] == ["above", "top", "mid", "bottom", "below"]
    t0 = datetime(2026, 11, 23, 16, 0, tzinfo=ET)
    ms = lambda b: [b.ts.timestamp() * 1000, b.open, b.high, b.low, b.close, 1]   # noqa: E731
    bars = [ms(b) for b in _osc(t0, 61, 100, 1)] + [[(t0 + timedelta(minutes=61)).timestamp() * 1000, 100, 102, 100, 101.8, 1]]
    bx, brk = extbox.live_box(bars)
    assert (bx["hi"], bx["lo"]) == (101, 99) and brk is None                               # 지금 봉은 박스에서 뺌
    assert extbox.live_box(bars[-10:])[0] is None                                           # 자료 부족
    flat = [[b[0], 100, 101, 99, 100, 1] for b in bars]
    assert extbox.live_box(flat)[0] is None                                                 # 경계에 따로 닿은 적이 없으면 박스 아님
    more = bars + [[bars[-1][0] + 60000 * k, 101.8, 102, 101.5, 101.8, 1] for k in (1, 2, 3)]
    bx, brk = extbox.live_box(more)
    assert bx is None and brk["dir"] == "up" and brk["hi"] == 101                           # 종가 2봉 연속 밖 → 돌파로 박스 끝
    p = str(tmp_path / "h.json")
    _ext_history(p)
    st = extbox.stats(p, 1.0)
    b = st["by"]["post"]["bottom"]
    assert b["up"] == 40 and b["dn"] == 0 and st["days"] == 40
    assert b["ev_up"] == pytest.approx(1.0 - 0.7) and b["ev_dn"] == pytest.approx(-1.0 - 0.7)
    assert extbox.verdict(b)[0] == "up"
    assert extbox.verdict({**b, "old": [3, 0]})[0] == ""                                   # 한쪽 기간 사례가 적으면 고르지 않음
    assert extbox.verdict({**b, "up": 16, "dn": 14})[0] == ""                              # 비슷하면 관망


def test_ext_tab_chart_card_and_page(tmp_path, monkeypatch):
    from autostock import extbox, market_hours, web, webdata
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    _ext_history(webdata.ext_hist_path(cfg))
    store = webdata.BarStore(str(tmp_path / "b.json"))
    now = datetime(2026, 11, 23, 16, 50, 20, tzinfo=ET)
    t0 = now.replace(second=0) - timedelta(minutes=65)
    store.merge("SOXL", _osc(t0, 65, 100, 1) + [Bar(now.replace(second=0), 100, 100, 99.1, 99.2, 1)])
    store.merge("SOXS", _osc(t0, 65, 20, 0.4) + [Bar(now.replace(second=0), 20, 20.2, 20, 20.15, 1)])
    monkeypatch.setattr(market_hours, "now_et", lambda: now)
    monkeypatch.setattr(webdata, "market", lambda c: None)
    d = webdata.ext_chart(cfg, "SOXL", 120, store, 1.0)
    adv = d.pop("advice")
    assert adv["zone"] == "bottom" and adv["rec"] == "bull" and d["range"] == [99, 101]
    v = {x["l"]: x["v"] for x in d["lines"]}
    assert v["이 아래면 SOXL 매수"] == 99.4 and v["이 위면 SOXS 매수"] == 100.6
    assert v["매도 목표"] == 100.6 and v["손절"] == 98.8                                   # 박스 80% 지점 / 경계 밖 10%
    assert d["bands"] == [{"lo": 99, "hi": 99.4, "k": "bl"}, {"lo": 100.6, "hi": 101, "k": "bs"}]
    s = webdata.ext_chart(cfg, "SOXS", 120, store, 1.0)
    assert s["range"] == [19.6, 20.4] and "매도 목표" not in {x["l"] for x in s["lines"]}   # 권장 종목 차트에만 목표선
    html_ = web.ext_card(adv, cfg)
    assert "SOXL 매수 권장" in html_ and "$99.40 이하" in html_ and "$100.60" in html_ and "$98.80" in html_
    assert "이렇게 SOXL 매수했다면 40번: 목표 도달 0%" in html_ and "참고: 위·아래" in html_
    page = web.render_ext(cfg, "tok", now.astimezone(web.KST))
    assert "시간외 직접 매매" in page and "data-mode='ext'" in page and "애프터마켓" in page
    assert "mode=ai" in web.render(cfg, "paper", "tok") and "mode=ext" not in web.render(cfg, "paper", "tok")   # 탭은 AI 발굴 + 실행 중 모드만
    # SOXL 이 박스 상단 → SOXS 매수 권장, 가격은 SOXS 자기 박스 기준
    store.merge("SOXL", [Bar(now.replace(second=0), 100, 100.9, 100.7, 100.8, 1)])
    store.merge("SOXS", [Bar(now.replace(second=0), 19.7, 19.7, 19.65, 19.66, 1)])
    adv = webdata.ext_chart(cfg, "SOXS", 120, store, 1.0)["advice"]
    assert adv["zone"] == "top" and adv["rec"] == "bear"
    html_ = web.ext_card(adv, cfg)
    assert "SOXS 매수 권장" in html_ and "$19.76 이하" in html_ and "$20.24" in html_ and "$19.52" in html_
    lines = {x["l"] for x in webdata.ext_chart(cfg, "SOXS", 120, store, 1.0)["lines"]}
    assert {"매도 목표", "손절", "SOXS 매수 구간 (이 아래)"} <= lines
    monkeypatch.setattr(extbox, "yahoo_1m", lambda sym: [])                               # 야후도 새 봉이 없을 때
    monkeypatch.setattr(market_hours, "now_et", lambda: now + timedelta(minutes=10))       # 시세가 멈추면 판단 안 함
    adv = webdata.ext_chart(cfg, "SOXL", 120, store, 1.0)["advice"]
    assert "rec" not in adv and "멈춰" in web.ext_card(adv, cfg)


def test_ext_tab_falls_back_to_yahoo_bars(tmp_path, monkeypatch):
    from autostock import extbox, market_hours, webdata
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    store = webdata.BarStore(str(tmp_path / "b.json"))
    now = datetime(2026, 11, 23, 5, 30, 10, tzinfo=ET)
    t0 = now.replace(second=0) - timedelta(minutes=70)
    calls = []

    def fake(sym):
        calls.append(sym)
        px = 100 if sym == "SOXL" else 20
        return _osc(t0, 71, px, px / 100)
    monkeypatch.setattr(extbox, "yahoo_1m", fake)
    monkeypatch.setattr(market_hours, "now_et", lambda: now)
    monkeypatch.setattr(webdata, "market", lambda c: None)
    webdata._yahoo_at.clear()
    d = webdata.ext_chart(cfg, "SOXL", 120, store, 1.0)
    assert calls == ["SOXL", "SOXS"] and d["advice"]["zone"] == "mid" and "야후" in d["note"]
    webdata.ext_chart(cfg, "SOXL", 120, store, 1.0)
    assert calls == ["SOXL", "SOXS"]                                                       # 이미 채워졌으면 다시 안 부름


def test_ext_tab_shows_spread_and_research(tmp_path, monkeypatch):
    from autostock import market_hours, web, webdata
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    store = webdata.BarStore(str(tmp_path / "b.json"))
    now = datetime(2026, 11, 23, 16, 50, 20, tzinfo=ET)
    t0 = now.replace(second=0) - timedelta(minutes=65)
    for sym, px in (("SOXL", 100), ("SOXS", 20)):
        store.merge(sym, _osc(t0, 66, px, px / 100))

    class MK:
        def bars(self, s, n): return []
        def book(self, s): return (99.9, 100.1) if s == "SOXL" else (19.9, 20.1)
    monkeypatch.setattr(market_hours, "now_et", lambda: now)
    monkeypatch.setattr(webdata, "market", lambda c: MK())
    adv = webdata.ext_chart(cfg, "SOXL", 120, store, 1.0)["advice"]
    html_ = web.ext_card(adv, cfg)
    assert "매수호가 $99.90 / 매도호가 $100.10 (차이 0.20%)" in html_ and "차이 1.01%" in html_ and "warnt" in html_
    assert "꾸준히 이익 난 방법은 없었습니다" in web.render_ext(cfg, "t", now)


def test_ext_tab_day_market(tmp_path, monkeypatch):
    from autostock import extbox, market_hours, web, webdata
    from zoneinfo import ZoneInfo
    KST = ZoneInfo("Asia/Seoul")
    d = datetime(2026, 11, 24, 13, 0, tzinfo=KST)                                          # 화요일 한국 낮
    assert extbox.session(d)[0] == "day" and extbox.session(d)[2].astimezone(KST).strftime("%H:%M") == "17:15"
    assert extbox.session(datetime(2026, 11, 28, 13, 0, tzinfo=KST)) is None                # 토요일
    assert extbox.next_session(datetime(2026, 11, 24, 9, 59, tzinfo=KST)) == ("day", datetime(2026, 11, 24, 10, 0, tzinfo=KST))
    assert extbox.next_session(datetime(2026, 11, 24, 17, 30, tzinfo=KST))[0] == "pre"
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    now = d.astimezone(ET).replace(second=20)
    t0 = now.replace(second=0) - timedelta(minutes=65)
    store = webdata.BarStore(str(tmp_path / "b.json"))
    store.merge("SOXL", _osc(t0, 65, 100, 1) + [Bar(now.replace(second=0), 100, 100.9, 100.7, 100.8, 1)])
    store.merge("SOXS", _osc(t0, 65, 20, 0.4) + [Bar(now.replace(second=0), 19.7, 19.7, 19.65, 19.66, 1)])
    # 주간거래 1분봉 저장 (주간거래 시간 봉만)
    n = extbox.save_day_bars(webdata.ext_day_path(cfg), _osc(t0, 65, 100, 1) + [Bar(t0.replace(hour=10), 1, 1, 1, 1, 1)])
    assert n == 1 and len(json.load(open(webdata.ext_day_path(cfg)))) == 65
    yahoo = []
    monkeypatch.setattr(extbox, "yahoo_1m", lambda s: yahoo.append(s) or [])
    monkeypatch.setattr(market_hours, "now_et", lambda: now)
    monkeypatch.setattr(market_hours, "ENABLED", ("regular",))
    monkeypatch.setattr(webdata, "market", lambda c: None)
    adv = webdata.ext_chart(cfg, "SOXL", 120, store, 1.0)["advice"]
    assert adv["session"] == "day" and adv["rec"] == "bear" and "day" in market_hours.ENABLED and yahoo == []
    html_ = web.ext_card(adv, cfg)
    assert "주간거래 · 한국시간 17:15 종료" in html_ and "SOXS 매수 권장" in html_
    monkeypatch.setattr(market_hours, "now_et", lambda: now + timedelta(minutes=10))       # 주간거래는 10분 멈춤까지 판단
    assert "rec" in webdata.ext_chart(cfg, "SOXL", 120, store, 1.0)["advice"]


def test_account_total_assets_card(kis, tmp_path):
    from autostock import web, webdata
    c, _ = kis("real")
    c.http.present = ({"output1": [], "output2": [{"crcy_cd": "USD", "frcr_dncl_amt_2": "2105.59", "frcr_drwg_psbl_amt_1": "2105.59",
                                              "frst_bltn_exrt": "1450.5"}],
                  "output3": {"tot_asst_amt": "13004361", "evlu_amt_smtl_amt": "0", "tot_evlu_pfls_amt": "0",
                              "dncl_amt": "9950252", "tot_dncl_amt": "13004361", "wdrw_psbl_tot_amt": "12900000"}})
    sm = KISBroker(c, "12345678").account_summary()
    assert c.http.calls[-1][1] == "CTRP6504R"
    assert sm["total_krw"] == 13004361 and sm["usd_cash"] == 2105.59 and sm["cash_krw"] == 9950252
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), capital_krw=2_000_000, modes=("live",))
    webdata._acct_cache["live"] = {"source": "x", "holdings": [], "cash": 2105.59, "summary": sm, "at": 0}
    page = web.render(cfg, "live", "t")
    assert "총 평가금액" in page and "13,004,361원" in page and "달러 <b>$2,106</b>" in page
    assert "봇 운용금 200만원" in page and "계좌 총액" in page and "1,300.4만" in page
    webdata._realized_cache["live"] = {"rows": [], "total_krw": -120_000.0, "start": "20260905", "at": 0}
    cfg2 = dataclasses.replace(cfg, start_krw=12_000_000)
    page = web.render(cfg2, "live", "t")
    assert "누적 손익 (증권사 계산, 09/05부터" in page and "-120,000원" in page and "입금 1,200만 대비" in page and "+1,004,361원" in page
    webdata._realized_cache.clear()
    webdata._acct_cache["live"] = {"source": "x", "holdings": [], "summary": {"error": "KISError: x"}, "at": 0}
    assert "계좌 자산을 불러오지 못했습니다" in web.render(cfg, "live", "t")
    webdata._acct_cache.clear()


def test_manual_buy_holds_without_selling(kis, monkeypatch):
    from autostock import market_hours
    from autostock.__main__ import manual_buy
    c, b = kis("real")
    monkeypatch.setattr(market_hours, "now_et", lambda: datetime(2026, 11, 24, 6, 0, tzinfo=ET))   # 프리마켓
    msgs = []
    assert manual_buy(KISMarket(c), b, "SOXL", 1, out=msgs.append) == 0
    names = [x[1] for x in c.http.calls]
    assert "TTTT1002U" in names and "TTTT1006U" not in names and "[OK]" in msgs[-1]           # 사고 팔지 않음
    monkeypatch.setattr(market_hours, "now_et", lambda: datetime(2026, 11, 28, 12, 0, tzinfo=ET))  # 토요일
    assert manual_buy(KISMarket(c), b, "SOXL", 1, out=msgs.append) == 2


def test_live_tab_shows_order_test_status(tmp_path):
    from autostock import web
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), modes=("live",), order_test_symbol="SOXL")
    assert "SOXL 주문 테스트 아직 안 함" in web.render(cfg, "live", "t") and "서버에 적용된 설정: SOXL/SOXS" in web.render(cfg, "live", "t")
    with open(tmp_path / "journal_live.jsonl", "w") as f:
        f.write(json.dumps({"ts": "2026-11-24T05:10:00-05:00", "kind": "ordertest", "ok": False,
                            "detail": "APBK1681 기본예탁금 부족"}) + "\n")
    assert "SOXL 주문 테스트 실패" in web.render(cfg, "live", "t") and "APBK1681" in web.render(cfg, "live", "t")
    with open(tmp_path / "ordertest_live_day.ok", "w") as f:
        f.write("2026-11-24T01:00:00+09:00 SOXL")
    assert "SOXL 주문 테스트 통과" in web.render(cfg, "live", "t")


def test_paper_trades_extended_hours_with_fixed_box(tmp_path, monkeypatch):
    from autostock import market_hours
    monkeypatch.setattr(market_hours, "ENABLED", ("regular", "pre", "post", "day"))
    now0 = datetime(2026, 1, 5, 6, 0, 30, tzinfo=ET)                                        # 프리마켓

    class XM:
        def __init__(self):
            self.now, self.px = now0, {"SOXL": 99.2, "SOXS": 19.7}
        def bars(self, s, n=120):
            base, amp = (100, 1) if s == "SOXL" else (20, 0.4)
            t0 = now0.replace(second=0) - timedelta(minutes=80)
            out = _osc(t0, 80, base, amp)                       # 고정된 옆걸음 (박스 시작이 바뀌지 않음)
            last, k = self.px[s], now0.replace(second=0) - timedelta(minutes=1)
            while k < self.now.replace(second=0):
                out.append(Bar(k, base, max(base, last), min(base, last), last, 1))
                k += timedelta(minutes=1)
            return out[-n:]
        def quote(self, s):
            return Quote(s, self.px[s], self.px[s])
    m = XM()
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", ext_strategy="box", fee_pct=0.1,
                              sessions=("regular", "pre", "post", "day"), max_stop_loss_pct=6)
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    e.tick()
    t = e.st.open
    assert t and t.symbol == "SOXL" and t.kind == "extbox"                                # 박스 아래 20% → SOXL
    assert abs(t.take_pct - (100.6 / 99.2 - 1) * 100) < 0.01 and abs(t.stop_pct - (1 - 98.8 / 99.2) * 100) < 0.01
    m.px["SOXL"] = 100.7
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and e.st.realized_usd > 0                                      # 목표에서 청산
    m.px.update(SOXL=99.2)
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None                                                                # 같은 박스·같은 위치는 한 번만
    m.px.update(SOXL=100.8, SOXS=19.66)
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open and e.st.open.symbol == "SOXS"                                         # 위 20% → SOXS, SOXS 자기 박스 기준
    assert "시간외 고정 박스" in e.orb_status or "보유 중" in e.orb_status


def test_paper_chart_extended_hours_shows_fixed_box_not_old_range(tmp_path, monkeypatch):
    from autostock import market_hours, webdata, web
    store = webdata.BarStore(str(tmp_path / "b.json"))
    now = datetime(2026, 11, 24, 6, 50, 20, tzinfo=ET)                                     # 프리마켓
    store.merge("SOXL", _osc(now.replace(second=0) - timedelta(minutes=70), 70, 100, 1) + [Bar(now.replace(second=0), 100, 100, 99.1, 99.2, 1)])
    monkeypatch.setattr(market_hours, "now_et", lambda: now)
    monkeypatch.setattr(webdata, "market", lambda c: None)
    live = {"orb": {"hh": 120.0, "ll": 110.0, "symbol": "SOXL", "box": [112, 118]}}        # 지난 정규장 범위
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", ext_strategy="box", box=True,
                              sessions=("regular", "pre", "post", "day"))
    d = webdata.chart(cfg, "paper", "SOXL", 120, store, None, live, [])
    labels = [x["l"] for x in d["lines"]]
    assert "범위 상단" not in labels and "시간외 박스 상단" in labels and d["range"] == [99, 101]
    old = dataclasses.replace(cfg, sessions=("regular",), ext_strategy="")
    assert webdata.chart(old, "paper", "SOXL", 120, store, None, live, [])["lines"] == []    # 시간외엔 지난 범위 안 그림
    assert "세션 정규장, 프리마켓, 애프터마켓, 주간거래 · 정규장 밖 전략 시간외 고정 박스" in web.render(cfg, "paper", "t")


def test_paper_always_trades_fixed_qty(tmp_path, monkeypatch):
    from autostock import market_hours
    monkeypatch.setattr(market_hours, "ENABLED", ("regular", "pre", "post", "day"))
    now0 = datetime(2026, 1, 5, 17, 0, 30, tzinfo=ET)                                       # 애프터마켓

    class M:
        def __init__(self): self.now, self.px = now0, {"SOXL": 30.0, "SOXS": 20.0}
        def bars(self, s, n=120):
            return [Bar(self.now.replace(second=0) - timedelta(minutes=20 - i), 29 + i * .05, 30, 29, 29 + i * .05, 1) for i in range(20)]
        def quote(self, s): return Quote(s, self.px[s], self.px[s])
    m = M()
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", ext_strategy="always", fixed_qty=100,
                              sessions=("regular", "pre", "post", "day"), fee_pct=0.1, capital_krw=10_000_000)
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    e.tick()
    assert e.st.open.symbol == "SOXL" and e.st.open.qty == 100 and e.st.open.kind == "always"   # 오르는 중 → SOXL 100주
    for _ in range(32):
        m.now += timedelta(minutes=1)
        e.tick()
    assert e.st.trades >= 1 and e.st.open is not None                                       # 30분 뒤 정리하고 바로 다시 매수


def test_news_pick_drives_paper_direction_and_page(tmp_path, monkeypatch):
    from autostock import market_hours, news, web
    monkeypatch.setattr(market_hours, "ENABLED", ("regular", "pre", "post", "day"))
    calls = []
    monkeypatch.setattr(news, "headlines", lambda **k: [{"ts": 0, "publisher": "X", "title": "Nvidia falls on export curbs"}])
    def fake_judge(cfg, heads, client=None):
        calls.append(heads)
        return news.NewsPick(pick="SOXS", strength=0.8, reason="수출 규제 악재")
    monkeypatch.setattr(news, "judge", fake_judge)
    now0 = datetime(2026, 1, 5, 5, 0, 30, tzinfo=ET)                                       # 프리마켓, SOXL 은 오르는 중

    class M:
        def __init__(self): self.now, self.px = now0, {"SOXL": 30.0, "SOXS": 20.0}
        def bars(self, s, n=120):
            return [Bar(self.now.replace(second=0) - timedelta(minutes=20 - i), 29 + i * .05, 30, 29, 29 + i * .05, 1) for i in range(20)]
        def quote(self, s): return Quote(s, self.px[s], self.px[s])
    m = M()
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", ext_strategy="always", fixed_qty=10,
                              news_pick=True, sessions=("regular", "pre", "post", "day"), modes=("paper",))
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    e.tick()
    assert e.st.open.symbol == "SOXS"                                                       # SOXL 이 올라도 뉴스 판단대로
    for _ in range(40):
        m.now += timedelta(minutes=1)
        e.tick()
    assert len(calls) == 1                                                                  # 세션마다 한 번만 판단
    page = web.render(cfg, "paper", "t")
    assert "SOXS 추천 (내릴 쪽)" in page and "수출 규제 악재" in page


def test_breakout_scale_in_buys_rest_after_move(orb_rig):
    e, m, _ = orb_rig(scale_in_frac=0.5, scale_in_add_pct=1.0)
    e.tick()
    m.after, m.px["SOXL"] = [30.8], 30.8
    m.now += timedelta(minutes=1)
    e.tick()
    t = e.st.open
    assert t.kind == "orb" and t.add_qty > 0 and t.qty >= 1
    q0, stop_px = t.qty, t.entry_price * (1 - t.stop_pct / 100)
    m.px["SOXL"] = 31.2                                              # +1.3% → 나머지 추가
    m.now += timedelta(seconds=10)
    e.tick()
    t = e.st.open
    assert t.add_qty == 0 and t.qty > q0 and 30.8 < t.entry_price < 31.2
    assert abs(t.entry_price * (1 - t.stop_pct / 100) - stop_px) < 1e-6                   # 손절 가격은 그대로


def test_paper_always_holds_until_stop_and_cools_down(tmp_path, monkeypatch):
    from autostock import market_hours
    monkeypatch.setattr(market_hours, "ENABLED", ("regular", "pre", "post", "day"))
    now0 = datetime(2026, 1, 5, 17, 0, 30, tzinfo=ET)

    class M:
        def __init__(self): self.now, self.px = now0, {"SOXL": 30.0, "SOXS": 20.0}
        def bars(self, s, n=120):
            return [Bar(self.now.replace(second=0) - timedelta(minutes=20 - i), 29, 30, 29, 29 + i * .05, 1) for i in range(20)]
        def quote(self, s): return Quote(s, self.px[s], self.px[s])
    m = M()
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", ext_strategy="always", fixed_qty=100,
                              always_hold_min=0, always_stop_pct=3, always_take_pct=5, always_cooldown_min=60,
                              sessions=("regular", "pre", "post", "day"), fee_pct=0.1, capital_krw=10_000_000,
                              daily_max_loss_krw=3_000_000)
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    e.tick()
    for _ in range(90):                                                                      # 90분 동안 그대로 보유
        m.now += timedelta(minutes=1)
        e.tick()
    assert e.st.open and e.st.trades == 0
    m.px["SOXL"] = 28.9                                                                      # -3.7% 손절
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and e.st.trades == 1
    for _ in range(30):
        m.now += timedelta(minutes=1)
        e.tick()
    assert e.st.open is None and "쉬는 중" in e.orb_status                                     # 청산 뒤 60분은 다시 안 삼


def test_chart_tab_levels_box_zones_and_page(monkeypatch, tmp_path):
    from autostock import board, web, webdata
    t0 = 1_700_000_000_000
    b = []
    for i in range(200):                                        # 100 근처 옆걸음: 102 에서 막히고 98 에서 받침
        ph = i % 20
        c = 98 + ph * 0.4 if ph < 10 else 102 - (ph - 10) * 0.4
        b.append([t0 + i * 300_000, c, c + 0.1, c - 0.1, c, 1000])
    monkeypatch.setattr(board, "bars", lambda s, tf, ttl=20: b)
    d = board.analyze("SOXL", "5m")
    assert d["sup"] and d["res"] and d["sup"]["v"] < d["last"] < d["res"]["v"]
    assert abs(d["res"]["v"] - 101.7) < 0.6 and abs(d["sup"]["v"] - 98.0) < 0.6
    assert {z["k"] for z in d["zones"]} == {"buy", "sell"} and d["box"] is not None
    assert len(d["levels"]) <= 6
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    page = web.render_board(cfg, "t")
    assert "id=bc" in page and "data-btf='1d'" in page and "계획 (AI 추천)" in page and "호가창" not in page
    assert "mode=board" not in web.render(cfg, "paper", "t")                               # 차트 탭은 숨김 (주소로는 열림)

    class MK:
        def book_levels(self, s): return {"asks": [[100.1, 5]], "bids": [[100.0, 7]], "last": 100.05}
    monkeypatch.setattr(webdata, "market", lambda c: MK())
    assert webdata.board_book(cfg, "SOXL")["bids"] == [[100.0, 7]]


def test_chart_tab_long_term_view(monkeypatch):
    from autostock import board
    t0 = 1_600_000_000_000
    d = []
    for i in range(700):                                         # 오르다 크게 빠진 뒤 횡보
        c = 100 + i * 0.2 if i < 400 else 180 - (i - 400) * 0.45
        d.append([t0 + i * 86_400_000, c, c * 1.02, c * 0.98, c, 1000])
    monkeypatch.setattr(board, "bars", lambda s, tf, ttl=20: d)
    lt = board.longterm("NVDA")
    assert lt["dd"] < -60 and lt["above200"] is False and lt["ma200"] > lt["last"]
    assert set(lt["fwd"]) == {21, 63, 126} and lt["episodes"]
    lv = board.levels(d[-200:])
    assert all(x["lo"] <= x["v"] <= x["hi"] for x in lv)                                     # 선이 아니라 가격대


def test_chart_tab_appends_recent_kis_bars():
    from autostock import board
    t0 = 300_000 * 5_666_667                                                                # 5분 경계
    y = [[t0 + i * 300_000, 10, 10, 10, 10, 1] for i in range(5)]                          # 야후 5분봉
    extra = [[t0 + 5 * 300_000 + j * 60_000, 11, 11 + j * 0.1, 10.9, 11 + j * 0.1, 2] for j in range(7)]   # 그 뒤 증권사 1분봉 7개
    b, n = board.merge_recent(y, extra + [[t0, 1, 1, 1, 1, 1]], "5m")
    assert n == 2 and len(b) == 7 and b[5][2] == 11.4 and b[5][5] == 10 and b[6][4] == 11.6


def test_live_ext_trading_toggle(tmp_path, monkeypatch, rig):
    import threading, urllib.request, urllib.error
    from http.server import ThreadingHTTPServer
    from autostock import config, web, market_hours
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    base = dataclasses.replace(Settings(), data_dir=str(tmp_path), mode="live", sessions=("regular",), ext_strategy="")
    assert config.apply_overrides(base).sessions == ("regular",)
    config.write_override(str(tmp_path), "live", "ext_trading", True)
    on = config.apply_overrides(base)
    assert set(on.sessions) == {"regular", "pre", "post", "day"} and on.ext_strategy == "box"
    page = web.render(dataclasses.replace(on, modes=("live",)), "live", "t")
    assert "장외 거래 (프리·애프터·주간거래)" in page and "ext=off" in page
    config.write_override(str(tmp_path), "live", "ext_trading", False)
    assert config.apply_overrides(dataclasses.replace(base, sessions=("regular", "day"))).sessions == ("regular",)
    # 엔진: 재시작 없이 반영, 보유 중이고 지금 세션이 꺼지면 미룸
    e, m, _ = rig(mode="live")
    monkeypatch.setattr(config, "load", lambda mode=None: dataclasses.replace(e.cfg, sessions=("regular", "pre", "post", "day"), ext_strategy="box"))
    e._ov_mt = None
    e._check_overrides(m.now)
    assert "pre" in e.cfg.sessions and e.cfg.ext_strategy == "box" and "pre" in market_hours.ENABLED
    # POST 로 켜기 (토큰 없으면 404)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler("tok_1234567890abcd"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    monkeypatch.setattr(config, "load", lambda mode=None: dataclasses.replace(base, mode=mode or "live"))
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/toggle?k=bad&mode=live&ext=on", method="POST"))
        assert False
    except urllib.error.HTTPError as err:
        assert err.code == 404
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k): return None
    try:
        urllib.request.build_opener(NoRedirect).open(urllib.request.Request(
            f"http://127.0.0.1:{port}/toggle?k=tok_1234567890abcd&mode=live&ext=on", method="POST"))
    except urllib.error.HTTPError as err:
        assert err.code == 303
    srv.shutdown()
    assert config.read_overrides(str(tmp_path))["live"]["ext_trading"] is True


def test_extbox_trades_right_away_using_previous_session(tmp_path, monkeypatch):
    from autostock import extbox, market_hours
    monkeypatch.setattr(market_hours, "ENABLED", ("regular", "pre", "post", "day"))
    now0 = datetime(2026, 1, 6, 4, 5, 30, tzinfo=ET)                                        # 프리마켓 시작 5분 뒤
    prev = _osc(datetime(2026, 1, 5, 18, 50, tzinfo=ET), 70, 100, 1)                        # 전날 애프터 옆걸음 (야후)
    monkeypatch.setattr(extbox, "yahoo_1m", lambda s: prev if s == "SOXL" else [])

    class M:
        def __init__(self): self.now, self.px = now0, {"SOXL": 99.2, "SOXS": 20.0}
        def bars(self, s, n=120):                                                            # 증권사는 오늘 프리 4개뿐
            return [Bar(now0.replace(minute=1 + i, second=0), 100, 100.2, 99.8, 100 if i < 3 else 99.2, 1) for i in range(4)] if s == "SOXL" else []
        def quote(self, s): return Quote(s, self.px[s], self.px[s])
    m = M()
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", ext_strategy="box",
                              sessions=("regular", "pre", "post", "day"), max_stop_loss_pct=6)
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    e.tick()
    assert e.st.open and e.st.open.symbol == "SOXL" and e.st.open.kind == "extbox"          # 기다리지 않고 바로


def test_forecast_cone_is_validated_on_unseen_data():
    import math, random
    from autostock import board
    random.seed(7)
    b, p = [], 100.0
    for i in range(900):                                          # 방향 없는 무작위 걸음
        p *= math.exp(random.gauss(0, 0.004))
        b.append([i * 300_000, p, p * 1.001, p * 0.999, p, 1])
    f = board.forecast(b, "5m")
    assert f and f["h"] == 24 and len(f["line"]) == 240 and len(f["band"]) == 240              # 끌어서 10배까지
    assert all(lo <= v <= hi for v, (lo, hi) in zip(f["line"], f["band"]))
    assert f["band"][-1][1] - f["band"][-1][0] > f["band"][0][1] - f["band"][0][0]          # 멀수록 넓어짐
    assert f["model"] in ("flat", "mom", "rev")
    assert f["check"]["cov80"] >= 60                                                   # 고를 때 안 본 구간에서도 범위가 대체로 맞아야


def test_forecast_strength_and_page_chart_payload(monkeypatch, tmp_path):
    from autostock import board, market_hours, webdata
    assert board.strength({"model": "mom", "dir_check": 70}) == 1.0
    assert board.strength({"model": "flat", "dir_check": 80}) == 0.0

    class R:
        def view(self, sym, tf, since=0):
            return {"sym": sym, "tf": tf, "since": since}
    monkeypatch.setattr(board, "REC", R())
    store = webdata.BarStore(str(tmp_path / "b.json"))
    now = datetime(2026, 11, 24, 11, 0, tzinfo=ET)
    store.merge("SOXL", [Bar(now - timedelta(minutes=5 - i), 30, 30, 30, 30, 1) for i in range(5)])
    monkeypatch.setattr(market_hours, "now_et", lambda: now)
    monkeypatch.setattr(webdata, "market", lambda c: None)
    d = webdata.chart(Settings(), "paper", "SOXL", 60, store, None, None, [])
    assert d["fc"]["tf"] == "1m" and d["fc"]["since"] == d["bars"][0][0]                     # 저장된 예측을 읽기만


def test_chart_plan_uses_claude_or_falls_back_to_rules(monkeypatch):
    from autostock import board
    d = {"last": 100.0, "atr": 1.0, "sup": {"v": 99.6, "lo": 99.4, "hi": 99.8, "n": 3},
         "res": {"v": 104, "lo": 103.8, "hi": 104.2, "n": 2}, "stats": {}, "fc": None}
    assert board._rule_plan({**d, "res": {"v": 100.4, "lo": 100.3, "hi": 100.5, "n": 2}})["action"] == "WAIT"   # 손익비 부족
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    board._plan_cache.clear()
    p = board.plan("SOXL", "5m", d)
    assert p["action"] == "BUY" and p["src"] == "규칙" and p["stop"] < p["entry_lo"] < p["target"] and "note" in p

    class R:
        stop_reason = "end_turn"
        parsed_output = board.Plan(action="WAIT", entry_lo=99, entry_hi=99.5, target=103, stop=98, horizon="오늘 장중",
                                   confidence=0.4, reasons=["신호가 엇갈림"], long_view="장기 하락 추세")
    class C:
        def __init__(self, **k): self.messages = self
        def parse(self, **k):
            assert "지지대" in k["messages"][0]["content"]
            return R()
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", C)
    monkeypatch.setattr(board, "longterm", lambda s: {"error": "x"})
    board._plan_cache.clear()
    p = board.plan("SOXL", "5m", d)
    assert p["action"] == "WAIT" and p["src"] == "Claude"
    assert board.plan("SOXL", "5m", d) is p and board.cached_plan("SOXL", "5m") is p        # 1분 안에 다시 누르면 앞 결과
    assert board.cached_plan("SOXL", "1h") is None


def test_forecast_recorder_records_scores_and_adapts(tmp_path):
    import math, random
    from autostock import board
    random.seed(3)
    b, p = [], 100.0
    for i in range(1400):                                           # 꾸준히 오르는 흐름 + 잡음 → 흐름 이어짐이 이겨야
        p *= math.exp(0.0015 + random.gauss(0, 0.002))
        b.append([i * 60_000, p, p * 1.001, p * 0.999, p, 1])
    r = board.Recorder(str(tmp_path))
    for i in range(400, len(b) + 1, 3):
        r.step("SOXL", "1m", b[:i])
    v = r.view("SOXL", "1m")
    assert v and v["acc"]["n"] >= 40 and v["model"].startswith("mom")                      # 스스로 흐름 방식을 고름
    assert v["acc"]["dir"] > 80 and len(v["line"]) == board.FAR * v["h"] and v["past"]
    assert all(isinstance(p["hit"], (bool, type(None))) for p in v["past"])
    g = v["ghost"]                                                                          # 지난 예측 봉: 시간 순, 겹치지 않음
    assert len(g) > 100 and all(a[0] < c[0] for a, c in zip(g, g[1:])) and g[-1][0] <= v["t"]
    assert all(x[2] >= max(x[1], x[4]) and x[3] <= min(x[1], x[4]) for x in g) and sum(x[5] for x in g) >= 3
    r2 = board.Recorder(str(tmp_path))                                                      # 파일에 저장돼 다시 읽힘
    assert r2.view("SOXL", "1m")["t"] == v["t"]


def test_every_timeframe_shows_the_same_stitched_forecast(tmp_path):
    import math, random
    from autostock import board
    random.seed(5)
    m1, p = [], 100.0
    for i in range(3000):
        p *= math.exp(0.0003 + random.gauss(0, 0.002))
        m1.append([i * 60_000, p, p * 1.001, p * 0.999, p, 1])
    m5 = [[m1[i][0], m1[i][1], max(x[2] for x in m1[i:i + 5]), min(x[3] for x in m1[i:i + 5]), m1[i + 4][4], 5]
          for i in range(0, 3000, 5)]
    r = board.Recorder(str(tmp_path))
    r.step("SOXL", "1m", m1)
    r.step("SOXL", "5m", m5)
    a, b = r.view("SOXL", "1m"), r.view("SOXL", "5m")
    assert a["pts"] == b["pts"] and len(a["pts"]) > 31                                       # 1분·5분 차트가 같은 경로
    ts = [x[0] for x in a["pts"]]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)
    j = 31                                                                                  # 1분봉 30개 뒤부터 5분봉 예측
    assert abs(a["pts"][j][1] / a["pts"][j - 1][1] - 1) < 0.01                               # 이음매에서 끊기지 않음


def test_trades_show_pnl_against_account_total(tmp_path):
    from autostock import web, webdata
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), modes=("live",), capital_krw=2_000_000, usdkrw=1400)
    ev = [{"ts": "2026-11-25T09:58:00-05:00", "kind": "buy", "symbol": "SOXL", "qty": 28, "price": 35.18},
          {"ts": "2026-11-25T10:07:00-05:00", "kind": "sell", "symbol": "SOXL", "qty": 28, "price": 33.62, "pnl_usd": -48.37, "reason": "손절 -4.40%"}]
    with open(tmp_path / "journal_live.jsonl", "w") as f:
        f.write("\n".join(json.dumps(x) for x in ev) + "\n")
    webdata._acct_cache["live"] = {"source": "x", "holdings": [], "summary": {"total_krw": 12_000_000, "usd_cash": 1000.0}, "at": 0}
    page = web.render(cfg, "live", "t")
    webdata._acct_cache.clear()
    assert "-67,718원" in page and "총액 -0.56%" in page                                    # 48.37달러 × 1400 / 1200만원
    assert "<details><summary>전략" in page and "합계" in page


def test_page_shows_broker_realized_pnl_and_real_fx(tmp_path):
    from autostock import web, webdata
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), modes=("live",), capital_krw=2_000_000, usdkrw=1400)
    ev = [{"ts": "2026-11-25T09:58:00-05:00", "kind": "buy", "symbol": "SOXL", "qty": 28, "price": 35.18},
          {"ts": "2026-11-25T10:07:00-05:00", "kind": "sell", "symbol": "SOXL", "qty": 28, "price": 33.62, "pnl_usd": -48.37, "reason": "손절"}]
    with open(tmp_path / "journal_live.jsonl", "w") as f:
        f.write("\n".join(json.dumps(x) for x in ev) + "\n")
    webdata._acct_cache["live"] = {"source": "x", "holdings": [], "at": 0,
                                   "summary": {"total_krw": 12_000_000, "usd_cash": 1000.0, "usd_rate": 1380.0}}
    webdata._realized_cache["live"] = {"rows": [{"day": "20261125", "symbol": "SOXL", "qty": 28, "krw": -66_123.0, "pct": -4.4, "fee": 1.0}],
                                       "total_krw": -66_123.0, "at": 0}
    try:
        page = web.render(cfg, "live", "t")
    finally:
        webdata._acct_cache.clear(); webdata._realized_cache.clear()
    assert "실현손익(증권사)" in page and "-66,123원" in page and "11-25" in page
    assert "-66,751원" in page                                                    # 48.37달러 × 오늘 환율 1380


def test_kis_realized_parses_period_profit():
    from autostock.brokers.kis import KISBroker
    class C:
        def call(self, method, path, tr, params):
            assert tr == "TTTS3039R"
            return {"output1": [{"trad_day": "20261127", "ovrs_pdno": "SOXL", "slcl_qty": "10", "ovrs_rlzt_pfls_amt": "12345",
                                 "pftrt": "1.2", "stck_sll_tlex": "0.5"}], "output2": {"ovrs_rlzt_pfls_tot_amt": "12345"}}
    b = KISBroker.__new__(KISBroker); b.c = C(); b.v = "T"; b.cano = "1"; b.prdt = "01"
    r = b.realized("20261101", "20261128")
    assert r["total_krw"] == 12345 and r["rows"][0]["symbol"] == "SOXL" and r["rows"][0]["krw"] == 12345


class FadeMarket(OrbMarket):
    """개장 10분 동안 SOXL 30 → 28.5 (-5%), 저가 28.4."""
    def __init__(self, now, end=28.5):
        super().__init__(now); self.end = end
    def bars(self, s, n=120):
        o = self.now.replace(hour=9, minute=30, second=0, microsecond=0)
        out = []
        for k in range(int((self.now - o).total_seconds() // 60)):
            ts = o + timedelta(minutes=k)
            if s == "SOXL":
                c = 30 + (self.end - 30) * min(k + 1, 10) / 10 if k < 10 else self.px[s]
                out.append(Bar(ts, 30.0 if k == 0 else c, c, min(c, 28.4) if k == 7 and self.end < 29 else c, c, 1000))
            else:
                out.append(Bar(ts, self.px[s], self.px[s], self.px[s], self.px[s], 1000))
        return out[-n:]


def test_open_fade_buys_opposite_after_opening_crash(tmp_path):
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", fee_pct=0.0, max_stop_loss_pct=6,
                              take_profit_max_pct=30, open_fade=True)
    m = FadeMarket(datetime(2026, 1, 5, 9, 38, 30, tzinfo=ET))
    m.px["SOXL"] = 28.5
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    e.tick()
    assert e.st.open is None and "쏠림 확인 대기" in e.orb_status
    m.now += timedelta(minutes=2)                                    # 9:40:30 — 개장 10분 -5%
    e.tick()
    t = e.st.open
    assert t and t.symbol == "SOXL" and t.kind == "fade"
    assert abs(t.take_pct - 2.63) < 0.05 and abs(t.stop_pct - 2.35) < 0.05     # 목표 29.25, 손절 28.4×0.98
    m.now += timedelta(minutes=121)
    e.tick()
    assert e.st.open is None and "120분" in e.st.history[-1]["reason"]
    m.now += timedelta(minutes=1)
    e.tick()
    assert e._entries("fade") == 1 and (e.st.open is None or e.st.open.kind != "fade")


def test_open_fade_skips_small_moves(tmp_path):
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", fee_pct=0.0, open_fade=True)
    m = FadeMarket(datetime(2026, 1, 5, 9, 40, 30, tzinfo=ET), end=29.4)          # -2%
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    e.tick()
    assert e.st.open is None and e.fade_seen == "2026-01-05"


def test_recent_win_rate_scales_entry_size(tmp_path):
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), strategy="orb", fee_pct=0.0, max_stop_loss_pct=6,
                              take_profit_max_pct=30, open_fade=True, recent_size_n=10, capital_krw=2_800_000, usdkrw=1400)
    ev = [{"kind": "buy", "symbol": "SOXL", "qty": 1, "price": 30}, {"kind": "sell", "symbol": "SOXL", "qty": 1, "price": 29, "pnl_usd": -1}] * 6
    with open(tmp_path / "journal_paper.jsonl", "w") as f:
        f.write("\n".join(json.dumps(x) for x in ev) + "\n")
    m = FadeMarket(datetime(2026, 1, 5, 9, 40, 30, tzinfo=ET))
    m.px["SOXL"] = 28.5
    e = Engine(cfg, m, PaperBroker(slippage_pct=0), Brain(dec("HOLD", "")), clock=lambda: m.now)
    assert e._recent() == [False] * 6 and e.recent_factor()[0] == 0.25          # 0승 6패 → (0+1)/(6+2)=12%
    full = e.risk.size(e.st, dec("BUY", "SOXL", stop=2.34), 28.5, e.equity_usd)
    e.tick()
    t = e.st.open
    assert t and full > 8 and t.qty == int(full * 0.25)
    m.px["SOXL"] = 29.3                                                          # 목표(29.25) 도달 → 이익
    m.now += timedelta(seconds=20)
    e.tick()
    assert e.st.open is None and e.ledger["recent"][-1] is True


def test_book_recorder_writes_rows_and_summary(tmp_path, monkeypatch):
    import threading, time
    from autostock import webdata, config as cf
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), bull="SOXL", bear="SOXS")
    monkeypatch.setattr(cf, "load", lambda m=None: cfg)
    class MK:
        def book_levels(self, s):
            return {"asks": [[30.01, 500], [30.02, 800]], "bids": [[30.0, 700]], "last": 30.0}
    monkeypatch.setattr(webdata, "market", lambda c: MK())
    monkeypatch.setattr(webdata.market_hours, "now_et", lambda: datetime(2026, 11, 30, 10, 0, tzinfo=ET))
    webdata.BOOK_STAT.clear()
    stop = threading.Event()
    th = threading.Thread(target=webdata.book_recorder, args=(stop, 0.05)); th.start()
    time.sleep(0.3); stop.set(); th.join()
    rows = [json.loads(x) for x in open(tmp_path / "book" / "SOXL_20261130.jsonl")]
    assert len(rows) >= 2 and rows[0]["a"][0] == [30.01, 500] and rows[0]["s"] == "regular"
    assert "1일치" in webdata.book_summary(cfg) and "2단계" in webdata.book_summary(cfg)


def test_orb_lead_filter_blocks_weak_leaders(orb_rig):
    e, m, _ = orb_rig(orb_lead_min=1.0)
    m.opens.update(AVGO=300.0, AMD=200.0); m.px.update(AVGO=300.6, AMD=200.2)   # NVDA +0.78%, AVGO +0.2%, AMD +0.1% → 평균 0.36%
    m.after, m.px["SOXL"] = [30.8], 30.8
    m.now += timedelta(minutes=1)
    e.tick()
    assert e.st.open is None and "주도주 힘 부족" in e.orb_status
    m.px.update(AVGO=306.0, AMD=204.0)                                           # 평균 (0.78+2+2)/3 = 1.6%
    m.after.append(30.9); m.px["SOXL"] = 30.9
    m.now += timedelta(minutes=1)
    e.tick()
    buys = [x for x in map(json.loads, open(e.log_path)) if x.get("kind") == "buy"]
    assert e.st.open and e.st.open.symbol == "SOXL" and "주도주 평균 +1.6%" in buys[-1]["reason"]


def test_signal_book_logs_filtered_and_taken_and_labels(tmp_path, orb_rig):
    from autostock import signals as sb, web
    e, m, _ = orb_rig(orb_lead_min=1.0, data_dir=str(tmp_path))
    m.opens.update(AVGO=300.0, AMD=200.0); m.px.update(AVGO=300.6, AMD=200.2)
    m.after, m.px["SOXL"] = [30.8], 30.8
    m.now += timedelta(minutes=1)
    e.tick()                                                         # 주도주 약함 → 거름
    m.px.update(AVGO=306.0, AMD=204.0); m.after.append(30.9); m.px["SOXL"] = 30.9
    m.now += timedelta(minutes=1)
    e.tick()                                                         # 산 것
    rs = sb.rows(e.cfg, "paper")
    assert [r["taken"] for r in rs] == [False, True] and "주도주 힘 부족" in rs[0]["why"] and rs[1]["lead"] > 1
    # 결과: 거른 신호(30.8)는 그 뒤 31.5 를 찍고 마감 → 장 마감 정리, 손절·익절 없음
    t0 = datetime.fromisoformat(rs[0]["ts"]).timestamp()
    bars = [[(t0 + 60 * k) * 1000, 31.0, 31.5, 30.7, 31.2, 1] for k in range(1, 400)]
    n = sb.label(e.cfg, "paper", lambda s, since: bars, now=t0 + 8 * 3600)
    rs = sb.rows(e.cfg, "paper")
    assert n == 2 and rs[0]["res"]["exit"] == "장 마감" and abs(rs[0]["res"]["pct"] - ((31.2 / 30.8 - 1) * 100 - 0.6)) < 1e-3
    sm = {(x["kind"], x["taken"]): x for x in sb.summary(rs)}
    assert sm[("orb", False)]["done"] == 1
    html_ = web._signal_book(e.cfg, "paper")
    assert "신호 장부" in html_ and "거른 것" in html_ and "샀다면" in html_
    assert sb.label(e.cfg, "paper", lambda s, since: bars, now=t0 + 8 * 3600) == 0       # 두 번 붙이지 않음


def test_signal_simulate_stop_take_and_pending():
    from autostock import signals as sb
    sig = {"ts": "2026-11-30T10:00:20-05:00", "kind": "fade", "symbol": "SOXL", "ref": 30.0, "stop_pct": 2.0, "take_pct": 3.0, "hold_min": 120}
    t0 = datetime.fromisoformat("2026-11-30T10:01:00-05:00").timestamp() * 1000
    up = [[t0 + k * 60000, 30.1, 31.0 if k == 5 else 30.2, 29.9, 30.1, 1] for k in range(10)]
    assert sb.simulate(sig, up, t0 + 600000)["exit"] == "익절"
    dn = [[t0 + k * 60000, 30.0, 30.1, 29.3 if k == 3 else 29.8, 29.9, 1] for k in range(10)]
    r = sb.simulate(sig, dn, t0 + 600000)
    assert r["exit"] == "손절" and abs(r["pct"] - (-2.0 - 0.6)) < 1e-9
    flat = [[t0 + k * 60000, 30.0, 30.1, 29.9, 30.05, 1] for k in range(10)]
    assert sb.simulate(sig, flat, t0 + 600000) is None                                     # 2시간이 아직 안 지남


def test_us_holidays_and_early_close():
    from autostock import market_hours as mh, extbox
    old = mh.ENABLED
    try:
        mh.ENABLED = ("regular", "pre", "post", "day")
        tg = datetime(2026, 11, 26, 11, 0, tzinfo=ET)                     # 추수감사절: 정규·프리·애프터 모두 닫힘
        assert mh.current(tg) is None and extbox.session(tg) is None
        assert extbox.next_session(tg)[1].astimezone(mh.KST).strftime("%m-%d %H:%M") == "11-27 10:00"  # 금요일 주간거래
        mh.ENABLED = ("regular",)
        assert mh.next_open(tg).strftime("%m-%d %H:%M") == "11-27 09:30"
        mh.ENABLED = ("regular", "pre", "post", "day")
        bf = datetime(2026, 11, 27, 12, 30, tzinfo=ET)                    # 다음 날 조기폐장: 13:00 마감
        s = mh.current(bf)
        assert s.name == "regular" and s.close.hour == 13 and mh.minutes_to_close(bf) == 30
        assert mh.current(datetime(2026, 11, 27, 13, 30, tzinfo=ET)).name == "post"
        assert extbox.session(datetime(2026, 11, 27, 17, 30, tzinfo=ET)) is None          # 애프터도 17:00 에 끝
        assert mh.current(datetime(2026, 11, 28, 11, 0, tzinfo=ET)) is None               # 토요일
        assert mh.current(datetime(2026, 11, 30, 10, 0, tzinfo=ET)).name == "regular"     # 월요일 정상
        assert mh.current(datetime(2026, 12, 25, 10, 0, tzinfo=ET)) is None               # 성탄절
    finally:
        mh.ENABLED = old


def test_discover_filters_picks_and_paper_trades(tmp_path):
    import os
    from autostock import discover as dc, web
    day = 1764600000
    def quote(sym, rng="5d", interval="5m"):
        px = {"GOOD": 20.0, "TINY": 1.5, "CHASE": 10.0, "QQQ": 500.0}.get(sym)
        if px is None:
            return None
        vol = 2_000_000 if sym != "TINY" else 100
        bars = [(day + 300 * k, px, px * 1.01, px * 0.99, px, vol) for k in range(10)]
        return {"meta": {}, "bars": bars}
    book = dc.Book(str(tmp_path / "d"), 1400)
    P = lambda s, b, st, tg: dc.Pick(symbol=s, name=s, theme="뇌-컴퓨터", thesis="근거", buy_below=b, stop=st, target=tg, confidence=0.6, horizon_days=20)
    picks = dc.Picks(market_note="메모", picks=[P("good", 19.5, 18.0, 25.0), P("TINY", 1.4, 1.2, 2.0), P("CHASE", 11.0, 9.0, 14.0),
                                                 P("NONE", 5, 4, 6), P("GOOD", 19, 18, 25)])
    now = datetime(2026, 12, 1, 10, 0, tzinfo=ET)
    rows = book.add_picks(picks, {"usd": 0.12, "search": 3}, now, quote)
    why = {r["symbol"]: (r["ok"], r["why"]) for r in rows[::-1]}
    assert why["GOOD"][0] and not why["TINY"][0] and "뒤쫓기" in why["CHASE"][1] and "시세 없음" in why["NONE"][1]
    assert sum(r["symbol"] == "GOOD" for r in rows) == 2 and "이미" in rows[-1]["why"]                # 같은 종목 두 번은 거름
    assert [o["symbol"] for o in book.s["orders"]] == ["GOOD"] and book.s["cost_usd"] == 0.12
    # 저점(19.5) 아래로 내려오면 가상 매수 → 목표(25) 도달하면 매도
    def dip(sym, rng="5d", interval="5m"):
        if sym == "GOOD":
            return {"meta": {}, "bars": [(day + 9000, 19.8, 19.9, 19.3, 19.6, 1)]}
        return quote(sym, rng, interval)
    book.s["checked"] = 0
    book.step(now, dip)
    pos = book.s["positions"]["GOOD"]
    assert pos["entry"] == 19.5 and pos["qty"] == int(1e7 / 1400 * 0.10 / 19.5) and not book.s["orders"]
    def up(sym, rng="5d", interval="5m"):
        if sym == "GOOD":
            return {"meta": {}, "bars": [(day + 99000, 24, 25.5, 23.9, 25.2, 1)]}
        return quote(sym, rng, interval)
    book.s["checked"] = 0
    book.step(now + timedelta(days=2), up)
    assert not book.s["positions"]
    sm = book.summary(quote)
    assert sm["n"] == 1 and sm["wins"] == 1 and sm["ret_pct"] > 0 and sm["sells"][0]["why"] == "목표 도달"
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    import autostock.discover as dmod
    old = dmod.chart; dmod.chart = quote
    try:
        os.rename(tmp_path / "d", tmp_path / "discover")
        page = web.render_ai(cfg, "t", view="picks")
    finally:
        dmod.chart = old
    assert "오토<i>스탁</i>" in page and "장전 판단" in page and "GOOD" in page and "TINY" in page and "&lt; $2" in page


def test_discover_schedule_skips_holidays():
    from autostock import discover as dc
    assert dc.due(datetime(2026, 11, 30, 8, 35, tzinfo=ET), "") == "2026-11-30 08:30"
    assert dc.due(datetime(2026, 11, 30, 8, 35, tzinfo=ET), "2026-11-30 08:30") == ""          # 하루 한 번만
    assert dc.due(datetime(2026, 11, 30, 7, 35, tzinfo=ET), "") == ""                          # 개장 1시간 전 전에는 안 함
    assert dc.due(datetime(2026, 11, 26, 8, 35, tzinfo=ET), "") == ""                          # 추수감사절
    assert dc.due(datetime(2026, 11, 28, 8, 35, tzinfo=ET), "") == ""                          # 토요일
    assert [dc.tradable(datetime(2026, 11, 30, h, m, tzinfo=ET)) for h, m in ((3, 0), (5, 0), (10, 0), (17, 0), (20, 30))] == \
        ["", "pre", "regular", "post", ""]
    assert dc.tradable(datetime(2026, 11, 27, 14, 0, tzinfo=ET)) == "post"                    # 조기폐장일 13:00 이후는 애프터
    assert dc.tradable(datetime(2026, 11, 26, 10, 0, tzinfo=ET)) == ""


def test_discover_live_book_places_real_orders_through_trader(tmp_path):
    from autostock import discover as dc
    day = 1764600000
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, sym, qty, ref))
        return (qty, ref * (1.003 if side == "buy" else 0.997))
    seq = {"px": 19.4}
    def quote(sym, rng="5d", interval="5m"):
        px = seq["px"] if sym == "GOOD" else 500.0
        return {"meta": {"exchangeName": "NMS"}, "bars": [(day + 300 * len(calls) + 1, px, px + 0.1, px - 0.2, px, 1_000_000)]}
    paper = dc.Book(str(tmp_path / "p"), 1400)
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, dc.LIVE_FRAC, dc.LIVE_MAX_POS, trader)
    paper.s["orders"].append({"symbol": "GOOD", "buy_below": 19.5, "stop": 18.0, "target": 25.0, "horizon_days": 20,
                              "ts": "x", "expires": "2099-01-01T00:00:00+00:00", "thesis": "t", "theme": "t", "confidence": .5})
    dc.mirror(paper, live, 0)
    now = datetime(2026, 12, 1, 10, 0, tzinfo=ET)
    live.step(now, quote)
    budget_usd = 1_000_000 / 1400
    assert calls[0][:2] == ("buy", "GOOD") and calls[0][2] == int(budget_usd * 0.25 / 19.4)
    pos = live.s["positions"]["GOOD"]
    assert abs(pos["entry"] - 19.4 * 1.003) < 1e-9 and not live.s["orders"]
    seq["px"] = 17.5                                                                     # 손절 아래 → 실제 매도
    live.step(now + timedelta(hours=1), quote)
    assert calls[-1][0] == "sell" and calls[-1][2] == pos["qty"] and not live.s["positions"]
    sm = live.summary(quote)
    assert sm["n"] == 1 and sm["wins"] == 0
    # 실제 주문이 실패하면 대기 주문을 유지하고, 세 번 실패하면 포기
    fail_live = dc.Book(str(tmp_path / "f"), 1400, 1_000_000, dc.LIVE_FRAC, dc.LIVE_MAX_POS, lambda *a: None)
    dc.mirror(paper, fail_live, 0)
    seq["px"] = 19.4
    for k in range(3):
        fail_live.s["checked"] = 0
        for o in fail_live.s["orders"]:
            o["tried"] = 0                                                           # 4분 간격이 지났다고 침
        fail_live.step(now + timedelta(minutes=5 * k), quote)
    assert not fail_live.s["orders"] and not fail_live.s["positions"]
    assert dc.YAHOO_EXCH["NYQ"] == "NYS" and dc.exch_code("GOOD", quote) == "NAS"


def test_discover_track_scores_recommendations(tmp_path):
    import os
    from autostock import discover as dc, web
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=ET).timestamp()
    day = lambda k: t0 + 86400 * k + 3600 * 7
    def quote(sym, rng="1y", interval="1d"):
        if sym == "QQQ":
            return {"meta": {}, "bars": [(t0 - 86400, 100, 100, 100, 100, 1)] + [(day(k), 100, 101, 99, 100 + k * 0.1, 1) for k in range(1, 30)]}
        if sym == "WIN":     # 꾸준히 올라 5일째 목표(12) 돌파
            return {"meta": {}, "bars": [(day(k), 10 + k * 0.3, 10 + k * 0.5, 10 + k * 0.2, 10 + k * 0.4, 1) for k in range(1, 30)]}
        if sym == "LOSE":    # 바로 빠져 손절(9)
            return {"meta": {}, "bars": [(day(k), 10 - k * 0.2, 10 - k * 0.1, 10 - k * 0.3, 10 - k * 0.25, 1) for k in range(1, 30)]}
    folder = tmp_path / "discover"; folder.mkdir()
    rec = {"ts": datetime.fromtimestamp(t0, ET).isoformat(), "note": "n", "usage": {"usd": 0.1, "search": 2}, "picks": [
        {"symbol": "WIN", "name": "W", "theme": "우주", "thesis": "t", "buy_below": 9.8, "stop": 9.0, "target": 12.0, "confidence": .6, "horizon_days": 20, "ok": True, "why": "", "last": 10.0},
        {"symbol": "LOSE", "name": "L", "theme": "양자", "thesis": "t", "buy_below": 9.8, "stop": 9.0, "target": 12.0, "confidence": .5, "horizon_days": 20, "ok": True, "why": "", "last": 10.0},
        {"symbol": "XX", "name": "X", "theme": "-", "thesis": "t", "buy_below": 1, "stop": .5, "target": 2, "confidence": .1, "horizon_days": 5, "ok": False, "why": "시세 없음", "last": None}]}
    (folder / "picks.jsonl").write_text(json.dumps(rec, ensure_ascii=False) + "\n")
    res = dc.track(str(folder), quote)
    by = {x["symbol"]: x for x in res["picks"]}
    assert set(by) == {"WIN", "LOSE"}                                                  # 시세 없던 추천은 채점 안 함
    assert by["WIN"]["first"] == "목표 먼저" and by["LOSE"]["first"] == "손절 먼저"
    assert by["WIN"]["r5"] == pytest.approx((12.0 / 10 - 1) * 100) and by["WIN"]["x5"] > 0 and by["LOSE"]["x5"] < 0
    assert by["LOSE"]["dip_hit"] and tuple(res["summary"]["beat5"]) == (50.0, 2) and tuple(res["summary"]["target_first"]) == (50.0, 2)
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    page = web.render_ai(cfg, "t", view="picks")
    assert "추천 성적" not in page                                  # 12/9 사용자: AI 추천 탭에서 뺌 (채점 자체는 계속)


def test_discover_long_term_picks_tracked(tmp_path):
    import os
    from autostock import discover as dc, web
    t0 = datetime(2026, 1, 5, 12, 30, tzinfo=ET).timestamp()
    day = lambda k: t0 + 86400 * k
    def quote(sym, rng="5y", interval="1d"):
        if sym == "QQQ":
            return {"meta": {}, "bars": [(t0 - 86400, 100, 100, 100, 100, 1)] + [(day(k), 100, 100, 100, 100 + k * 0.05, 1) for k in range(1, 300)]}
        if sym == "LEAD":
            return {"meta": {}, "bars": [(t0 - 86400, 20, 20, 20, 20, 1)] + [(day(k), 20, 20, 20, 20 + k * 0.1, 1) for k in range(1, 300)]}
        return None
    folder = str(tmp_path / "discover")
    lp = dc.LongPicks(note="n", picks=[dc.LongPick(symbol="lead", name="Lead Co", theme="뇌-컴퓨터", thesis="t", moat="m", catalysts="c", risks="r",
                                                   invalidation="i", buy_zone_low=18, buy_zone_high=21, horizon_years=3, confidence=.6),
                                       dc.LongPick(symbol="NOPE", name="N", theme="-", thesis="t", moat="m", catalysts="c", risks="r",
                                                   invalidation="i", buy_zone_low=1, buy_zone_high=2, horizon_years=2, confidence=.3)])
    now_quote = lambda sym, rng="1mo", interval="1d": ({"meta": {}, "bars": [(t0 - 86400, 20, 20, 20, 20, 1)]} if sym == "LEAD" else None)
    rows = dc.add_long(folder, lp, {"usd": .2}, datetime.fromtimestamp(t0, ET), now_quote)   # 추천 시점 가격 20
    assert rows[0]["symbol"] == "LEAD" and rows[0]["last"] == 20 and "시세 없음" in rows[1]["why"]
    assert "LEAD" in dc.long_context(folder)
    res = dc.track_long(folder, quote)
    x = res["picks"][0]
    assert x["symbol"] == "LEAD" and x["1개월"] == pytest.approx((20 + 2.1) / 20 * 100 - 100) and x["1년"] > 0 and x["1년_x"] > 0
    assert res["summary"]["n"] == 1 and tuple(res["summary"]["beat_1년"]) == (100.0, 1)
    assert dc.due_long(datetime(2026, 11, 30, 12, 40, tzinfo=ET), "") == "2026-11-30"
    assert dc.due_long(datetime(2026, 11, 30, 12, 40, tzinfo=ET), "2026-11-30") == ""
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    page = web.render_ai(cfg, "t", view="picks")
    assert "장기 후보" not in page                                  # 12/9 사용자: 화면에서 뺌


def test_trade_day_groups_all_sessions_of_one_us_day():
    from autostock import web
    d = lambda s: web.trade_day(s).isoformat()
    assert d("2026-11-30T05:00:00-05:00") == "2026-11-30"          # 프리마켓
    assert d("2026-11-30T10:00:00-05:00") == "2026-11-30"          # 정규장
    assert d("2026-11-30T18:30:00-05:00") == "2026-11-30"          # 애프터마켓
    assert d("2026-11-29T21:00:00-05:00") == "2026-11-30"          # 주간거래 (한국 11/30 오전 11시) → 그 다음 미국 거래일
    assert d("2026-11-30T11:00:00+09:00") == "2026-11-30"          # 한국 시각으로 적힌 주간거래 기록도 같음


def test_live_chart_other_timeframes_use_tf_bars_and_tf_forecast(tmp_path, monkeypatch):
    from autostock import webdata, board
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), modes=("live",))
    store = webdata.BarStore(str(tmp_path / "b.json"))
    t0 = int(datetime(2026, 11, 27, 9, 30, tzinfo=ET).timestamp() * 1000)
    yb = [[t0 + k * 300_000, 30, 30.5, 29.5, 30 + k * 0.01, 100] for k in range(300)]
    monkeypatch.setattr(board, "bars", lambda sym, tf, ttl=20: yb)
    asked = []
    class Rec:
        def view(self, sym, tf, since=0):
            asked.append(tf); return {"label": "x", "pts": []}
    monkeypatch.setattr(board, "REC", Rec())
    monkeypatch.setattr(webdata, "market", lambda c: None)
    ev = [{"kind": "buy", "symbol": "SOXL", "ts": datetime.fromtimestamp((t0 + 3_000_000) / 1000, ET).isoformat(), "price": 30.1, "qty": 3}]
    d = webdata.chart(cfg, "live", "SOXL", 120, store, {"open": None}, {}, ev, tf="5m")
    assert d["tf"] == "5m" and len(d["bars"]) == 300 and asked == ["5m"] and d["vwap"] is None
    assert len(d["marks"]) == 1 and d["marks"][0]["k"] == "buy"                      # 18시간보다 오래된 매매도 긴 단위에서는 보임
    d1 = webdata.chart(cfg, "live", "SOXL", 120, store, {"open": None}, {}, ev)
    assert d1["tf"] == "1m"


def test_regular_only_ignores_ext_toggle(tmp_path):
    from autostock import config as cf
    s = dataclasses.replace(Settings(), data_dir=str(tmp_path), mode="live", sessions=("regular",), regular_only=True)
    cf.write_override(str(tmp_path), "live", "ext_trading", True)
    assert cf.apply_overrides(s).sessions == ("regular",)
    s2 = dataclasses.replace(s, regular_only=False)
    assert "pre" in cf.apply_overrides(s2).sessions


def test_ai_tab_shows_live_holdings_with_prices(tmp_path, monkeypatch):
    import os
    from autostock import discover as dc, web, config as cf
    lc = dataclasses.replace(Settings(), data_dir=str(tmp_path), mode="live", discover_live_krw=1_600_000,
                             discover_live_per_krw=200_000, discover_live_max=8, usdkrw=1400)
    assert dc.live_sizing(lc) == (0.125, 8)
    book = dc.Book(str(tmp_path / "discover_live"), 1400, 1_600_000, 0.125, 8)
    book.s["positions"]["ABCD"] = {"qty": 10, "entry": 10.0, "stop": 9.0, "target": 13.0, "ts": "2026-12-01T10:00:00-05:00",
                                   "until": "2027-01-01T00:00:00-05:00", "thesis": "t", "theme": "우주"}
    book.s["prices"] = {"ABCD": 11.0}; book.save()
    monkeypatch.setattr(cf, "load", lambda m=None: lc)
    monkeypatch.setattr(dc, "chart", lambda *a, **k: None)
    from autostock import webdata
    monkeypatch.setattr(webdata, "_acct_cache", {})
    page = web.render_ai(dataclasses.replace(lc, mode="paper"), "t", view="me")                 # 잔고를 아직 못 받음 → AI 장부로
    assert "잔고를 불러오는 중" in page and "$110.00" in page and "154,000원" in page and "+$10.00 (+10.0%)" in page and "10주 · ABCD" in page
    assert "산 값 <b>$10.00</b> → 지금 <b class=up>$11.00</b>" in page
    assert "손절 $9.00 (-10.0%)" in page and "목표 $13.00 (+30.0%)" in page and "익절선 $" not in page
    # 증권사 잔고가 있으면 계좌 전체를 토스처럼: 큰 금액 순, 이름·수량 / 평가금액·손익. AI 가 맡은 종목만 손절선 표시
    monkeypatch.setattr(webdata, "_acct_cache", {"live": {"holdings": [
        {"symbol": "ABCD", "name": "에이비", "qty": 10, "avg": 10.0, "last": 11.0, "value": 110.0, "pnl": 10.0, "pnl_pct": 10.0},
        {"symbol": "FTNT", "name": "포티넷", "qty": 30, "avg": 140.0, "last": 150.0, "value": 4500.0, "pnl": 300.0, "pnl_pct": 7.14}],
        "summary": {"usd_rate": 1400.0, "total_krw": 9_000_000, "cash_krw": 1_000_000}}})
    page = web.render_ai(dataclasses.replace(lc, mode="paper"), "t", view="me")
    # 12/17 사용자: 계좌 총자산(홈과 같은 값) → 미국(달러 먼저, 원화 아래) → 국내 → 주문 → 매매
    assert "<div class=tot>9,000,000원</div>" in page and "보유 주식 평가손익 +434,000원 (+7.2%)" in page
    assert "<h2>미국 주식 2<span class=h2r>$4,610.00 · 6,454,000원</span></h2>" in page
    assert page.index("포티넷") < page.index("에이비") and "$4,500.00" in page and "+$300.00 (+7.1%)" in page and "6,300,000원" in page
    assert page.count("<span class='bd buy'>AI</span>") == 1 and "30주 · FTNT · 직접" in page
    assert "산 값 <b>$140.00</b> → 지금 <b class=up>$150.00</b>" in page                    # 직접 산 종목도 산 값·지금 가격
    book.s["positions"]["ABCD"]["stop"] = 10.5; book.save()                                  # 값이 올라 손절선이 산 값 위로 → 익절선
    page = web.render_ai(dataclasses.replace(lc, mode="paper"), "t", view="me")
    assert "익절선 $10.50 (+5.0%)" in page


def test_buy_now_picks_top_confidence_and_buys_at_current_price(tmp_path):
    from autostock import discover as dc
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, sym, qty, ref)); return (qty, ref)
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, trader)
    R = lambda s, conf, last, stop=None, tgt=None, hard="": {"symbol": s, "confidence": conf, "last": last, "hard": hard, "stop": stop or last * 0.9,
                                                            "target": tgt or last * 1.2, "horizon_days": 10, "thesis": "t", "theme": "t"}
    rows = [R("LOW", .4, 10), R("MID", .6, 10), R("TOP", .8, 20), R("TINY", .9, 1.5, hard="price"), R("BAD", .95, 10, stop=11)]
    now = datetime(2026, 12, 4, 7, 31, tzinfo=ET)
    assert dc.buy_now(rows, live, now) == ["BAD", "TOP", "MID"]          # 확신도 순, 최대 3개, 거를 것 거름 (BAD: 손절가가 틀려 지금가 기준으로 다시 잡음)
    bad = next(o for o in live.s["orders"] if o["symbol"] == "BAD")
    assert bad["stop"] < 10 < bad["target"]
    assert next(o for o in live.s["orders"] if o["symbol"] == "TOP")["buy_below"] == round(20 * 1.03, 4)
    day = int(now.timestamp())
    px = {"TOP": 20.1, "MID": 10.05}
    q = lambda sym, rng="5d", interval="5m": {"meta": {}, "bars": [(day + 60, px.get(sym, 500), px.get(sym, 500) * 1.005, px.get(sym, 500) * 0.995, px.get(sym, 500), 1000)]}
    live.step(now + timedelta(minutes=5), q)                               # 다음 확인 때 지금가 근처로 바로 체결
    assert set(live.s["positions"]) == {"TOP", "MID"} and {c[1] for c in calls} == {"TOP", "MID"}
    assert next(c for c in calls if c[1] == "TOP")[2] == int(1_000_000 / 1400 * 0.2 / 20.1)


def test_engine_off_idles_unless_holding(tmp_path):
    from autostock.__main__ import engine_off_plan
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), mode="live", engine_off=True)
    assert engine_off_plan(cfg) == "idle"
    (tmp_path / "state_live.json").write_text(json.dumps({"open": {"symbol": "SOXL", "qty": 3}}))
    assert engine_off_plan(cfg) == "exit_only"                                        # 들고 있으면 청산만 관리
    assert engine_off_plan(dataclasses.replace(cfg, engine_off=False)) == ""


def test_seed_from_recent_buys_best_recent_picks_at_current_price(tmp_path):
    import os
    from autostock import discover as dc
    folder = tmp_path / "discover"; folder.mkdir()
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET)
    P = lambda s, c, last, why="": {"symbol": s, "name": s, "theme": "t", "thesis": "t", "confidence": c, "last": last,
                                     "buy_below": last * .95, "stop": 4.0, "target": 9.0, "horizon_days": 10, "ok": not why, "why": why}
    old = {"ts": (now - timedelta(hours=50)).isoformat(), "picks": [P("OLD", .9, 5)]}                # 36시간 지남 → 제외
    rec = {"ts": (now - timedelta(hours=10)).isoformat(), "picks": [P("AAA", .8, 5), P("BBB", .7, 6), P("CCC", .6, 7),
                                                                   P("LOW", .4, 5), P("TINY", .9, 1.5, "주가 $1.50 < $2")]}
    (folder / "picks.jsonl").write_text("\n".join(json.dumps(r) for r in (old, rec)) + "\n")
    q = lambda sym, rng="5d", interval="5m": {"meta": {}, "bars": [(1, 1, 1, 1, {"AAA": 5.5, "BBB": 9.5, "CCC": 7.1}.get(sym, 5), 1)]}
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5)
    got = dc.seed_from_recent(str(folder), live, now, q)
    assert got == ["AAA", "BBB", "CCC"]                           # BBB 는 지금 가격(9.5)이 목표(9) 위 → 지금가 기준으로 손절·목표 다시 잡고 삼. 확신 낮음·$2 미만·오래된 것 제외
    assert live.s["orders"][0]["buy_below"] == round(5.5 * 1.03, 4)
    assert dc.seed_from_recent(str(folder), live, now, q) == []    # 이미 주문이 있으면 다시 안 걺
    nxt = dc.next_run_kst(datetime(2026, 12, 4, 17, 0, tzinfo=ET))   # 금요일 오후 → 다음 회차는 월요일 07:30 ET
    assert nxt.strftime("%m-%d %H:%M") == "12-07 22:30"


def test_trader_failure_reason_shown_on_order(tmp_path):
    from autostock import discover as dc
    def trader(side, sym, qty, ref):
        trader.last_error, trader.sent = "APBK0918 주문 거절", False; return None      # 증권사가 거절 → 주문 없음
    trader.last_error = ""
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, trader)
    live.s["orders"].append({"symbol": "AAA", "buy_below": 5.05, "stop": 4, "target": 9, "horizon_days": 10, "ts": "x",
                             "expires": "2099-01-01T00:00:00+00:00", "thesis": "t", "theme": "t", "confidence": .8})
    q = lambda sym, rng="5d", interval="5m": {"meta": {}, "bars": [(1, 5, 5.01, 4.99, 5, 1)]}
    live.step(datetime(2026, 12, 4, 10, 0, tzinfo=ET), q)
    assert live.s["orders"][0]["err"] == "APBK0918 주문 거절" and live.s["orders"][0]["fails"] == 1
    assert not live.s["sent"]                                                     # 거절된 주문은 '오늘 주문함'에 안 셈 → 다시 시도 가능


def _live_order(sym, px, now):
    return {"symbol": sym, "buy_below": round(px * 1.03, 4), "stop": px * .9, "target": px * 1.2, "horizon_days": 10,
            "ts": now.isoformat(), "expires": (now + timedelta(hours=20)).isoformat(), "thesis": "t", "theme": "t", "confidence": .8}


def test_live_order_sent_but_unconfirmed_is_never_resent_and_late_fill_is_adopted(tmp_path):
    """12/4 사고 재현: 주문이 증권사에 들어갔는데 20초 안에 체결 확인이 안 되면, 예전엔 '실패'로 보고 4분마다 다시 주문했다
    (나중에 전부 체결 → 한도의 몇 배). 이제는 같은 종목을 다시 주문하지 않고, 계좌에 나타나면 장부에 넣어 관리한다."""
    from autostock import discover as dc
    acct = {"holdings": [], "open": []}
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, sym, qty))
        trader.sent, trader.last_error = True, "체결 확인 안 됨"
        acct["open"].append({"symbol": sym, "side": side, "qty": qty, "price": ref * 1.03})   # 증권사엔 주문이 살아 있음
        return None
    trader.account = lambda: acct
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, trader, rules=True, atr_fn=lambda s_: 0.05)
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET)
    live.s["orders"].append(_live_order("EROC", 7.0, now))
    t = int(now.timestamp())
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 7.0, 7.02, 6.98, 7.0, 1)]}
    live.step(now, q)
    assert len(calls) == 1 and not live.s["orders"] and live.s["sent"][0]["res"] == "uncertain"
    # 대기 주문이 다시 생겨도(재추천·자동 채우기) 같은 종목은 다시 안 보냄
    for k in range(1, 6):
        live.s["orders"].append(_live_order("EROC", 7.0, now))
        live.s["checked"] = 0
        live.step(now + timedelta(minutes=5 * k), q)
    assert len(calls) == 1
    # 장이 열리고 늦게 체결 → 계좌에 나타남 → 장부에 넣고 추적 손절로 관리
    acct["open"].clear(); acct["holdings"].append({"symbol": "EROC", "qty": 28, "avg": 7.1, "last": 7.3})
    live.step(now + timedelta(hours=1), q)
    pos = live.s["positions"]["EROC"]
    assert pos["qty"] == 28 and pos["entry"] == 7.1 and pos["plan"] == "trail" and live.s["sent"][0]["res"] == "late_fill"
    assert pos["stop"] < 7.3


def test_live_buy_checks_real_account_before_ordering(tmp_path):
    from autostock import discover as dc
    acct = {"holdings": [{"symbol": "FTNT", "qty": 30, "avg": 140, "last": 150}],
            "open": [{"symbol": "BFLY", "side": "buy", "qty": 25, "price": 5.6}]}
    calls = []
    def trader(side, sym, qty, ref):
        calls.append(sym); acct["holdings"].append({"symbol": sym, "qty": qty, "avg": ref, "last": ref}); return (qty, ref)
    trader.account = lambda: acct
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 2, trader)
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET)
    for sym in ("FTNT", "BFLY", "AAA"):
        live.s["orders"].append(_live_order(sym, 10.0, now))
    t = int(now.timestamp())
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 10.0, 10.02, 9.98, 10.0, 1)]}
    live.step(now, q)
    assert calls == ["AAA"]                                         # 계좌에 있는 FTNT·미체결 걸린 BFLY 는 안 삼
    tr = [json.loads(x) for x in open(live.p("trades.jsonl"))]
    assert {x["symbol"]: x["why"] for x in tr if x["kind"] == "skip"} == {"FTNT": "이미 계좌에 있는 종목", "BFLY": "미체결 주문이 걸려 있는 종목"}
    # 하루 주문 한도(DAILY_ORDERS, 보유 종목 수 한도와 따로): 팔고 나서 자리가 나도 그날은 그만큼만 주문
    old = dc.DAILY_ORDERS
    dc.DAILY_ORDERS = 2
    live.s["orders"].append(_live_order("BBB", 10.0, now)); live.s["checked"] = 0
    live.step(now + timedelta(minutes=5), q)
    assert calls == ["AAA", "BBB"]
    live.s["positions"].clear(); live.s["checked"] = 0
    live.s["orders"].append(_live_order("CCC", 10.0, now))
    live.step(now + timedelta(minutes=10), q)
    assert calls == ["AAA", "BBB"] and live.s["orders"][0]["err"].startswith("오늘 주문 2번")
    dc.DAILY_ORDERS = old
    # 계좌 조회가 안 되면 사지 않음
    live2 = dc.Book(str(tmp_path / "l2"), 1400, 1_000_000, 0.2, 5, trader, account_fn=lambda: (_ for _ in ()).throw(RuntimeError("x")))
    live2.s["orders"].append(_live_order("DDD", 10.0, now))
    live2.step(now, q)
    assert "DDD" not in calls and live2.s["orders"][0]["err"].startswith("계좌 조회 실패")


def test_live_adopts_requested_holdings_and_drops_sold_ones(tmp_path):
    from autostock import discover as dc
    acct = {"holdings": [{"symbol": "EROC", "qty": 100, "avg": 7.2, "last": 7.4}, {"symbol": "SOXS", "qty": 117, "avg": 38, "last": 35}],
            "open": []}
    def trader(side, sym, qty, ref):
        return (qty, ref)
    trader.account = lambda: acct
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, trader, rules=True, atr_fn=lambda s_: 0.05, adopt=["eroc"])
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET)
    t = int(now.timestamp())
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 7.4, 7.45, 7.35, 7.4, 1)]}
    live.step(now, q)
    assert set(live.s["positions"]) == {"EROC"} and live.s["positions"]["EROC"]["qty"] == 100   # 정한 종목만 넘겨받음 (SOXS 는 안 건드림)
    assert live.buy_block("NEW", 100, now, live._account())[0] == "AI 예산을 다 씀"            # 넘겨받은 금액이 예산을 넘으면 새로 안 삼
    acct["holdings"] = [h for h in acct["holdings"] if h["symbol"] != "EROC"]                   # 사용자가 직접 팖
    for k in range(dc.GONE_CHECKS):
        live.s["checked"] = 0
        live.step(now + timedelta(minutes=k + 1), q)
    assert not live.s["positions"] and live.s["adopted"] == ["EROC"]
    live.step(now + timedelta(minutes=30), q)
    assert not live.s["positions"]                                                              # 한 번 넘겨받은 건 다시 안 넘겨받음


def test_news_step_event_buys_fast_and_skips_chased(tmp_path):
    """속보 → (웹 검색 없이) 한 번의 판단으로 종목까지 → 시세 확인 → 바로 주문. 이미 25% 넘게 오른 종목은 안 삼."""
    from autostock import discover as dc
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path), model="claude-haiku-5-5")
    folder = str(tmp_path / "discover")
    book = dc.Book(folder, 1400)
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, sym)); return (qty, ref)
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, trader, rules=True, atr_fn=lambda s_: 0.05)
    now = datetime(2026, 12, 4, 10, 5, tzinfo=ET)
    heads = [{"ts": now.timestamp(), "publisher": "백악관 행정명령", "title": "Executive order directs federal agencies to upgrade cyber defenses", "tickers": []}]
    FP = lambda s_, c: dc.FastPick(symbol=s_, name=s_, reason="정부 보안 지출 수혜", confidence=c)
    alert = dc.Alert(is_event=True, headline=heads[0]["title"], why="정부 보안 지출 확대", confidence=.8,
                     picks=[FP("SMALL", .8), FP("HOT", .85), FP("MEH", .55)])
    t = int(now.timestamp())
    px = {"SMALL": (20.0, 19.0), "HOT": (30.0, 22.0), "MEH": (10.0, 10.0)}   # (지금, 전일 종가): HOT 은 이미 +36%
    def quote(sym, rng="5d", interval="5m", prepost=False):
        last, prev = px.get(sym, (100.0, 100.0))
        return {"meta": {"chartPreviousClose": prev, "exchangeName": "NMS"}, "bars": [(t - 60, last, last * 1.002, last * .998, last, 2_000_000)]}
    seen = []
    r = dc.news_step(cfg, folder, lambda: (book, live), now, fetch=lambda qs: heads, screen=lambda h: (seen.append(h), (alert, {"usd": 0.001}))[1],
                     quote_fn=quote, atr_fn=lambda s_: 0.05)
    assert r["bought"] == ["SMALL"] and ("buy", "SMALL") in calls and "SMALL" in live.s["positions"]   # 기다리지 않고 바로 체결
    assert "HOT" not in live.s["positions"] and "MEH" not in live.s["positions"]                       # 뒤쫓기 · 확신 0.6 미만
    assert live.s["positions"]["SMALL"]["plan"] == "trail"
    assert dc.news_step(cfg, folder, lambda: (book, live), now, fetch=lambda qs: heads, screen=lambda h: (alert, {}), quote_fn=quote) is None   # 같은 제목 다시 안 봄
    assert len(seen) == 1
    calm = dc.Alert(is_event=False, headline="", why="", confidence=.2, picks=[])
    r2 = dc.news_step(cfg, folder, lambda: (book, live), now, fetch=lambda qs: [{**heads[0], "title": "Stocks mixed as investors await data"}],
                      screen=lambda h: (calm, {"usd": 0.001}), quote_fn=quote)
    assert r2["bought"] == []
    lines = [json.loads(x) for x in open(tmp_path / "discover" / "news.jsonl")]
    assert [x["kind"] for x in lines] == ["alert", "event", "alert"] and lines[1]["bought"] == ["SMALL"]
    assert dc.news_state(folder)["event_n"] == 1


def test_news_feeds_are_parsed_and_filtered(monkeypatch):
    from autostock import discover as dc
    now = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc).timestamp()
    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel>
      <item><title>Acme Defense Awarded $1.2 Billion Army Contract</title><description>RALEIGH -- Acme Defense (NASDAQ: ACME) today ...</description>
        <pubDate>Fri, 04 Dec 2026 14:58:00 GMT</pubDate></item>
      <item><title>Local Bakery Celebrates 10 Years &amp; Counting</title><pubDate>Fri, 04 Dec 2026 14:59:00 GMT</pubDate></item>
      <item><title>Old News Corp Signs Contract</title><pubDate>Thu, 03 Dec 2026 09:00:00 GMT</pubDate></item></channel></rss>"""
    atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Imposing Tariffs on Imported Semiconductors</title>
      <updated>2026-12-04T14:55:00Z</updated><summary>By the authority vested in me ...</summary></entry></feed>"""
    items = dc.parse_feed(rss, "PR Newswire", now)
    assert [h["title"] for h in items] == ["Acme Defense Awarded $1.2 Billion Army Contract", "Local Bakery Celebrates 10 Years & Counting"]
    assert items[0]["tickers"] == ["ACME"]                                                       # 90분 넘은 기사는 뺌
    assert [bool(dc.WIRE_WORDS.search(h["title"])) for h in items] == [True, False]              # 보도자료는 시장 움직일 말이 있는 것만
    a = dc.parse_feed(atom, "백악관 행정명령", now)
    assert a and a[0]["title"].startswith("Imposing Tariffs")
    pages = {"w": rss, "h": atom}
    monkeypatch.setattr(dc, "_get", lambda url, timeout: pages[url] if url in pages else (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(dc, "news_headlines", lambda qs, timeout=10: [{"ts": now, "publisher": "Yahoo", "title": "Y", "tickers": []}])
    monkeypatch.setattr(dc.time, "time", lambda: now)
    st = {}
    got = dc.gather_news(["q"], st, feeds=(("Wire", "w", True), ("WH", "h", False), ("Down", "x", True)))
    assert sorted(h["title"] for h in got) == ["Acme Defense Awarded $1.2 Billion Army Contract", "Imposing Tariffs on Imported Semiconductors", "Y"]
    assert st["Wire"]["n"] == 2 and st["Wire"]["kept"] == 1 and st["Down"]["err"] == "TimeoutError" and st["Yahoo 검색"]["n"] == 1

def test_kis_buy_now_uses_marketable_limit_above_ask(kis):
    c, b = kis("real")
    seen = {}
    b.book = lambda sym: (10.05, 10.10)                       # (매수호가, 매도호가)
    b._order = lambda side, sym, qty, limit: seen.update(side=side, limit=limit) or None
    b.buy_now("ABCD", 3, 10.0)
    assert seen == {"side": "buy", "limit": round(10.10 * 1.03, 2)}   # 매도호가 위 3% → 매도호가에 즉시 체결
    b.book = None
    b.buy_now("ABCD", 3, 10.0)
    assert seen["limit"] == round(10.0 * 1.03, 2)


def test_discover_buy_now_setting_buys_one_once(tmp_path, monkeypatch):
    from autostock import discover as dc
    folder = tmp_path / "discover"; folder.mkdir()
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET)
    P = lambda s_, c, last: {"symbol": s_, "name": s_, "theme": "t", "thesis": "t", "confidence": c, "last": last, "buy_below": last,
                             "stop": last * .9, "target": last * 1.2, "horizon_days": 10, "ok": True, "why": ""}
    (folder / "picks.jsonl").write_text(json.dumps({"ts": (now - timedelta(hours=2)).isoformat(), "picks": [P("AAA", .8, 5), P("BBB", .7, 6)]}) + "\n")
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(int(now.timestamp()) - 60, 5, 5.01, 4.99, {"AAA": 5.0, "BBB": 6.0}.get(sym, 5), 1)]}
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5)
    live.s["positions"]["OLD"] = {"qty": 1, "entry": 1, "stop": .5, "target": 2, "ts": now.isoformat(), "until": now.isoformat(), "thesis": "", "theme": ""}
    assert dc.seed_from_recent(str(folder), live, now, q) == []                        # 보유가 있으면 자동 채우기는 안 함
    assert dc.seed_from_recent(str(folder), live, now, q, n=1, require_empty=False) == ["AAA"]   # 요청한 1개는 삼


def test_every_page_address_opens_new_screen_with_two_tabs(tmp_path, monkeypatch):
    from autostock import web
    cfg = dataclasses.replace(Settings(), data_dir=str(tmp_path))
    from autostock import discover, core
    monkeypatch.setattr(discover, "chart", lambda *a, **k: None)
    core._PREVIEW.clear(); core._SERIES.clear()
    home = web.render_ai(cfg, "t")                                             # 12/12: 첫 화면 = 새 홈
    assert "지금 전략" in home and "돈 배분" in home and "총자산" in home and "봇 상태" in home and "view=me" in home
    me = web.render_ai(cfg, "t", view="me")
    assert ">보유<" in me and ">AI<" in me and "view=picks" in me and "<h2>미국 주식 0" in me and "최근 추천" not in me
    pk = web.render_ai(cfg, "t", view="picks")
    assert "장전 판단" in pk and "<h2>보유" not in pk
    src = open(web.__file__, encoding="utf-8").read()
    assert 'if u.path == "/":' in src and "render_ai(config.load(\"paper\"), token, view=" in src


def test_force_one_buys_anything_recent_with_price(tmp_path):
    from autostock import discover as dc
    folder = tmp_path / "discover"; folder.mkdir()
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET)
    P = lambda s_, c, last, stop, tgt: {"symbol": s_, "name": s_, "theme": "t", "thesis": "t", "confidence": c, "last": last,
                                        "buy_below": last, "stop": stop, "target": tgt, "horizon_days": 10, "ok": False, "why": "x"}
    (folder / "picks.jsonl").write_text(json.dumps({"ts": (now - timedelta(days=5)).isoformat(),
                                                    "picks": [P("OK2", .3, 8, 7, 9), P("NEW", .2, 10, 11, 12), P("PENNY", .9, 1, .8, 1.5)]}) + "\n")
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(1, 1, 1, 1, {"NEW": 10.0, "OK2": 8.0, "PENNY": 1.2}.get(sym, 5), 1)]}
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5)
    assert dc.seed_from_recent(str(folder), live, now, q, n=1, require_empty=False) == []   # 오래되고 확신 낮아 엄격한 기준엔 없음
    assert dc.force_one(str(folder), live, now, q) == ["NEW"]                 # 최근 것부터, $2 미만(PENNY) 건너뜀
    o = live.s["orders"][0]
    assert (o["stop"], o["target"]) == (9.0, 11.5)                            # 손절이 지금가 위라 -10% / +15% 로 다시 잡음
    assert dc.force_one(str(folder), live, now, q) == ["OK2"]                 # 이미 건 종목은 빼고 다음 것


def test_rule_plan_trailing_stop_and_risk_sizing(tmp_path):
    from autostock import discover as dc
    p = dc.rule_plan(10.0, 0.06)                                  # ATR 6% → 첫 손절 18% · 금액 1배
    assert p["stop"] == 8.2 and abs(p["size_mult"] - 1.0) < 1e-9 and p["atr"] == 0.6
    assert dc.rule_plan(10.0, 0.02)["stop_pct"] == dc.STOP_MIN and dc.rule_plan(10.0, 0.02)["size_mult"] == 1.5   # 조용한 종목: 손절 8%, 금액 1.5배
    assert dc.rule_plan(10.0, 0.15)["stop_pct"] == dc.STOP_MAX and dc.rule_plan(10.0, 0.15)["size_mult"] == 0.72  # 거친 종목: 손절 25%, 금액 0.72배
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, qty, ref)); return (qty, ref)
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, trader, rules=True, atr_fn=lambda s_: 0.05)
    live.s["orders"].append({"symbol": "AAA", "buy_below": 10.3, "stop": 9.9, "target": 10.8, "horizon_days": 5, "ts": "x",
                             "expires": "2099-01-01T00:00:00+00:00", "thesis": "t", "theme": "t", "confidence": .8})
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET); t0 = int(now.timestamp())
    seq = [(t0, 10.0, 10.05, 9.95, 10.0)]
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, o, h, l, c, 1) for t, o, h, l, c in seq]}
    live.step(now, q)
    pos = live.s["positions"]["AAA"]
    budget = 1_000_000 / 1400 * 0.2 * (0.18 / 0.15) * dc.conf_mult(.8)   # ATR 5% → 손절 15% → 금액 1.2배, 확신 0.8 → 1.1배
    assert calls[0][1] == int(budget / 10.0) and pos["plan"] == "trail" and pos["stop"] == 8.5 and pos["target"] == 10.8
    seq[:] = [(t0 + 600, 12, 13.0, 11.9, 12.8)]                     # Claude 목표(10.8)를 넘어도 팔지 않고, 손절선만 올라감
    live.step(now + timedelta(minutes=10), q)
    pos = live.s["positions"]["AAA"]
    assert pos["high"] == 12.8 and pos["stop"] == round(12.8 - 4 * 0.5, 4)
    seq[:] = [(t0 + 1200, 11.0, 11.0, 10.6, 10.7)]                  # 손절선(10.8) 아래 → 추적 매도, 이익
    live.step(now + timedelta(minutes=20), q)
    assert not live.s["positions"] and calls[-1][0] == "sell"
    tr = [json.loads(x) for x in open(live.p("trades.jsonl"))]
    assert tr[-1]["why"] == "추적 매도" and tr[-1]["pnl_pct"] > 0


def test_liquidate_sells_listed_holdings_once_in_regular_session(tmp_path):
    from autostock import discover as dc
    from autostock.models import Fill
    lc = dataclasses.replace(Settings(), data_dir=str(tmp_path), liquidate="SOXS,SOXL", liquidate_id="20261204")
    class B:
        def __init__(self):
            self.hold = [{"symbol": "SOXS", "qty": 117, "avg": 38.6, "last": 34.9}, {"symbol": "EROC", "qty": 100, "avg": 7.0, "last": 7.3}]
            self.open, self.sells = [], []
        def holdings(self): return [dict(h) for h in self.hold]
        def open_orders(self): return list(self.open)
        def sell(self, sym, qty, ref):
            self.sells.append((sym, qty, ref)); return self.fill
    b = B(); b.fill = None
    early = datetime(2026, 12, 4, 9, 31, tzinfo=ET)
    assert dc.liquidate_step(lc, early, b) is None and not b.sells                   # 개장 직후(호가 넓음)는 기다림
    assert dc.liquidate_step(lc, datetime(2026, 12, 4, 8, 0, tzinfo=ET), b) is None   # 시간외는 안 팖
    now = datetime(2026, 12, 4, 9, 40, tzinfo=ET)
    r = dc.liquidate_step(lc, now, b)
    assert b.sells == [("SOXS", 117, 34.9)] and r["left"] == ["SOXS"] and not r["sold"]   # EROC 는 목록에 없어 안 건드림
    assert dc.liquidate_step(lc, now, b) is None                                     # 90초 간격
    st = json.load(open(tmp_path / "liquidate.json")); st["last"] = 0; json.dump(st, open(tmp_path / "liquidate.json", "w"))
    b.open = [{"symbol": "SOXS", "side": "sell", "qty": 117, "price": 34.8}]        # 앞 주문이 증권사에 남아 있음 → 겹쳐 안 냄
    dc.liquidate_step(lc, now, b)
    assert len(b.sells) == 1
    st = json.load(open(tmp_path / "liquidate.json")); st["last"] = 0; json.dump(st, open(tmp_path / "liquidate.json", "w"))
    b.open, b.fill = [], Fill("SOXS", "sell", 117, 34.85)
    r = dc.liquidate_step(lc, now, b)
    assert r["sold"][0]["qty"] == 117 and r["sold"][0]["pnl_pct"] < 0
    b.hold = [h for h in b.hold if h["symbol"] != "SOXS"]
    st = json.load(open(tmp_path / "liquidate.json")); st["last"] = 0; json.dump(st, open(tmp_path / "liquidate.json", "w"))
    r = dc.liquidate_step(lc, now, b)
    assert r["left"] == [] and dc.liquidate_state(lc)["done"] == "20261204"
    b.hold.append({"symbol": "SOXL", "qty": 5, "avg": 30, "last": 31})              # 나중에 직접 산 SOXL 은 같은 ID 로는 안 팖
    assert dc.liquidate_step(lc, now + timedelta(days=3), b) is None and len(b.sells) == 2



def test_status_tab_fetches_balance_fresh(monkeypatch):
    import time
    from autostock import webdata
    calls = []
    res = {"holdings": [{"symbol": "AAA", "qty": 1}], "at": 0}
    def fetch(cfg, mode):
        calls.append(mode); return dict(res, at=time.time())
    monkeypatch.setattr(webdata, "_fetch_account", fetch)
    monkeypatch.setattr(webdata.config, "load", lambda m=None: None)
    monkeypatch.setattr(webdata, "_acct_cache", {"live": {"holdings": [], "at": time.time() - 30}})
    assert webdata.fresh_account("live")["holdings"][0]["symbol"] == "AAA" and calls == ["live"]   # 30초 지난 잔고 → 바로 다시 받음
    webdata.fresh_account("live")
    assert calls == ["live"]                                                                       # 방금 받은 건 그대로
    res = {"holdings": [], "error": "timeout", "at": 0}
    webdata._acct_cache["live"]["at"] = time.time() - 30
    assert webdata.fresh_account("live")["holdings"][0]["symbol"] == "AAA"                         # 순간 오류면 직전 값 유지


def test_target_review_hold_half_all(tmp_path):
    from datetime import datetime
    from autostock import discover, market_hours
    from autostock.discover import Book, TargetCall
    now = datetime(2026, 12, 7, 10, 30, tzinfo=market_hours.ET)
    sold = []

    def trader(side, sym, qty, ref):
        sold.append((side, sym, qty))
        return qty, ref

    def quote(sym, rng="5d", interval="5m", prepost=False):
        return {"meta": {}, "bars": [(now.timestamp(), 11.5, 12.2, 11.4, 12.0, 1000)]}

    for action, left, n_sold in (("hold", 10, 0), ("sell_half", 5, 1), ("sell_all", None, 1)):
        sold.clear()
        d = tmp_path / action
        b = Book(str(d), 1400, 1_000_000, trader=trader, rules=True, account_fn=lambda: {"holdings": [{"symbol": "ABC", "qty": 10, "avg": 10, "last": 12}], "open": []},
                 reviewer=lambda sym, pos, last, a=action: TargetCall(action=a, reason="테스트", next_target_pct=20))
        b.s["positions"]["ABC"] = {"qty": 10, "entry": 10.0, "stop": 9.0, "stop0": 9.0, "atr": 0.3, "high": 10.0, "plan": "trail",
                                   "target": 11.0, "ts": now.isoformat(), "until": "2027-03-01T00:00:00-05:00", "thesis": "", "theme": ""}
        b.step(now, quote)
        pos = b.s["positions"].get("ABC")
        assert (pos["qty"] if pos else None) == left, action
        assert len(sold) == n_sold
        if pos:
            assert pos["target"] == round(12.0 * 1.2, 4) and pos["stop"] >= 10.0 and pos["reviews"][-1]["action"] == action
    # 판단 실패 → 팔지 않고 10분 뒤 다시
    b = Book(str(tmp_path / "fail"), 1400, 1_000_000, rules=True, reviewer=lambda *a: 1 / 0)
    b.s["positions"]["ABC"] = {"qty": 10, "entry": 10.0, "stop": 9.0, "atr": 0.3, "high": 10.0, "plan": "trail",
                               "target": 11.0, "ts": now.isoformat(), "until": "2027-03-01T00:00:00-05:00"}
    b.step(now, quote)
    assert b.s["positions"]["ABC"]["qty"] == 10 and b.s["positions"]["ABC"]["review_after"]


def test_conf_mult_and_one_stock_cap():
    from autostock import discover as dc
    assert dc.conf_mult(0.6) == 0.7 and dc.conf_mult(0.75) == 1.0 and dc.conf_mult(0.95) == 1.4 and dc.conf_mult(None) == 1.0
    # 12/17 사용자: 종목별 상한 없음 → 예산 전부까지
    assert dc.MAX_ONE_FRAC == 1.0 and dc.DOWN_MULT == 1.0 and dc.ALL_CASH_FRAC == 0.5


def test_all_cash_mode_sizes_from_buying_power(tmp_path):
    from datetime import datetime
    from autostock import discover as dc, market_hours
    now = datetime(2026, 12, 7, 10, 30, tzinfo=market_hours.ET)
    calls = []

    def trader(side, sym, qty, ref):
        calls.append((side, sym, qty)); return qty, ref

    def quote(sym, rng="5d", interval="5m", prepost=False):
        return {"meta": {}, "bars": [(now.timestamp(), 10, 10, 10, 10, 1)]}

    def mk(name, power):
        b = dc.Book(str(tmp_path / name), 1400, 1_000_000, dc.ALL_CASH_FRAC, 5, trader, rules=True, atr_fn=lambda s_: 0.06,
                    account_fn=lambda: {"holdings": [], "open": []}, cash_fn=lambda sym, px: power)
        b.s["orders"].append({"symbol": "AAA", "buy_below": 10.0, "stop": 9, "target": 12, "horizon_days": 5, "ts": "x",
                              "expires": "2099-01-01T00:00:00+00:00", "thesis": "t", "theme": "t", "confidence": .75})
        b.step(now, quote)
        return b
    calls.clear(); mk("big", 20_000)                 # 장부 예산(약 $714)보다 훨씬 큰 주문 가능 금액 → 그 50% = $10000 → 1000주
    assert calls == [("buy", "AAA", 1000)]
    calls.clear(); b = mk("none", 0)                 # 주문 가능 금액 없음 → 안 삼
    assert calls == [] and b.s["orders"][0]["err"]


def test_kr_session_due_and_code():
    from datetime import datetime
    from autostock import discover_kr as kr
    K = kr.KST
    assert kr.code("5930") == "005930" and kr.code("005930.KS") == "005930"
    assert kr.session(datetime(2026, 12, 7, 9, 5, tzinfo=K)) == "regular"
    assert kr.session(datetime(2026, 12, 7, 15, 25, tzinfo=K)) == ""          # 동시호가는 안 함
    assert kr.session(datetime(2026, 12, 5, 10, 0, tzinfo=K)) == ""           # 토요일
    assert kr.session(datetime(2026, 12, 25, 10, 0, tzinfo=K)) == ""          # 휴장
    assert kr.due(datetime(2026, 12, 7, 8, 25, tzinfo=K), "") == "2026-12-07 08:00"
    assert kr.due(datetime(2026, 12, 7, 8, 25, tzinfo=K), "2026-12-07 08:00") == ""
    assert kr.next_run(datetime(2026, 12, 5, 18, 0, tzinfo=K)) == datetime(2026, 12, 7, 8, 0, tzinfo=K)


def test_kr_check_thresholds():
    from autostock import discover as dc
    from autostock.discover_kr import KRPick
    p = KRPick(symbol="123456", name="x", theme="t", thesis="t", buy_below=9900, stop=9000, target=12000, confidence=.7, horizon_days=10)
    q = lambda vol: (lambda *a, **k: {"meta": {}, "bars": [(i, 10000, 10000, 10000, 10000, vol) for i in range(10)]})   # noqa: E731
    assert dc.check(p, q(1_000_000), "kr")[0] is True                         # 거래대금 100억
    assert dc.check(p, q(10_000), "kr")[3] == "liquidity"                     # 1억
    p2 = p.model_copy(update={"buy_below": 900, "stop": 800, "target": 1200})
    assert dc.check(p2, lambda *a, **k: {"meta": {}, "bars": [(0, 950, 950, 950, 950, 10_000_000)]}, "kr")[3] == "price"


def test_kr_live_book_buys_with_won_cash_and_sells(tmp_path):
    from datetime import datetime
    from autostock import discover as dc
    from autostock.discover_kr import KST
    now = datetime(2026, 12, 7, 10, 0, tzinfo=KST)
    calls = []
    hold = []

    def trader(side, sym, qty, ref):
        calls.append((side, sym, qty))
        return qty, ref
    px = {"v": 50_000}

    def quote(sym, rng="5d", interval="5m", prepost=False):
        if not sym[:1].isdigit():
            return None
        v = px["v"]
        return {"meta": {}, "bars": [(now.timestamp(), v, v, v, v, 1000)]}
    b = dc.Book(str(tmp_path / "kr"), 1.0, 1e12, dc.ALL_CASH_FRAC, 5, trader, rules=True, atr_fn=lambda s_: 0.05, market="kr",
                account_fn=lambda: {"holdings": hold, "open": []}, cash_fn=lambda sym, p: 10_000_000)
    b.s["orders"].append({"symbol": "123456", "buy_below": 51_000, "stop": 45_000, "target": 60_000, "horizon_days": 10, "ts": "x",
                          "expires": "2099-01-01T00:00:00+00:00", "thesis": "t", "theme": "t", "confidence": .75})
    b.step(now, quote)
    # 주문 가능 1,000만원 → 25% × 위험 배수(18%/15%=1.2) = 300만원 → 60주
    assert calls[0][:2] == ("buy", "123456") and calls[0][2] in (119, 120) and b.s["positions"]["123456"]["entry"] == 50_000
    assert b.s["sent"][0]["ts"].startswith("2026-12-07")                       # 한국 날짜로 기록
    hold.append({"symbol": "123456", "qty": calls[0][2], "avg": 50_000, "last": 40_000})
    calls.clear(); px["v"] = 40_000
    b.step(now, quote)                                                        # 손절선(15% 아래 = 42,500원) 아래 → 매도
    assert calls[0][:2] == ("sell", "123456") and "123456" not in b.s["positions"]


def test_expired_order_not_bought(tmp_path):
    from datetime import datetime
    from autostock import discover as dc, market_hours
    now = datetime(2026, 12, 7, 9, 35, tzinfo=market_hours.ET)
    calls = []
    b = dc.Book(str(tmp_path / "x"), 1400, 1_000_000, 0.2, 5, lambda *a: calls.append(a) or (a[2], a[3]), rules=True,
                atr_fn=lambda s_: 0.05, account_fn=lambda: {"holdings": [], "open": []})
    b.s["orders"].append({"symbol": "ROIV", "buy_below": 48.44, "stop": 40, "target": 60, "horizon_days": 10, "ts": "x",
                          "expires": "2026-12-05T14:05:00-05:00", "thesis": "t", "theme": "속보", "confidence": .8})
    b.step(now, lambda *a, **k: {"meta": {}, "bars": [(now.timestamp(), 47, 47, 47, 47, 1)]})
    assert calls == [] and b.s["orders"] == []


def test_activity_log_tab(tmp_path):
    import json as _j
    from types import SimpleNamespace as N
    from autostock import web, discover as dc
    d = tmp_path
    for sub in ("discover", "discover_kr", "discover_live", "discover_kr_live"):
        (d / sub).mkdir()
    (d / "discover" / "picks.jsonl").write_text(_j.dumps({"ts": "2026-12-07T09:45:00-05:00", "note": "AI 전력", "usage": {"usd": 0.08},
        "picks": [{"symbol": "AAA", "ok": True, "confidence": .7}, {"symbol": "BBB", "ok": False}]}) + "\n"
        + _j.dumps({"ts": "2026-12-07T10:45:00-05:00", "error": "APIError: 529"}) + "\n")
    (d / "discover" / "news.jsonl").write_text(_j.dumps({"ts": "2026-12-07T09:50:00-05:00", "kind": "alert", "n_heads": 4, "is_event": True, "confidence": .7, "headline": "h", "sec": 3}) + "\n")
    (d / "discover_live" / "trades.jsonl").write_text(
        _j.dumps({"ts": "2026-12-07T09:46:00-05:00", "kind": "queue", "symbol": "AAA", "confidence": .7, "why": "x"}) + "\n"
        + _j.dumps({"ts": "2026-12-07T09:47:00-05:00", "kind": "block", "symbol": "AAA", "why": "주문 가능한 돈 없음"}) + "\n")
    (d / "discover_kr_live" / "trades.jsonl").write_text(_j.dumps({"ts": "2026-12-07T10:00:00+09:00", "kind": "buy", "symbol": "123456", "qty": 3, "price": 50000}) + "\n")
    dc.beat(str(d), "us", "정규장 · 1분마다")
    rows = web.activity_log(str(d))
    kinds = [r["kind"] for r in rows]
    assert kinds[:5] == ["추천 실패", "속보 판단", "못 삼", "매수 대기", "AI 추천"] and "매수" in kinds
    page = web.render_log(N(data_dir=str(d)), "t")
    assert "동작 중" in page and "주문 가능한 돈 없음" in page and "APIError" in page and "123456" in page


def test_kr_verify_names_and_news_step(tmp_path):
    from datetime import datetime
    from types import SimpleNamespace as N
    from autostock import discover as dc, discover_kr as kr
    rows = kr.verify_names([{"symbol": "111111", "name": "가나전자"}, {"symbol": "222222", "name": "다라중공업"},
                            {"symbol": "333333", "name": "마바"}],
                           lambda c: {"111111": "가나전자", "222222": "엉뚱바이오"}.get(c, ""))
    assert [r.get("hard", "") for r in rows] == ["", "name", "name"]
    now = datetime(2026, 12, 7, 10, 0, tzinfo=kr.KST)
    assert kr.news_watch_on(datetime(2026, 12, 7, 7, 40, tzinfo=kr.KST)) and kr.news_watch_on(datetime(2026, 12, 7, 15, 30, tzinfo=kr.KST)) and not kr.news_watch_on(datetime(2026, 12, 7, 20, 0, tzinfo=kr.KST))
    calls = []
    live = dc.Book(str(tmp_path / "live"), 1.0, 1e12, dc.ALL_CASH_FRAC, 8, lambda s_, y, q, r: calls.append((s_, y, q)) or (q, r),
                   rules=True, atr_fn=lambda s_: 0.05, market="kr", account_fn=lambda: {"holdings": [], "open": []},
                   cash_fn=lambda s_, p: 5_000_000)
    heads = [{"ts": now.timestamp(), "publisher": "DART 공시", "title": "[코스닥]가나전자 - 주요사항보고서(자기주식취득결정)", "tickers": []}]
    alert = kr.KRAlert(is_event=True, headline=heads[0]["title"], why="시가총액 10% 규모 자사주 취득", confidence=.8,
                       picks=[kr.KRFastPick(symbol="111111", name="가나전자", reason="대규모 자사주 매입", confidence=.8),
                              kr.KRFastPick(symbol="222222", name="다라중공업", reason="x", confidence=.9)])
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {"chartPreviousClose": 10000}, "bars": [(now.timestamp(), 10500, 10500, 10500, 10500, 1)]}
    r = kr.news_step(N(model="m"), str(tmp_path / "kr"), lambda: live, now, fetch=lambda: heads, screen=lambda h: (alert, {}),
                     quote_fn=q, atr_fn=lambda s_: 0.05, name_fn=lambda c: {"111111": "가나전자", "222222": "엉뚱바이오"}.get(c, ""))
    assert r["bought"] == ["111111"] and calls and calls[0][:2] == ("buy", "111111")   # 이름 안 맞는 222222 는 안 삼
    assert kr.news_step(N(model="m"), str(tmp_path / "kr"), lambda: live, now, fetch=lambda: heads, screen=None) is None   # 같은 제목 다시 안 봄
    assert dc._ts("2026.12.07 09:00") == datetime(2026, 12, 7, 9, 0, tzinfo=kr.KST).timestamp()


def test_preopen_plan_and_news_sell(tmp_path):
    from autostock import discover as dc
    now = datetime(2026, 12, 7, 8, 30, tzinfo=ET)
    sold = []
    tr = lambda side, sym, q, px: (sold.append((side, sym, q)) or (q, px))
    b = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, tr, rules=True)
    for s_ in ("AAA", "BBB", "CCC"):
        b.s["positions"][s_] = {"qty": 10, "entry": 10.0, "stop": 8.0, "target": 20.0, "high": 10.0, "ts": (now - timedelta(days=2)).isoformat(), "until": "2027-03-01T00:00:00-05:00"}
    TC = dc.TargetCall
    calls = {"AAA": TC(action="hold", reason="유지", next_target_pct=10),
             "BBB": TC(action="sell_half", reason="재료 소진", next_target_pct=10), "CCC": "Err: x"}
    dc.apply_preopen(b, calls, now)
    assert b.s["positions"]["BBB"]["plan_today"]["action"] == "sell_half"
    assert dc.mark_news_sells(b, ["AAA", "ZZZ"], "소송", now) == ["AAA"]
    assert dc.mark_news_sells(b, ["AAA"], "소송", now) == []              # 같은 날 두 번 표시 안 함
    q = lambda sym, rng="5d", interval="5m", **k: {"meta": {}, "bars": [(1, 10, 10, 10, 10, 1)]}
    b.step(datetime(2026, 12, 7, 10, 0, tzinfo=ET), q)
    assert "AAA" not in b.s["positions"] and b.s["positions"]["BBB"]["qty"] == 5 and b.s["positions"]["CCC"]["qty"] == 10
    b.step(datetime(2026, 12, 7, 10, 5, tzinfo=ET), q)
    assert b.s["positions"]["BBB"]["qty"] == 5                               # 절반 매도는 하루 한 번만
    kinds = [json.loads(l)["kind"] for l in open(tmp_path / "l" / "trades.jsonl")]
    assert "pre_review" in kinds and "news_sell" in kinds and "review_fail" in kinds


def test_pick_detail_numbers():
    from autostock import web
    h = web.pick_detail({"confidence": .6, "last": 10, "target": 12, "stop": 9,
                         "scores": {"catalyst": 8, "fresh": 6, "evidence": 7, "risk": 4}}, str, .5)
    assert "확신 60%" in h and "이상 ✓" in h and "재료 8" in h and "+20.0%" in h and "−10.0%" in h and "1:2.0" in h and "기대값 +8.0%" in h
    assert "미달 ✗" in web.pick_detail({"confidence": .4, "last": 10, "target": 12, "stop": 9}, str, .5)


def test_paper_dup_still_buys_live_and_skip_reason(tmp_path):
    from autostock import discover as dc, web
    now = datetime(2026, 12, 7, 10, 0, tzinfo=ET)
    paper = dc.Book(str(tmp_path / "p"), 1400, 1_000_000, 0.2, 5)
    paper.s["positions"]["LLY"] = {"qty": 1, "entry": 900, "stop": 800, "target": 1000, "high": 900, "ts": now.isoformat(), "until": "2027-01-01T00:00:00-05:00"}
    q = lambda sym, rng="5d", interval="5m", **k: {"meta": {}, "bars": [(i, 950, 950, 950, 950, 1e6) for i in range(10)]}
    P = lambda s_, c: dc.Pick(symbol=s_, name=s_, theme="t", thesis="t", buy_below=940, stop=880, target=1100, confidence=c, horizon_days=10)
    rows = paper.add_picks(dc.Picks(market_note="", picks=[P("LLY", .7)]), {}, now, q)
    assert rows[0]["last"] == 950 and not rows[0]["ok"]
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5)
    assert dc.buy_now(rows, live, now) == ["LLY"]                     # 가상 기록에 있어도 실계좌엔 없으면 삼
    assert web.live_skip(rows[0], .5) == "" and "기준 50%" in web.live_skip({**rows[0], "confidence": .4}, .5)


def test_skip_reasons():
    from autostock import discover as dc
    live = dc.Book(str(__import__("tempfile").mkdtemp()), 1400, 1_000_000, 0.2, 5)
    live.s["positions"]["HELD"] = {"qty": 1}
    rows = [{"symbol": s_, "confidence": c, "last": 10, "hard": ""} for s_, c in (("A", .7), ("HELD", .9), ("LOW", .5), ("UP", .8))]
    g = [r if r["symbol"] != "UP" else {**r, "hard": "chased", "why": "전일보다 이미 20% 올라 안 삼"} for r in rows]
    sk = dc.skip_reasons(rows, g, live, ["A"], .6)
    assert "A" not in sk and sk["HELD"] == "AI가 이미 사 둔 종목" and "기준 60%" in sk["LOW"] and "20%" in sk["UP"]


def test_inverse_hold_days_and_prompt():
    from autostock import discover as dc, discover_kr as kr
    assert dc.hold_days("SQQQ") == dc.INV_DAYS and dc.hold_days("114800") == dc.INV_DAYS and dc.hold_days("ABC") == dc.RULE_DAYS
    assert "SOXS" in dc.SYSTEM and "{INV}" not in kr.SYSTEM and "114800" in kr.SYSTEM            # 인버스는 장전 판단에서만
    assert "SQQQ" not in dc.ALERT_SYSTEM and "114800" not in kr.ALERT_SYSTEM and "{INV}" not in kr.ALERT_SYSTEM
    assert dc.WIRE_WORDS.search("Company announces public offering") and kr.KR_WORDS.search("유상증자 결정")
    a = dc.Alert(is_event=True, headline="h", why="w", confidence=.8,
                 picks=[dc.FastPick(symbol="SQQQ", name="x", reason="r", confidence=.7)])
    q = lambda sym, rng="5d", interval="5m", **k: {"meta": {}, "bars": [(1, 10, 10, 10, 10, 1)]}
    assert dc.event_picks(a, q, lambda s_: .05).picks == []                  # 12/12: 속보로 인버스 안 삼


def test_mover_heads():
    from autostock import discover as dc
    st = {}
    mv = lambda: [{"symbol": "AAA", "pct": 30.0, "price": 5, "name": ""}, {"symbol": "BBB", "pct": -8.0, "price": 9, "name": ""}]
    nf = lambda q: [{"ts": 1, "publisher": "p", "title": f"{q[0]} news", "tickers": []}]
    h = dc.mover_heads(st, "2026-12-08", mv, nf)
    assert [x["title"] for x in h] == ["[AAA 오늘 +30%] AAA news", "[BBB 오늘 -8%] BBB news"] and h[0]["tickers"] == ["AAA"]
    assert dc.mover_heads(st, "2026-12-08", mv, nf) == []                 # 같은 날 같은 종목은 한 번만
    assert st["sources"]["Yahoo 급등락주"]["n"] == 2


def test_kr_movers_and_label():
    from autostock import discover as dc, discover_kr as kr
    class B:
        def movers(self, kind):
            return {"up": [{"symbol": "123456", "name": "가나다", "pct": 18.2, "price": 5000},
                           {"symbol": "222222", "name": "싼주", "pct": 20.0, "price": 500}],
                    "down": [{"symbol": "333333", "name": "하락", "pct": -7.0, "price": 9000}],
                    "volume": [{"symbol": "444444", "name": "보합", "pct": 1.0, "price": 9000}]}[kind]
    m = kr.kr_movers(B())
    assert sorted(x["symbol"] for x in m) == ["123456", "333333"]
    st = {}
    h = dc.mover_heads(st, "d", lambda: m, lambda q: [{"ts": 1, "publisher": "p", "title": "기사", "tickers": [q[0]]}], src="증권사 급등락주")
    assert h[0]["title"] == "[가나다 123456 오늘 +18%] 기사" and "증권사 급등락주" in st["sources"]


def test_decision_section_only_real_holdings(tmp_path):
    from autostock import web
    from autostock.market_hours import ET as ET_
    now = datetime(2026, 12, 9, 9, 0, tzinfo=ET_)
    fd, ld = tmp_path / "d", tmp_path / "l"
    fd.mkdir(); ld.mkdir()
    pos = lambda: {"qty": 1, "entry": 10, "stop": 9, "target": 12}
    (ld / "state.json").write_text(json.dumps({"positions": {"AAA": pos(), "GONE": pos()}, "orders": [],
                                               "acct_snap": {"holdings": [{"symbol": "AAA", "qty": 1}]}}))
    ts = (now - timedelta(hours=1)).isoformat()
    (ld / "trades.jsonl").write_text("\n".join(json.dumps(x) for x in (
        {"ts": ts, "kind": "pre_review", "symbol": "GONE", "action": "hold", "reason": "x"},
        {"ts": ts, "kind": "sell", "symbol": "RKLB", "why": "계좌에 없음"})) + "\n")
    h = web.decision_section("미국", str(fd), str(ld), True, lambda v: f"${v}", None, now, ET_, .5)
    assert "AAA" in h and "오늘 따로 판단 없음" in h and "GONE" not in h and "RKLB" not in h      # 판 종목은 안 보임


def test_market_brief_gives_fresh_heads_and_movers(tmp_path):
    """12/9: 웹 검색이 옛날 기사만 줘서 후보 0개 → 속보 감시가 모은 최근 제목·급등락주를 장전 추천에 같이 넘김."""
    from autostock import discover
    from autostock.market_hours import ET as ET_
    now = datetime(2026, 12, 9, 8, 30, tzinfo=ET_)
    t = now.timestamp()
    (tmp_path / "news_state.json").write_text(json.dumps({
        "recent": [{"ts": t - 3 * 86400, "p": "old", "t": "OLD NEWS"}, {"ts": t - 3600, "p": "Reuters", "t": "ACME wins contract"}],
        "movers": [{"symbol": "ACME", "pct": 12.3, "price": 5, "name": "Acme"}]}), encoding="utf-8")
    s = discover.market_brief(str(tmp_path), now, ET_)
    assert "ACME wins contract" in s and "OLD NEWS" not in s and "Acme(ACME) +12.3%" in s and "December 2026" in s
    (tmp_path / "news_state.json").write_text(json.dumps({"recent": [{"ts": __import__("time").time() - 600, "p": "Reuters", "t": "ACME wins contract"}]}), encoding="utf-8")
    b = discover.Book(str(tmp_path))
    assert "ACME wins contract" in b.context()
    assert "December 2026" in discover.market_brief(str(tmp_path / "none"), now, ET_)     # 소식이 없어도 날짜 안내는 함


def test_decision_section_bought_after_run_and_review_fail(tmp_path):
    from autostock import web
    from autostock.market_hours import ET as ET_
    now = datetime(2026, 12, 9, 6, 0, tzinfo=ET_)
    fd, ld = tmp_path / "d", tmp_path / "l"
    fd.mkdir(); ld.mkdir()
    run = (now - timedelta(hours=20)).isoformat()
    (fd / "picks.jsonl").write_text(json.dumps({"ts": run, "note": "x", "picks": []}) + "\n")
    pos = lambda ts: {"qty": 1, "entry": 10, "stop": 9, "target": 12, "ts": ts}
    (ld / "state.json").write_text(json.dumps({"positions": {"NEW": pos((now - timedelta(hours=10)).isoformat()),
                                                             "BAD": pos((now - timedelta(days=3)).isoformat())}, "orders": []}))
    (ld / "trades.jsonl").write_text(json.dumps({"ts": run, "kind": "review_fail", "symbol": "BAD", "err": "장전 점검 Timeout"}) + "\n")
    nxt = datetime(2026, 12, 9, 22, 30)
    h = web.decision_section("미국", str(fd), str(ld), True, lambda v: f"${v}", nxt, now, ET_, .5)
    assert "장전 판단 뒤에 삼 · 다음 점검 12/09 22:30" in h and "장전 점검 실패" in h and "Timeout" in h
    assert "<div class=v>0</div></div></section>" in h            # 점검 실패는 '팔기로 함' 에 안 셈


def test_extended_hours_buys_now_but_no_stop(tmp_path):
    """12/9 사용자: 프리·애프터 뭐든 바로 사 → 시간외에도 사기·속보 매도는 바로, 손절은 정규장 가격으로만."""
    from autostock import discover as dc
    acct = {"holdings": [{"symbol": "OLD", "qty": 10, "avg": 10, "last": 8}], "open": []}
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, sym, qty, ref)); trader.sent = True
        if side == "buy":
            acct["holdings"].append({"symbol": sym, "qty": qty, "avg": ref, "last": ref})
        return qty, ref
    trader.account = lambda: acct
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, trader, rules=True, atr_fn=lambda s_: 0.05)
    now = datetime(2026, 12, 9, 7, 0, tzinfo=ET)                    # 프리장
    assert dc.tradable(now) == "pre"
    live.s["positions"]["OLD"] = {"qty": 10, "entry": 10, "stop": 9, "target": 14, "plan": "trail", "atr": 0.5, "high": 10,
                                  "ts": (now - timedelta(days=2)).isoformat(), "until": (now + timedelta(days=30)).isoformat()}
    live.s["orders"].append(_live_order("EROC", 7.0, now))
    t = int(now.timestamp())
    seen = []
    def q(sym, rng="5d", interval="5m", prepost=False):
        seen.append(prepost)
        px = 8.0 if sym == "OLD" else 7.0                            # OLD 는 시간외에 손절선(9) 아래
        return {"meta": {}, "bars": [(t, px, px, px, px, 1)]}
    dc.live_step(live, now, q)
    assert [c[:2] for c in calls] == [("buy", "EROC")] and "EROC" in live.s["positions"] and "OLD" in live.s["positions"]
    assert seen and all(seen)                                        # 시간외 시세로 판단
    # 12/12: 프리장에 속보 악재로 '전부 매도' 표시 → 시간외엔 안 팔고 정규장에서 팖
    dc.mark_news_sells(live, ["OLD"], "악재", now)
    live.s["checked"] = 0
    dc.live_step(live, now + timedelta(minutes=1), q)
    assert "OLD" in live.s["positions"] and not any(c[:2] == ("sell", "OLD") for c in calls)
    # 장 쉬는 시간(밤 9시 이후)엔 아무것도 안 함
    n = len(calls)
    dc.live_step(live, datetime(2026, 12, 9, 21, 0, tzinfo=ET), q)
    assert len(calls) == n


def test_kr_nextrade_after_hours(tmp_path):
    """12/9 사용자: 국장도 시간외 바로 → 넥스트레이드 08:00~08:50 · 15:30~20:00 에 NXT 지정가로 사고팖 (손절은 정규장만)."""
    from types import SimpleNamespace as N
    from autostock import discover as dc, discover_kr as kr
    from autostock.brokers import kis
    K = kr.KST
    assert [kr.session(datetime(2026, 12, 9, h, m, tzinfo=K)) for h, m in ((7, 59), (8, 0), (8, 50), (9, 0), (15, 25), (15, 30), (19, 59), (20, 0))] \
        == ["", "pre", "", "regular", "", "post", "post", ""]
    assert kr.session(datetime(2026, 12, 12, 16, 0, tzinfo=K)) == ""                       # 토요일
    assert kis.kr_ext_now(datetime(2026, 12, 9, 16, 0, tzinfo=K)) and not kis.kr_ext_now(datetime(2026, 12, 9, 10, 0, tzinfo=K))
    # 호가 단위·지정가
    assert [kis.kr_tick(p) for p in (1500, 3000, 15000, 30000, 150000, 300000, 800000)] == [1, 5, 10, 50, 100, 500, 1000]
    assert kis.KISDomesticBroker.nxt_limit("buy", {"last": 10000, "ask": 10050, "bid": 9990}) == 10260   # 10050×1.02=10251 → 10원 단위 올림
    assert kis.KISDomesticBroker.nxt_limit("buy", {"last": 10000, "ask": 12000, "bid": 0}) == 10500      # 지금가 +5% 넘게는 안 씀
    assert kis.KISDomesticBroker.nxt_limit("sell", {"last": 10000, "ask": 0, "bid": 9900}) == 9700       # 9900×0.98=9702 → 내림

    # 증권사: 시간외면 NXT 지정가, 정규장이면 KRX 시장가
    class C:
        env = "real"
        def __init__(s): s.calls = []
        def call(s, m, path, tr, body):
            s.calls.append((path, tr, body))
            if path.endswith("inquire-price"):
                return {"output": {"stck_prpr": "10000"}}
            if path.endswith("inquire-asking-price-exp-ccn"):
                return {"output1": {"askp1": "10050", "bidp1": "9990"}}
            if path.endswith("order-cash"):
                s.held += int(body["ORD_QTY"])
                return {"output": {"ODNO": "1", "KRX_FWDG_ORD_ORGNO": "0"}}
            if path.endswith("inquire-balance"):
                return {"output1": [{"pdno": "111111", "hldg_qty": str(s.held), "pchs_avg_pric": "10040", "prpr": "10040"}] if s.held else []}
            return {"output1": []}
    c = C(); c.held = 0
    br = kis.KISDomesticBroker(c, "12345678"); br.timeout = 3
    import autostock.brokers.kis as kmod
    old = kmod.kr_ext_now
    try:
        kmod.kr_ext_now = lambda now=None: True
        f = br.buy_now("111111", 3, 10000)
        o = [x for x in c.calls if x[0].endswith("order-cash")][-1][2]
        assert f and f.qty == 3 and o["EXCG_ID_DVSN_CD"] == "NXT" and o["ORD_DVSN"] == "00" and o["ORD_UNPR"] == "10260"
        kmod.kr_ext_now = lambda now=None: False
        br.buy_now("111111", 1, 10000)
        o = [x for x in c.calls if x[0].endswith("order-cash")][-1][2]
        assert o["EXCG_ID_DVSN_CD"] == "KRX" and o["ORD_DVSN"] == "01"
    finally:
        kmod.kr_ext_now = old

    # 장부: 애프터마켓에 대기 주문은 바로 사고, 시간외 가격이 손절선 아래여도 손절은 안 함
    now = datetime(2026, 12, 9, 16, 0, tzinfo=K)
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, sym)); trader.sent = True
        return qty, ref
    trader.account = lambda: {"holdings": [{"symbol": "222222", "qty": 5, "avg": 10000, "last": 8000}], "open": []}
    live = dc.Book(str(tmp_path / "l"), 1.0, 1e12, dc.ALL_CASH_FRAC, 8, trader, rules=True, atr_fn=lambda s_: 0.05, market="kr",
                   cash_fn=lambda s_, p: 5_000_000)
    live.s["positions"]["222222"] = {"qty": 5, "entry": 10000, "stop": 9000, "target": 13000, "plan": "trail", "atr": 500, "high": 10000,
                                     "ts": (now - timedelta(days=2)).isoformat(), "until": (now + timedelta(days=30)).isoformat()}
    live.s["orders"].append({"symbol": "111111", "buy_below": 10000, "stop": 9000, "target": 12000, "horizon_days": 10, "ts": now.isoformat(),
                             "expires": (now + timedelta(days=3)).isoformat(), "thesis": "x", "theme": "x", "confidence": .8})
    class B:
        def nxt_quote(self, c_):
            return {"last": 8000.0 if c_ == "222222" else 10000.0, "ask": 0, "bid": 0}
    kr.step_now(live, now, broker=B())
    assert calls == [("buy", "111111")] and "222222" in live.s["positions"]
    n = len(calls)
    kr.step_now(live, datetime(2026, 12, 9, 21, 0, tzinfo=K), broker=B())                  # 20시 이후엔 아무것도 안 함
    assert len(calls) == n


def test_preopen_run_survives_restart(tmp_path):
    """12/9: 22:30 장전 판단 도중 자동 업데이트로 서버가 재시작 → 시작할 때 '끝'으로 적어서 그날 판단이 없었음."""
    from autostock import discover as dc, discover_kr as kr
    now = datetime(2026, 12, 9, 9, 40, tzinfo=ET)                                   # 정규장 (8:30 회차 놓친 뒤)
    assert dc.due(now, "") == "2026-12-09 08:30"                                     # 장 끝날 때까지 따라잡음
    assert dc.due(datetime(2026, 12, 9, 16, 5, tzinfo=ET), "") == ""
    # 시작만 하고 결과가 없는 회차 → 다시
    assert dc.run_left(str(tmp_path), "2026-12-09 08:30", now, ET) == ""
    (tmp_path / "picks.jsonl").write_text(json.dumps({"ts": datetime(2026, 12, 9, 8, 40, tzinfo=ET).isoformat(), "note": "[속보] x"}) + "\n")
    assert dc.run_left(str(tmp_path), "2026-12-09 08:30", now, ET) == ""          # 속보 기록은 장전 판단이 아님
    with open(tmp_path / "picks.jsonl", "a") as f:
        f.write(json.dumps({"ts": datetime(2026, 12, 9, 8, 41, tzinfo=ET).isoformat(), "note": "시장 요약"}) + "\n")
    assert dc.run_left(str(tmp_path), "2026-12-09 08:30", now, ET) == "2026-12-09 08:30"
    assert dc.run_left(str(tmp_path), "2026-12-08 08:30", now, ET) == "2026-12-08 08:30"   # 지난 회차는 그대로
    # 같은 회차는 3번까지만 시도 (계속 꺼지면 Claude 비용이 새지 않게)
    s = {}
    assert [dc.claim_run(s, "k") for _ in range(4)] == [True, True, True, False] and dc.claim_run(s, "k2")
    assert kr.due(datetime(2026, 12, 9, 13, 0, tzinfo=kr.KST), "") == "2026-12-09 08:00"
    assert kr.due(datetime(2026, 12, 9, 15, 25, tzinfo=kr.KST), "") == ""


def test_order_bar_shows_current_price():
    """12/9 사용자: 주문 중 종목에 매수가만 있고 지금가가 없음 → 막대로 지금가·매수가까지 거리."""
    from autostock import web
    usd = lambda v: f"${v:,.2f}"
    h = web.order_bar(21.29, 22.10, 18.5, 27.0, usd)
    assert "$22.10 · 매수가 +3.8%" in h and "3.7% 더 내려오면 삼" in h and "class=wt" in h and "손절 $18.50" in h
    h = web.order_bar(25.63, 25.40, 23.1, 30.7, usd)
    assert "살 구간" in h and "class=ok" in h
    assert "다음 점검" in web.order_bar(468.65, None, 430, 520, usd)
    assert "$10.00" in web.order_bar(10, 10, None, None, usd)                      # 손절·목표 없어도 됨


def test_full_book_order_shows_reason(tmp_path):
    """12/10: 살 구간인데 보유 종목 수 한도가 차서 아무 표시 없이 안 사던 것 → 이유를 주문에 남기고, 자리 나면 지움."""
    from autostock import discover as dc, web
    calls = []
    def trader(side, sym, qty, ref):
        calls.append((side, sym)); trader.sent = True
        return qty, ref
    trader.account = lambda: {"holdings": [{"symbol": "AAA", "qty": 1, "avg": 10, "last": 10}], "open": []}
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 1, trader, rules=True, atr_fn=lambda s_: 0.05)
    now = datetime(2026, 12, 9, 10, 0, tzinfo=ET)
    live.s["positions"]["AAA"] = {"qty": 1, "entry": 10, "stop": 5, "target": 20, "plan": "trail", "atr": .5, "high": 10,
                                  "ts": now.isoformat(), "until": (now + timedelta(days=30)).isoformat()}
    live.s["orders"].append(_live_order("EROC", 7.0, now))
    t = int(now.timestamp())
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 6.9, 6.9, 6.9, 6.9, 1)] if sym == "EROC" else [(t, 10, 10, 10, 10, 1)]}
    live.step(now, q)
    o = live.s["orders"][0]
    assert not calls and o["err"] == "보유 종목 수가 한도 1개에 참 (지금 1개) → 자리 나면 삼"
    h = web.order_bar(7.0, 6.9, 6, 9, lambda v: f"${v}", o["err"])
    assert "살 구간이지만 대기" in h and "class=wt" in h
    live.max_pos = 2                                                            # 한도를 올리면 바로 삼
    live.s["checked"] = 0
    live.step(now + timedelta(minutes=1), q)
    assert calls == [("buy", "EROC")]


def test_sold_when_shows_time():
    from autostock import web
    t = {"ts": datetime(2026, 12, 9, 15, 32, tzinfo=ET).isoformat(), "entry_ts": datetime(2026, 12, 9, 9, 40, tzinfo=ET).isoformat()}
    assert web.sold_when(t) == "판 12/10 05:32 · 6시간 보유"                          # 한국시간
    assert web.sold_when({"ts": t["ts"]}) == "판 12/10 05:32"
    t["entry_ts"] = datetime(2026, 12, 9, 15, 0, tzinfo=ET).isoformat()
    assert web.sold_when(t).endswith("32분 보유")


def test_pick_status_prefers_live_order_and_clears_old_limit(tmp_path):
    """12/11: 한도를 없앴는데 추천 카드에 지난 '한도 8개' 기록이 계속 보이던 것 → 살아 있는 주문 상태가 우선."""
    from autostock import discover as dc, web
    since = "2026-12-09T08:30:00-05:00"
    tr = [{"ts": "2026-12-09T20:00:00-05:00", "kind": "block", "symbol": "ATEN", "why": "보유 종목 수가 한도 8개에 참 (지금 8개) → 자리 나면 삼"}]
    p = {"symbol": "ATEN", "confidence": .5}
    assert web._pick_status(p, tr, since, True, .5, set(), {"ATEN": {"symbol": "ATEN"}}) == ("wait", "주문 대기 · 매수가 이하로 오면 삼")
    assert web._pick_status(p, tr, since, True, .5, set(), {"ATEN": {"err": "주문 가능한 돈 없음"}})[1] == "대기 · 주문 가능한 돈 없음"
    assert web._pick_status(p, tr, since, True, .5, set(), {})[1].startswith("못 삼 · 보유 종목 수가 한도")   # 주문이 없으면 지난 이유
    # 장부: 한도가 풀리면 주문의 지난 '한도' 표시를 첫 점검에서 지움 (시세가 없어도)
    b = dc.Book(str(tmp_path / "b"), 1400, 1_000_000, 0.2, 999)
    now = datetime(2026, 12, 10, 10, 0, tzinfo=ET)
    b.s["orders"].append({**_live_order("ATEN", 41.43, now), "err": "보유 종목 수가 한도 8개에 참 (지금 8개) → 자리 나면 삼"})
    b.step(now, lambda *a, **k: None)
    assert "err" not in b.s["orders"][0]


def test_tiny_cash_skip_is_logged(tmp_path):
    """1주 값도 안 되는 돈이면 주문이 조용히 지워지던 것 → 이유 기록."""
    from autostock import discover as dc
    def trader(side, sym, qty, ref):
        trader.sent = True
        return qty, ref
    trader.account = lambda: {"holdings": [], "open": []}
    b = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, dc.ALL_CASH_FRAC, 999, trader, rules=True, atr_fn=lambda s_: 0.05,
                cash_fn=lambda s_, p: 50.0)
    now = datetime(2026, 12, 10, 10, 0, tzinfo=ET)
    b.s["orders"].append(_live_order("SNPS", 468.0, now))
    t = int(now.timestamp())
    b.step(now, lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 467, 467, 467, 467, 1)]})
    tr = [json.loads(x) for x in open(b.p("trades.jsonl"))]
    assert any(x["kind"] == "skip" and "1주 값보다 적음" in x["why"] for x in tr) and not b.s["orders"]


def test_review_gets_macro_note():
    from autostock import discover as dc
    seen = {}
    class C:
        class messages:
            @staticmethod
            def parse(**k):
                seen["txt"] = k["messages"][0]["content"]
                return type("R", (), {"parsed_output": dc.TargetCall(action="hold", reason="x", next_target_pct=10), "stop_reason": "end"})()
    pos = {"entry": 10, "qty": 1, "target": 12, "stop": 9, "ts": "2026-12-09T10:00:00-05:00"}
    dc.review_target("m", "AAA", pos, 11, client=C(), quote_fn=lambda *a, **k: None, news_fn=lambda q: [],
                     system=dc.PREOPEN_SYSTEM, macro="거시: 12/9 FOMC 0.25%p 인상, 내년 2번 더")
    assert "FOMC 0.25%p 인상" in seen["txt"]
    assert "FOMC" in dc.SYSTEM and "거시" in dc.SYSTEM


def _fomc_setup(tmp_path, power=10_000.0, held=None):
    from autostock import discover as dc
    sent = []
    def trader(side, sym, qty, ref):
        trader.sent = True
        sent.append((side, sym, qty))
        return qty, ref
    trader.account = lambda: {"holdings": [], "open": []}
    b = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, dc.ALL_CASH_FRAC, 999, trader, rules=True, atr_fn=lambda s_: 0.05,
                cash_fn=lambda s_, p: power)
    if held:
        b.s["positions"][held] = {"qty": 10, "entry": 20.0, "stop": 15.0, "stop0": 15.0, "atr": 0.05, "high": 20.0, "plan": "trail",
                                  "target": 30.0, "ts": "2027-01-20T10:00:00-05:00", "until": "2027-01-30T10:00:00-05:00"}
        b.save()
    return dc, b, sent


def test_fomc_all_in_bear_buys_soxs_and_sells_soxl(tmp_path):
    """FOMC 성명서가 나오면 바로 판단 → 긴축이면 SOXS 에 주문 가능한 돈 전부, 들고 있던 SOXL 은 매도."""
    dc, b, sent = _fomc_setup(tmp_path, held="SOXL")
    now = datetime(2027, 1, 27, 14, 0, 5, tzinfo=ET)
    t = int(now.timestamp())
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 20, 20, 20, 20, 1)]}
    items = lambda: [{"title": "Federal Reserve issues FOMC statement", "link": "https://x/monetary20270127a.htm", "ts": now.timestamp()}]
    call = dc.FomcCall(direction="bear", confidence=0.7, summary="0.25%p 인상", reason="예상보다 매파적")
    folder = str(tmp_path / "d")
    r = dc.fomc_step(None, folder, lambda: (None, b), now, items_fn=items, text_fn=lambda u: "The Committee decided to raise",
                     judge=lambda: (call, {"usd": 0}), quote_fn=q, atr_fn=lambda s_: 0.05)
    assert r["symbol"] == "SOXS" and r["bought"] == ["SOXS"] and r["sold"] == ["SOXL"]
    assert ("sell", "SOXL", 10) in sent
    soxs = [x for x in sent if x[0] == "buy" and x[1] == "SOXS"]
    assert soxs and soxs[0][2] == int(10_000 * dc.CASH_USE * 0.5 / 20)  # 12/12: 주문 가능한 돈의 절반 (25% 한도와 무관)
    assert dc.hold_days("SOXL") == dc.INV_DAYS == dc.hold_days("SOXS")
    # 같은 성명서는 다시 판단하지 않음
    assert dc.fomc_step(None, folder, lambda: (None, b), now, items_fn=items, text_fn=lambda u: "",
                        judge=lambda: 1 / 0, quote_fn=q) is None


def test_fomc_low_confidence_or_unclear_does_not_buy(tmp_path):
    dc, b, sent = _fomc_setup(tmp_path)
    now = datetime(2027, 1, 27, 14, 0, 5, tzinfo=ET)
    items = lambda: [{"title": "Federal Reserve issues FOMC statement", "link": "L1", "ts": now.timestamp()}]
    call = dc.FomcCall(direction="bull", confidence=0.55, summary="동결", reason="예상대로")
    r = dc.fomc_step(None, str(tmp_path / "d"), lambda: (None, b), now, items_fn=items, text_fn=lambda u: "",
                     judge=lambda: (call, {"usd": 0}), quote_fn=lambda *a, **k: None)
    assert r["bought"] == [] and "60%" in r["skip"]["SOXL"] and not sent and not b.s["orders"]
    # FOMC 가 아닌 보도자료는 무시
    other = lambda: [{"title": "Federal Reserve Board announces approval of application", "link": "L2", "ts": now.timestamp()}]
    assert dc.fomc_step(None, str(tmp_path / "d"), lambda: (None, b), now, items_fn=other, text_fn=lambda u: "", judge=lambda: 1 / 0) is None


def test_fomc_window_and_min_conf():
    from autostock import discover as dc
    assert dc.fomc_window(datetime(2027, 1, 27, 13, 59, 45, tzinfo=ET))
    assert dc.fomc_window(datetime(2027, 1, 27, 14, 5, tzinfo=ET))
    assert not dc.fomc_window(datetime(2027, 1, 27, 14, 30, tzinfo=ET))
    assert not dc.fomc_window(datetime(2027, 1, 26, 14, 0, tzinfo=ET))
    assert dc.MIN_CONF == 0.6 and dc.FOMC_MIN_CONF == 0.6


def test_news_sell_strict_rules(tmp_path):
    """12/12: 속보 악재 매도 7번 중 6번 손실 → 산 지 24시간 안 안 팖, 시간외 안 팖(다음 정규장), 확신 80% 미만 안 팖."""
    from autostock import discover as dc
    calls = []
    tr = lambda side, sym, q, px: (calls.append((side, sym, q)) or (q, px))
    b = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 999, tr, rules=True, atr_fn=lambda s_: 0.05)
    post = datetime(2026, 12, 11, 18, 6, tzinfo=ET)                      # 금요일 애프터장
    for s_, age in (("NEW", 1), ("OLD", 72)):
        b.s["positions"][s_] = {"qty": 10, "entry": 10.0, "stop": 5.0, "stop0": 5.0, "atr": 0.5, "high": 10.0, "plan": "trail",
                                "target": 30.0, "ts": (post - timedelta(hours=age)).isoformat(), "until": "2027-03-01T00:00:00-05:00"}
    assert dc.mark_news_sells(b, ["NEW", "OLD"], "유상증자", post) == ["OLD"]   # 산 지 1시간 → 안 팖
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(int(post.timestamp()), 10, 10, 10, 10, 1)]}
    b.step(post, q, ext=True)
    assert not calls and "OLD" in b.s["positions"]                         # 시간외엔 안 팖
    mon = datetime(2026, 12, 14, 9, 45, tzinfo=ET)                          # 다음 정규장(월요일)에 팖
    b.step(mon, lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(int(mon.timestamp()), 10, 10, 10, 10, 1)]})
    assert calls == [("sell", "OLD", 10)] and "NEW" in b.s["positions"]
    assert dc.NEWS_SELL_CONF == 0.8 and dc.Alert(is_event=False, headline="", why="", confidence=0).sell_confidence == 0
    assert "sell_confidence" in dc.ALERT_SYSTEM


def test_core_signal_and_weights():
    from autostock import core
    up = [100 * 1.001 ** i for i in range(260)]                        # 조용한 상승 → 변동성 낮음 → 3배 한도
    s = core.signal(up)
    assert s["above"] and s["e"] == 3.0 and core.weights(3.0) == {"TQQQ": 1.0, "QQQ": 0.0}
    down = [100 * 0.999 ** i for i in range(260)]
    assert core.signal(down)["e"] == 0 and core.weights(0) == {}            # 12/22: SGOV 안 삼 → 남는 몫은 AI
    assert core.weights(0.5) == {"QQQ": 0.5} and core.weights(2.0) == {"TQQQ": 0.5, "QQQ": 0.5}
    import random
    random.seed(3)
    wig = [100.0]
    for i in range(259):
        wig.append(wig[-1] * (1.0015 + random.choice((-1, 1)) * 0.02))    # 변동성 약 32%
    s1 = core.signal(wig)
    assert s1["above"] and 0.8 < s1["raw"] < 1.4
    assert core.signal(wig, prev_e=s1["raw"] + 0.2)["e"] == round(s1["raw"] + 0.2, 3)   # 0.3 안쪽 변화는 그대로
    assert core.signal(up[:100])["e"] == 0                              # 자료 부족
    # 12/24: 추세 = 50일선 > 200일선 (골든크로스). 가격만 200일선을 넘은 V자 반등은 아직 안 삼, 상승 추세 속 짧은 급락은 계속 들고 감
    v = [100 * 0.998 ** i for i in range(230)] + [100 * 0.998 ** 229 * 1.012 ** i for i in range(1, 31)]
    sv = core.signal(v)
    assert v[-1] > sv["sma"] and sv["fast"] < sv["sma"] and not sv["above"] and sv["e"] == 0
    assert "50일선" in sv["why"] and "하락 추세" in sv["why"]
    dip = up[:240] + [up[239] * 0.985 ** i for i in range(1, 21)]
    sd = core.signal(dip)
    assert dip[-1] < sd["sma"] < sd["fast"] and sd["above"] and sd["e"] > 0


def test_core_plan_sells_first_and_only_own():
    from autostock import core
    px = {"QQQ": 500.0, "TQQQ": 50.0, "SGOV": 100.0}
    o = core.plan(10_000, {"SGOV": 1.0}, {"QQQ": 10}, px, power=200)
    assert o[0] == ("sell", "QQQ", 10) and o[1][0] == "buy" and o[1][1] == "SGOV" and o[1][2] == int(5200 * core.CASH_USE / 100)
    o = core.plan(10_000, {"TQQQ": 0.5, "QQQ": 0.5}, {}, px, power=3000)     # 돈이 모자라면 같은 비율로 줄여서
    f = 3000 * core.CASH_USE / 10_000
    assert o == [("buy", "QQQ", int(10 * f)), ("buy", "TQQQ", int(100 * f))]


def test_core_step_once_a_day_and_ai_room(tmp_path):
    from autostock import core
    d = str(tmp_path)
    now = datetime(2026, 12, 14, 15, 52, tzinfo=ET)
    t = int(now.timestamp())
    up = [(t - (300 - i) * 86400, 0, 0, 0, 100 * 1.001 ** i, 1) for i in range(300)]
    def q(sym, rng="5d", interval="5m", prepost=False):
        if sym == "QQQ" and interval == "1d":
            return {"meta": {}, "bars": up}
        p = {"QQQ": up[-1][4], "TQQQ": 50.0, "SGOV": 100.0}[sym]
        return {"meta": {}, "bars": [(t, p, p, p, p, 1)]}
    class B:
        def buying_power(self, sym, px): return 10_000.0
    sent = []
    def trader(side, sym, qty, ref):
        sent.append((side, sym, qty)); return qty, ref
    assert core.core_step(d, 0.8, datetime(2026, 12, 14, 12, 0, tzinfo=ET), B(), trader, 0.0, q) is None   # 시간 아님
    r = core.core_step(d, 0.8, now, B(), trader, 2000.0, q)
    assert r["sig"]["e"] == 3.0 and sent and sent[0][:2] == ("buy", "TQQQ")
    assert sent[0][2] == int(min(12_000 * 0.8, 10_000 * core.CASH_USE) / 50)
    assert core.core_step(d, 0.8, now, B(), trader, 2000.0, q) is None      # 하루 한 번
    st = core.load_state(d)
    assert st["own"]["TQQQ"] == sent[0][2]
    # AI 몫: 봇 전체 돈의 20% − AI 보유
    room = core.ai_room(d, 0.8, ai_value=1000.0, power=500.0)
    tot = st["own"]["TQQQ"] * 50 + 1000 + 500
    assert abs(room - max(0, min(500, tot * 0.2 - 1000))) < 1e-6
    assert core.ai_room(d, 0.0, 1000.0, 500.0) == 500.0                     # 꺼져 있으면 그대로


def test_core_downtrend_gives_its_share_to_ai(tmp_path):
    """12/22: 하락 추세면 핵심은 ETF 를 안 사고(예전 SGOV 는 팖) 그 몫을 AI 가 다 씀. e<1 이면 남는 몫만 AI 에."""
    from autostock import core
    d = str(tmp_path)
    now = datetime(2026, 12, 21, 15, 52, tzinfo=ET)
    t = int(now.timestamp())
    down = [(t - (300 - i) * 86400, 0, 0, 0, 100 * 0.999 ** i, 1) for i in range(300)]
    def q(sym, rng="5d", interval="5m", prepost=False):
        if sym == "QQQ" and interval == "1d":
            return {"meta": {}, "bars": down}
        p = {"QQQ": down[-1][4], "TQQQ": 50.0, "SGOV": 100.0}[sym]
        return {"meta": {}, "bars": [(t, p, p, p, p, 1)]}
    class B:
        def buying_power(self, sym, px): return 10_000.0
    sent = []
    def trader(side, sym, qty, ref):
        sent.append((side, sym, qty)); return qty, ref
    core.save_state(d, {"own": {"SGOV": 3}, "e": 0.0})
    r = core.core_step(d, 0.5, now, B(), trader, 5000.0, q)
    assert r["sig"]["e"] == 0 and sent == [("sell", "SGOV", 3)]            # 사는 건 없음
    assert core.load_state(d)["own"] == {} and core.load_state(d)["w"] == {}
    assert core.ai_room(d, 0.5, ai_value=5000.0, power=10_000.0) == 10_000.0   # AI 가 주문 가능한 돈 전부
    core.save_state(d, {"own": {"QQQ": 10}, "px": {"QQQ": 500.0}, "w": {"QQQ": 0.6}, "e": 0.6})
    room = core.ai_room(d, 0.5, ai_value=1000.0, power=4000.0)            # 핵심이 주식에 쓰는 몫 = 0.5 × 0.6 = 30%
    assert abs(room - min(4000.0, (5000 + 1000 + 4000) * 0.7 - 1000)) < 1e-6
    assert core.ai_room(str(tmp_path / "new"), 0.5, 1000.0, 700.0) == 700.0   # 아직 판단 전이면 AI 가 다 씀


def test_ai_buys_half_in_downtrend(tmp_path):
    from autostock import discover as dc
    def run(above):
        sent = []
        def trader(side, sym, qty, ref):
            trader.sent = True; sent.append(qty); return qty, ref
        trader.account = lambda: {"holdings": [], "open": []}
        b = dc.Book(str(tmp_path / f"l{above}"), 1400, 1_000_000, dc.ALL_CASH_FRAC, 999, trader, rules=True, atr_fn=lambda s_: 0.05,
                    cash_fn=lambda s_, p: 10_000.0, regime_fn=lambda: {"above": above})
        now = datetime(2026, 12, 14, 10, 0, tzinfo=ET)
        b.s["orders"].append(_live_order("AAA", 10.0, now))
        t = int(now.timestamp())
        b.step(now, lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 10, 10, 10, 10, 1)]})
        return sent[0]
    up, dn = run(True), run(False)
    assert dn == int(up * dc.DOWN_MULT) or abs(dn - up * dc.DOWN_MULT) <= 1


def test_core_all_stops_ai_buys(tmp_path):
    from autostock import discover as dc
    sent = []
    def trader(side, sym, qty, ref):
        trader.sent = True; sent.append((side, sym)); return qty, ref
    trader.account = lambda: {"holdings": [], "open": []}
    b = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, dc.ALL_CASH_FRAC, 999, trader, rules=True, atr_fn=lambda s_: 0.05,
                cash_fn=lambda s_, p: 10_000.0, no_buy=dc.CORE_ALL_MSG)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=ET)
    rows = [{"symbol": "AAA", "last": 10.0, "hard": "", "confidence": 0.9, "stop": 8.0, "target": 14.0, "horizon_days": 20,
             "thesis": "x", "theme": "t"}]
    assert dc.buy_now(rows, b, now) == [] and not b.s["orders"]
    b.s["orders"].append(_live_order("AAA", 10.0, now))
    t = int(now.timestamp())
    b.step(now, lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {}, "bars": [(t, 10, 10, 10, 10, 1)]})
    assert not sent and b.s["orders"][0]["err"] == dc.CORE_ALL_MSG
    assert dc.all_in_order(b, "SOXL", 0.9, "x", now) == dc.CORE_ALL_MSG


def test_home_perf_actual_vs_expected(tmp_path):
    from autostock import home
    d = str(tmp_path)
    t0 = datetime(2026, 12, 12, 13, 0, tzinfo=home.KST)
    assert home.record_perf(d, None) is None
    home.record_perf(d, 10_000_000, 640.0, t0)
    home.record_perf(d, 10_050_000, 645.0, t0 + timedelta(hours=3))           # 같은 날은 마지막 값으로
    p = home.load_perf(d)
    assert p["start"]["krw"] == 10_000_000 and p["days"]["2026-12-12"]["krw"] == 10_050_000
    home.record_perf(d, 10_200_000, 650.0, t0 + timedelta(days=60))
    h = home.perf_card(d, 10_200_000, 650.0, t0 + timedelta(days=60))
    assert "60일째" in h and "+2.00%" in h and "예상 범위 안" in h and "참고: 나스닥(QQQ)" in h and "+1.56%" in h
    lo = (1.10 ** (60 / 365) - 1) * 100
    assert f"+{lo:.2f}%" in h and "1년 뒤" in h and "<svg" in h
    assert "예상보다 낮음" in home.perf_card(d, 9_500_000, 650.0, t0 + timedelta(days=60))
    assert "오늘부터" in home.perf_card(str(tmp_path / "none"), 1e7, None)


def test_home_total_includes_kr_and_parts_add_up(tmp_path):
    """12/12 사용자 '총자산 표기가 이상': 국내 주식 포함, 위·돈 배분·성적이 같은 총자산, 칸 합 = 총자산."""
    from autostock import home
    us = [{"symbol": "NVDA", "qty": 2, "value": 400.0, "pnl": -20.0}]
    kr = [{"symbol": "005930", "name": "삼성전자", "qty": 10, "value": 700_000, "pnl": 30_000, "pnl_pct": 4.5}]
    summ = {"total_krw": 5_000_000, "usd_rate": 1400.0, "usd_cash": 1000.0, "cash_krw": 2_640_000}
    # 1) 계좌 전체 자산이 있으면 그 값 (국내 주식 포함)
    A = home.account_total({"holdings": us, "kr_holdings": kr, "summary": summ, "assets": {"total": 5_700_000}}, 1300)
    assert A["total"] == 5_700_000 and A["us"] == 560_000 and A["kr"] == 700_000
    assert abs(A["us"] + A["kr"] + A["cash"] - A["total"]) < 1 and A["pnl"] == -28_000 + 30_000
    # 2) 없으면 해외 총자산 + 국내 주식
    B = home.account_total({"holdings": us, "kr_holdings": kr, "summary": summ}, 1300)
    assert B["total"] == 5_700_000 and B["src"] == "해외 + 국내 주식"
    # 3) 말이 안 되는 전체 자산(주식보다 적음)은 무시
    C = home.account_total({"holdings": us, "kr_holdings": kr, "summary": summ, "assets": {"total": 100}}, 1300)
    assert C["total"] == 5_700_000
    # 성적 기준점: 계산 방식이 바뀌면 다시 시작
    d = str(tmp_path)
    with open(home.perf_path(d), "w") as f:
        json.dump({"start": {"day": "2026-12-12", "krw": 5_000_000}, "days": {}}, f)
    p = home.record_perf(d, 5_700_000, 640.0, datetime(2026, 12, 12, 20, 0, tzinfo=home.KST))
    assert p["basis"] == home.PERF_BASIS and p["start"]["krw"] == 5_700_000



def test_core_zero_unwinds_own_holdings(tmp_path):
    """12/17 사용자: 핵심 0% → 핵심이 산 SGOV 는 정규장에 다 팔고, 장 밖에서는 기다림."""
    from autostock import core, market_hours
    d = str(tmp_path)
    core.save_state(d, {"own": {"SGOV": 10}})
    sold = []
    tr = lambda side, sym, q, ref: sold.append((side, sym, q)) or (q, ref)   # noqa: E731
    qf = lambda s, r="1d", i="5m": {"bars": [(0, 100, 100, 100, 100.5, 1)]}   # noqa: E731
    assert core.core_step(d, 0.0, datetime(2026, 12, 17, 8, 0, tzinfo=market_hours.ET), None, tr, 0, qf) is None
    r = core.core_step(d, 0.0, datetime(2026, 12, 17, 11, 0, tzinfo=market_hours.ET), None, tr, 0, qf)
    assert sold == [("sell", "SGOV", 10)] and r["unwind"] and core.load_state(d)["own"] == {}
    assert core.core_step(d, 0.0, datetime(2026, 12, 17, 11, 10, tzinfo=market_hours.ET), None, tr, 0, qf) is None


def _kr_live(tmp_path, calls):
    from autostock import discover as dc
    return dc.Book(str(tmp_path / "live"), 1.0, 1e12, dc.ALL_CASH_FRAC, 8, lambda s_, y, q, r: calls.append((s_, y, q)) or (q, r),
                   rules=True, atr_fn=lambda s_: 0.05, market="kr", account_fn=lambda: {"holdings": [], "open": []},
                   cash_fn=lambda s_, p: 5_000_000)


def test_kr_news_does_not_chase_contract_buyback_cancel_bonus_filings(tmp_path):
    """12/24 사용자 승인: 공급계약·수주·소각·무상증자 공시를 보고 사는 속보 매수는 막음 (1분 뒤 사도 이미 반영, 그 뒤 평균 하락)."""
    from types import SimpleNamespace as N
    from autostock import discover_kr as kr
    now = datetime(2026, 12, 7, 10, 0, tzinfo=kr.KST)
    assert "공급계약·수주, 주식 소각, 무상증자" in kr.ALERT_SYSTEM and "is_event=false" in kr.ALERT_SYSTEM
    q = lambda sym, rng="5d", interval="5m", prepost=False: {"meta": {"chartPreviousClose": 10000}, "bars": [(now.timestamp(), 10500, 10500, 10500, 10500, 1)]}
    for i, (title, reason) in enumerate((("[코스닥]가나전자 - 단일판매ㆍ공급계약체결", "매출 50% 규모 계약"),
                                         ("[코스닥]가나전자 - 주식소각결정", "주주환원"),
                                         ("[코스닥]가나전자 - 주요사항보고서(무상증자결정)", "1주당 1주"),
                                         ("가나전자, 중동서 대형 플랜트 따내", "5천억 수주"))):     # 제목에 없어도 고른 이유에 있으면 막음
        calls = []
        live = _kr_live(tmp_path / str(i), calls)
        heads = [{"ts": now.timestamp(), "publisher": "DART 공시", "title": title, "tickers": []}]
        alert = kr.KRAlert(is_event=True, headline=title, why="x", confidence=.9,
                           picks=[kr.KRFastPick(symbol="111111", name="가나전자", reason=reason, confidence=.9)])
        r = kr.news_step(N(model="m"), str(tmp_path / f"kr{i}"), lambda: live, now, fetch=lambda: heads, screen=lambda h: (alert, {}),
                         quote_fn=q, atr_fn=lambda s_: 0.05, name_fn=lambda c: "가나전자")
        assert r["bought"] == [] and not calls and not live.s["orders"], title
        ev = [json.loads(l) for l in open(tmp_path / f"kr{i}" / "news.jsonl", encoding="utf-8") if '"event"' in l][-1]
        assert "공급계약" in ev["skip"]["111111"]                     # 화면의 '안 산 이유'


def test_filings_guard_blocks_recent_bad_filings_in_buy_now(tmp_path, monkeypatch):
    """국내: 최근 90일 안 유상증자·CB 공시 종목 안 삼 / 미국: 직전 실적 SUE ≤ -2 종목 안 삼. 자료가 없으면 막지 않음."""
    from autostock import discover as dc, filings
    now = datetime(2026, 12, 24, 9, 0, tzinfo=filings.KST)
    R = lambda s: {"symbol": s, "confidence": .9, "last": 10, "hard": "", "stop": 9, "target": 12, "horizon_days": 10, "thesis": "t", "theme": "t"}
    rows = [R("111111"), R("222222"), R("333333"), R("BADQ"), R("GOOD")]
    monkeypatch.setattr(filings, "FOLDER", None)
    assert filings.guard(rows, now) == rows                          # 필터 꺼짐(폴더 없음) → 그대로
    monkeypatch.setattr(filings, "FOLDER", str(tmp_path / "filings"))
    assert filings.guard(rows, now) == rows                          # 아직 받은 자료 없음 → 막지 않음
    filings._save("kr_bad.json", {"updated": now.isoformat(), "rows": {
        "111111": {"date": "2026-12-20", "kind": "유상증자", "corp": "가", "title": "t"},
        "222222": {"date": "2026-08-01", "kind": "전환사채 발행", "corp": "나", "title": "t"}}})       # 90일 넘음 → 삼
    filings._save("us_bad.json", {"updated": now.isoformat(), "rows": {"BADQ": {"sue": -3.1, "end": "2026-09-30", "eps": .1, "eps_ly": .5}}})
    g = {r["symbol"]: r for r in filings.guard(rows, now)}
    assert g["111111"]["hard"] == "filing" and "유상증자" in g["111111"]["why"]
    assert g["BADQ"]["hard"] == "filing" and "SUE -3.1" in g["BADQ"]["why"]
    assert not g["222222"]["hard"] and not g["333333"]["hard"] and not g["GOOD"]["hard"]
    calls = []
    live = dc.Book(str(tmp_path / "l"), 1400, 1_000_000, 0.2, 5, lambda side, sym, qty, ref: calls.append(sym) or (qty, ref))
    got = dc.buy_now(rows, live, now, n=5)
    assert set(got) == {"222222", "333333", "GOOD"}
    guarded = dc.chase_guard([R("BADQ")], lambda *a, **k: None)
    assert dc.skip_reasons([R("BADQ")], guarded, live, got, .6)["BADQ"].startswith("직전 실적 크게 나쁨")


def test_filings_sue_table():
    from autostock import filings
    now = datetime(2026, 12, 24, tzinfo=filings.KST)
    qs = filings.quarters(now, 14)
    assert qs[0] == "CY2026Q4" and qs[1] == "CY2026Q3" and qs[4] == "CY2025Q4" and qs[-1] == "CY2023Q3"
    ends = {q: f"{q[2:6]}-{int(q[7]) * 3:02d}-28" for q in qs}
    eps = {q: 1.0 + 0.01 * i * (1 if i % 2 else -1) for i, q in enumerate(reversed(qs))}   # 평소 변화는 작음
    frames = {q: [] for q in qs}
    for q in qs[1:]:                                               # 1: 최근 분기 크게 나쁨
        frames[q].append({"cik": 1, "val": eps[q] - (2.0 if q == "CY2026Q3" else 0), "end": ends[q]})
        frames[q].append({"cik": 2, "val": eps[q] + (0.5 if q == "CY2026Q3" else 0), "end": ends[q]})   # 2: 좋음
    for q in qs[4:]:                                               # 3: 마지막 실적이 오래됨 (분기 끝이 135일 넘음)
        frames[q].append({"cik": 3, "val": eps[q] - (2.0 if q == "CY2025Q4" else 0), "end": ends[q]})
    for q in qs[1:5]:                                              # 4: 과거 자료가 적음 (비교할 변화 4개 미만)
        frames[q].append({"cik": 4, "val": eps[q], "end": ends[q]})
    t = filings.sue_table(frames, now)
    assert t[1]["sue"] <= -2 and t[2]["sue"] > 2 and 3 not in t and 4 not in t
    assert t[1]["end"] == ends["CY2026Q3"]


def test_filings_refresh_kr_and_us_with_fake_sources(tmp_path, monkeypatch):
    from autostock import filings
    monkeypatch.setattr(filings, "FOLDER", str(tmp_path / "f"))
    now = datetime(2026, 12, 24, 9, 0, tzinfo=filings.KST)

    def row(cc, corp, title, date):
        return (f"<tr><td>1</td><td><a href=\"javascript:openCorpInfoNew('{cc}', 'winCorpInfo', '/dsae001/selectPopup.ax');\">{corp}</a></td>"
                f"<td><a href=\"/dsaf001/main.do?rcpNo=20261220000001\">{title}</a></td><td>{corp}</td><td>{date}</td><td></td></tr>")
    pages = {"주요사항보고서(유상증자결정)": row("00000001", "가나전자", "주요사항보고서(유상증자결정)", "2026.12.20")
             + row("00000002", "다라", "[기재정정]주요사항보고서(유상증자결정)", "2026.11.02")
             + row("00000003", "마바", "주요사항보고서(유상증자결정)(자회사의 주요경영사항)", "2026.12.01")
             + row("00000004", "비상장", "주요사항보고서(유상증자결정)", "2026.12.01") + "[총 4건]",
             "주요사항보고서(전환사채권발행결정)": row("00000001", "가나전자", "주요사항보고서(전환사채권발행결정)", "2026.12.22") + "[총 1건]",
             "주요사항보고서(무상증자결정)": row("00000005", "사아", "주요사항보고서(무상증자결정)", "2026.12.01")
             + row("00000002", "다라", "주요사항보고서(무상증자결정)", "2026.11.20")       # 유상증자(11/02, 90일)가 더 오래 막음
             + row("00000006", "자차", "주요사항보고서(무상증자결정)", "2026.10.01") + "[총 3건]"}
    popups = []
    def popup(c):
        popups.append(c)
        return {"00000001": "<td>종목코드</td><td>111111</td>", "00000002": "종목코드 222222", "00000005": "종목코드 555555",
                "00000006": "종목코드 666666"}.get(c, "<td>종목코드</td><td></td>")
    assert filings.refresh_kr(now, search=lambda rn, page: pages[rn] if page == 1 else "", popup=popup) == 4
    rows = filings._load("kr_bad.json")["rows"]
    assert rows["111111"]["kind"] == "전환사채 발행" and rows["111111"]["date"] == "2026-12-22"     # 더 최근 공시
    assert rows["222222"]["kind"] == "유상증자" and "333333" not in rows                             # 자회사 공시는 뺌
    assert popups.count("00000001") == 1                                                         # 종목코드는 한 번만 찾음
    assert filings.bad("111111", now).startswith("12-22 전환사채 발행")
    assert rows["222222"]["kind"] == "유상증자" and filings.bad("222222", now).startswith("11-02 유상증자 공시 → 90일")
    assert filings.bad("555555", now) == "12-01 무상증자 공시 → 60일 안 삼"          # 12/27: 무상증자는 60일
    assert filings.bad("666666", now) == ""                                          # 10/01 무상증자: 60일 지남 → 삼

    qs = filings.quarters(now, 14)
    def get(url):
        if url.endswith("company_tickers.json"):
            return {"0": {"cik_str": 1, "ticker": "BADQ", "title": "x"}, "1": {"cik_str": 2, "ticker": "OKAY", "title": "y"}}
        q = url.rsplit("/", 1)[1][:-5]
        if q == "CY2026Q4" or "Basic" in url:
            raise OSError("404")
        i = qs.index(q)
        bump = -3.0 if q == "CY2026Q3" else 0.0
        return {"data": [{"cik": 1, "val": 1 + 0.02 * (i % 3) + bump, "end": f"{q[2:6]}-{int(q[7]) * 3:02d}-28"},
                         {"cik": 2, "val": 1 + 0.02 * (i % 3), "end": f"{q[2:6]}-{int(q[7]) * 3:02d}-28"}]}
    assert filings.refresh_us(now, get=get) == 1
    assert list(filings._load("us_bad.json")["rows"]) == ["BADQ"] and filings.bad("OKAY", now) == ""


def test_kr_morning_picks_skip_contract_filing_theses():
    """12/24 사용자 승인: 아침 8시 국장 추천도 공급계약 공시를 근거로 고르지 않음 (프롬프트 + 서버)."""
    from autostock import discover_kr as kr
    assert "공급계약(단일판매·공급계약체결) 공시를 근거로 고르지 말 것" in kr.SYSTEM and "대형 수주·공급 계약 공시," not in kr.SYSTEM
    rows = [{"symbol": "111111", "hard": "", "thesis": "12/23 1,200억 단일판매ㆍ공급계약체결 공시 (매출의 40%)"},
            {"symbol": "222222", "hard": "", "thesis": "수주잔고 3년치, 선가 상승"},
            {"symbol": "333333", "hard": "name", "thesis": "공급계약"}]
    out = kr.no_contract(rows)
    assert out[0]["hard"] == "filing_chase" and not out[1]["hard"] and out[2]["hard"] == "name"


def test_adapt_grades_sources_and_adjusts_size_only_with_evidence(tmp_path, monkeypatch):
    """12/24 사용자 '매일 보면서 적응형으로': 끝난 거래를 방식별로 채점 → 확실히 나쁘면 0.5배, 좋으면 1.25배, 12번 전엔 그대로."""
    from autostock import adapt
    now = datetime(2026, 12, 24, 16, 0, tzinfo=adapt.__dict__.get("KST") or timezone(timedelta(hours=9)))
    d = tmp_path / "data"
    (d / "discover_live").mkdir(parents=True)
    (d / "discover_kr_live").mkdir(parents=True)
    rows = []
    for i in range(14):                                   # 미국 속보 매수: 14번, 대부분 손해 (예전 기록 → queue 에서 이유 찾기)
        ts = (now - timedelta(days=30 - i)).isoformat()
        rows.append({"ts": ts, "kind": "queue", "symbol": f"N{i}", "confidence": .8, "why": "[속보] 대형 계약"})
        rows.append({"ts": ts, "kind": "sell", "symbol": f"N{i}", "pnl_pct": -3.0 + (i % 3), "why": "손절"})
    for i in range(5):                                    # 미국 장전 추천: 5번뿐 → 판단 보류
        rows.append({"ts": (now - timedelta(days=5)).isoformat(), "kind": "sell", "symbol": f"P{i}", "pnl_pct": 8.0, "why": "목표",
                     "thesis": "AI 서버 수요", "conf": .7})
    rows.append({"ts": (now - timedelta(days=200)).isoformat(), "kind": "sell", "symbol": "OLD", "pnl_pct": -50, "why": "x", "thesis": "[속보] x"})
    (d / "discover_live" / "trades.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    kr = [{"ts": (now - timedelta(days=10 - i)).isoformat(), "kind": "sell", "symbol": f"{i:06d}", "pnl_pct": 3.0 + (i % 4), "why": "목표",
           "thesis": "반도체 수출"} for i in range(13)]
    (d / "discover_kr_live" / "trades.jsonl").write_text("\n".join(json.dumps(r) for r in kr), encoding="utf-8")

    monkeypatch.setattr(adapt, "FOLDER", None)
    assert adapt.mult("us", "[속보] x") == 1.0 and adapt.brief("us") == ""        # 서버 밖: 아무것도 안 바꿈
    st = adapt.review(str(d), now)
    assert st["seg"]["us:news"]["n"] == 14 and st["seg"]["us:news"]["mult"] == 0.5          # 200일 전 거래는 빠짐
    assert st["seg"]["us:pick"]["n"] == 5 and st["seg"]["us:pick"]["mult"] == 1.0           # 표본 부족
    assert st["seg"]["kr:pick"]["mult"] == 1.25 and st["seg"]["kr:news"]["n"] == 0
    assert "속보 매수: 14번 중" in st["brief"]["us"] and "크게 진 거래" in st["brief"]["us"] and "N0" in st["brief"]["us"]
    monkeypatch.setattr(adapt, "FOLDER", str(d / "adapt"))
    changed = adapt.save(st)
    assert len(changed) == 2 and any("속보 매수: 1.0배 → 0.5배" in c for c in changed)
    assert adapt.save(st) == [] and len(adapt.history()) == 1                     # 안 바뀌면 기록 안 늘어남
    assert adapt.mult("us", "[속보] 새 계약") == 0.5 and adapt.mult("us", "실적 개선") == 1.0 and adapt.mult("kr", "x") == 1.25
    assert "속보 매수" in adapt.brief("us")
    html = adapt.card_html(lambda x: x)
    assert "봇 자기 점검" in html and "금액 0.5배" in html and "최근에 스스로 바꾼 것" in html


def test_adapt_multiplier_applies_to_live_buys_and_sell_log_keeps_thesis(tmp_path, monkeypatch):
    from autostock import adapt, discover as dc
    monkeypatch.setattr(adapt, "FOLDER", str(tmp_path / "adapt"))
    os_ = __import__("os")
    os_.makedirs(adapt.FOLDER)
    seg = {"us:news": {"mult": 0.5, "n": 20, "win": 3, "avg": -2, "t": -2, "why": "x"}, "us:pick": {"mult": 1.0, "n": 0, "win": 0, "avg": 0, "t": 0, "why": "y"}}
    with open(os_.path.join(adapt.FOLDER, "state.json"), "w", encoding="utf-8") as f:
        json.dump({"seg": seg, "brief": {}}, f)
    bought = []
    def trader(side, sym, qty, ref):
        bought.append((side, sym, qty)); return (qty, ref)
    now = datetime(2026, 12, 4, 10, 0, tzinfo=ET)
    sizes = {}
    for thesis in ("[속보] 대형 계약", "실적 개선"):
        live = dc.Book(str(tmp_path / thesis[:2]), 1400, 10_000_000, 0.2, 5, trader)
        live.s["orders"].append({"symbol": "AAA", "buy_below": 10.0, "stop": 9.0, "target": 13.0, "horizon_days": 10, "ts": now.isoformat(),
                                 "expires": (now + timedelta(days=2)).isoformat(), "thesis": thesis, "theme": "t", "confidence": .75})
        live.step(now, quote_fn=lambda s, *a, **k: {"meta": {"chartPreviousClose": 10}, "bars": [(now.timestamp(), 10, 10, 10, 10, 1)]})
        sizes[thesis] = live.s["positions"]["AAA"]["qty"]
        assert live.s["positions"]["AAA"]["confidence"] == .75
    assert sizes["[속보] 대형 계약"] * 2 == pytest.approx(sizes["실적 개선"], abs=1)
    later = now + timedelta(hours=1)
    live.step(later, quote_fn=lambda s, *a, **k: {"meta": {"chartPreviousClose": 10}, "bars": [(later.timestamp(), 7, 7, 7, 7, 1)]})
    sell = [json.loads(l) for l in open(live.p("trades.jsonl"), encoding="utf-8") if '"sell"' in l][-1]
    assert sell["thesis"] == "실적 개선" and sell["conf"] == .75 and sell["pnl_pct"] < 0


def test_partial_sells_show_in_past_trades_and_realized_pnl():
    from autostock import web
    ts = "2026-12-29T09:34:00-05:00"
    log = [{"kind": "buy", "symbol": "AAA", "qty": 20, "price": 8.0, "ts": "2026-12-20T10:00:00-05:00"},
           {"kind": "sell_part", "symbol": "AAA", "qty": 10, "price": 10.0, "pnl_pct": 25.0, "why": "[장전 점검] 절반 매도", "ts": ts},
           {"kind": "sell_part", "symbol": "BBB", "qty": 1, "price": 9.0, "pnl_pct": -10.0, "why": "x", "ts": ts},      # 매수 기록 없음 → 수익률로 계산
           {"kind": "sell_part", "symbol": "CCC", "qty": 1, "price": 9.0, "ts": ts},                                     # 알 길이 없음 → 뺌
           {"kind": "sell", "symbol": "AAA", "qty": 10, "price": 7.0, "entry": 8.0, "pnl_pct": -12.5, "why": "손절", "ts": ts}]
    rows = web.sold_rows(log)
    assert [r["symbol"] for r in rows] == ["AAA", "BBB", "AAA"]
    assert rows[1]["entry"] == pytest.approx(10.0)
    assert sum((r["price"] - r["entry"]) * r["qty"] for r in rows) == pytest.approx(20 - 1 - 10)
    assert web.sold_count(rows) == "1번 중 0번 이익 · 일부 매도 2번"
    assert web.sold_qty(rows[0]) == " · 10주 (일부)" and "9일 보유" in web.sold_when(rows[0])


def test_chase_limit_us_15_kr_10(monkeypatch):
    from autostock import discover as dc, filings
    monkeypatch.setattr(filings, "FOLDER", None)
    q = lambda px: (lambda *a, **k: {"meta": {"chartPreviousClose": 100}, "bars": [(0, px, px, px, px, 1)]})
    row = [{"symbol": "AAA", "last": 100, "hard": ""}]
    assert not dc.chase_guard(row, q(114))[0]["hard"]
    assert dc.chase_guard(row, q(116))[0]["hard"] == "chased"
    assert not dc.chase_guard(row, q(109), limit=dc.CHASE_MAX_KR)[0]["hard"]
    assert dc.chase_guard(row, q(111), limit=dc.CHASE_MAX_KR)[0]["hard"] == "chased"


def test_spike_guard_and_kr_after_hours_chase(monkeypatch):
    import time as tm
    from autostock import discover as dc, discover_kr as kr, filings
    monkeypatch.setattr(filings, "FOLDER", None)
    D, off = 86400, 9 * 3600
    t0 = (int(tm.time() + off) // D) * D - off                        # 오늘 0시 (한국)
    def daily(closes, today=None):
        b = [(t0 - (len(closes) - i) * D + 9 * 3600, c, c, c, c, 1) for i, c in enumerate(closes)]
        return {"meta": {"gmtoffset": off}, "bars": b + ([(t0 + 9 * 3600, today, today, today, today, 1)] if today else [])}
    row = [{"symbol": "005930", "last": 100, "hard": ""}]
    hard = lambda d: dc.spike_guard(row, lambda *a, **k: d)[0]["hard"]   # noqa: E731
    assert hard(daily([100, 100, 130])) == "chased"                   # 전날 +30%
    assert hard(daily([100, 100, 120])) == ""
    assert hard(daily([100, 130, 130])) == ""                         # 그저께 급등은 안 막음
    assert hard(daily([100, 130], today=131)) == "chased"             # 오늘 봉이 있어도 직전 거래일을 봄
    assert hard(None) == "" and hard({"meta": {}, "bars": []}) == ""  # 시세 없으면 막지 않음
    class B:
        def __init__(self, px): self.px = px
        def nxt_quote(self, c): return {"last": self.px, "ask": 0, "bid": 0}
    for px, want in ((109, ""), (112, "chased")):                     # 시간외 시세에 전일 종가가 없어도 10% 확인이 됨
        q = kr.nxt_chart(B(px), lambda *a, **k: daily([99, 100]))
        assert dc.chase_guard(row, q, limit=dc.CHASE_MAX_KR)[0]["hard"] == want
