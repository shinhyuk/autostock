"""메인 루프: 빠른 주기로 손절/익절을 감시하고, 느린 주기로 AI에게 판단을 묻는다."""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Callable

from . import indicators
from . import config
from .config import Settings
from . import market_hours
from .market_hours import CLOSE, is_open, minutes_since_open, minutes_to_close, now_et
from .models import Broker, Decision, MarketData
from .risk import Risk
from .state import DayState, OpenTrade

log = logging.getLogger("engine")


def order_test(cfg: Settings, market: MarketData, broker: Broker, out=log.info) -> bool:
    """1주 매수 → 즉시 매도로 실제 주문 경로를 확인한다. 수수료와 호가 차이만큼 소액 손실이 난다."""
    sym = cfg.order_test_symbol or cfg.bull
    if broker.position(sym):
        out(f"이미 {sym} 보유 중이라 주문 테스트를 하지 않습니다.")
        return False
    last = market.quote(sym).last
    out(f"[{cfg.mode}] 주문 테스트: {sym} 현재가 ${last} — 1주 매수…")
    buy = broker.buy(sym, 1, last)
    if not buy:
        out("[FAIL] 매수가 체결되지 않아 취소됐습니다. 잔고(달러/통합증거금)와 해외주식 거래 신청을 확인하세요.")
        return False
    out(f"[OK]   매수 체결 {buy.qty}주 @ ${buy.price}")
    if not cfg.order_test_sell:
        out("매도는 하지 않고 보유합니다. 이후 손절·익절·AI 판단·세션 마감 청산으로 관리됩니다.")
        return True
    for attempt in range(3):
        sell = broker.sell(sym, 1, market.quote(sym).last)
        if sell:
            out(f"[OK]   매도 체결 {sell.qty}주 @ ${sell.price}  (차이 ${sell.price - buy.price:+.2f}, 수수료 별도)")
            return True
        out(f"매도 미체결, 재시도 {attempt + 1}/3…")
    out(f"[FAIL] 매도가 체결되지 않았습니다. {sym} 1주가 계좌에 남아 있습니다.")
    return False


class Engine:
    def __init__(self, cfg: Settings, market: MarketData, broker: Broker, brain,
                 clock: Callable[[], datetime] = now_et, sleep: Callable[[float], None] = time.sleep):
        self.cfg, self.market, self.broker, self.brain = cfg, market, broker, brain
        self.clock, self.sleep = clock, sleep
        self.risk = Risk(cfg)
        self.state_path = os.path.join(cfg.data_dir, f"state_{cfg.mode}.json")
        self.log_path = os.path.join(cfg.data_dir, f"journal_{cfg.mode}.jsonl")
        self.live_path = os.path.join(cfg.data_dir, f"live_{cfg.mode}.json")
        self.act_path = os.path.join(cfg.data_dir, f"activity_{cfg.mode}.jsonl")
        self._act_min: datetime | None = None
        self._closed_note: datetime | None = None
        self._last_price: float | None = None
        self.ledger_path = os.path.join(cfg.data_dir, f"ledger_{cfg.mode}.json")
        self.ledger = self._load_ledger()
        self.st = DayState.load(self.state_path)
        self._refresh_halt()
        self.last_decision_at: datetime | None = None
        self.recent_decisions: list[dict] = []
        self._waiting_logged = ""
        self.orb: dict[str, dict] = {}               # 세션별 개장 범위와 동조 종목 시가
        self.orb_status = ""
        self._orb_minute: datetime | None = None
        self.fade_seen = ""                         # 개장 쏠림 되돌림을 이미 확인한 세션
        self._sig_seen: dict = {}                    # 신호 장부: 같은 신호를 15분에 한 번만 적음
        self._extbox_used: set = set()
        self._news = None                             # 뉴스 판단 기록 (가상매매 실험)
        self._ov_mt = None                            # 결과 페이지 설정(overrides.json) 마지막으로 본 시각                # 시간외 박스: 이미 진입한 (박스 시작, 위치)
        self._noise_cp: tuple | None = None
        self.noise_book = None
        if cfg.noise:
            from .noise import NoiseBook
            self.noise_book = NoiseBook(os.path.join(cfg.data_dir, f"noise_{cfg.bull}.json"))
        self.ref_prices: dict[str, float] = {}       # 직전 AI 판단 때의 가격 (급변 감지용)
        self.trigger = "scheduled"

    # ── 누적 장부: 매일 다시 채우지 않고 손익을 쌓아 그 자산으로 굴린다 ──
    def _load_ledger(self) -> dict:
        try:
            with open(self.ledger_path, encoding="utf-8") as f:
                led = json.load(f)
            if led.get("capital_krw") == self.cfg.capital_krw:
                return led
            log.info("시작 자금이 바뀌어(%s → %s원) 누적 장부를 새로 시작합니다", led.get("capital_krw"), self.cfg.capital_krw)
        except (FileNotFoundError, ValueError):
            pass
        led = {"capital_krw": self.cfg.capital_krw, "start": self.clock().isoformat(), "realized_usd": 0.0, "trades": 0}
        self._save_ledger(led)
        return led

    def _save_ledger(self, led: dict | None = None) -> None:
        try:
            os.makedirs(self.cfg.data_dir, exist_ok=True)
            tmp = self.ledger_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(led or self.ledger, f, ensure_ascii=False)
            os.replace(tmp, self.ledger_path)
        except OSError:
            pass

    @property
    def equity_usd(self) -> float:
        """지금 굴리는 자산 = 시작 자금 + 지금까지 실현 손익 (보유 중인 평가손익은 제외)."""
        return self.cfg.capital_usd + self.ledger["realized_usd"]

    def _refresh_halt(self) -> None:
        """목표·손실 한도·연속 손실로 멈춘 상태는 현재 설정으로 다시 판단한다 (설정을 바꾸고 재시작한 경우)."""
        h = self.st.halted
        if h in ("일일 목표 달성", "일일 손실 한도") or h.endswith("연속 손실"):
            new = self.risk.halt_reason(self.st)
            if new != h:
                log.info("중단 상태 재평가: %s → %s", h, new or "매매 재개")
                self.st.halted = new
                self.st.save(self.state_path)

    # ── 기록 ────────────────────────────────────────────────
    def _journal(self, kind: str, **data) -> None:
        os.makedirs(self.cfg.data_dir, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": self.clock().isoformat(), "kind": kind, **data},
                               ensure_ascii=False) + "\n")

    def _beat(self, now: datetime, status: str) -> None:
        """결과 페이지가 읽는 현재 상태(봇이 살아 있는지, 현재가, 평가손익)."""
        t, last = self.st.open, self._last_price
        data = {"ts": now.isoformat(), "status": status, "model": getattr(self.cfg, "model", ""), "halted": self.st.halted,
                "equity_usd": round(self.equity_usd, 2), "ledger": self.ledger,
                "last": last, "unrealized_usd": round(self.risk.unrealized(t, last), 2) if t and last else None}
        if self.cfg.strategy == "orb":
            o = self.orb.get(market_hours.session_key(now)) or {}
            data["orb"] = {"minutes": self.cfg.orb_minutes, "hh": o.get("hh"), "ll": o.get("ll"),
                           "status": self.orb_status, "symbol": self.cfg.bull}
            c = self.cfg
            if c.box and o.get("hh"):
                off = self._box_off(o)
                if off:
                    data["orb"]["box_off"] = off            # 차트가 매수 시도 구간을 그리지 않도록
                else:
                    w = o["hh"] - o["ll"]
                    data["orb"]["box"] = [round(o["ll"] + c.box_zone * w, 4), round(o["hh"] - c.box_zone * w, 4)]
            if o.get("noise_lvls"):
                data["orb"]["noise"] = [round(x, 4) for x in o["noise_lvls"]]
        sess = market_hours.current(now)
        data["session"] = sess.name if sess else ""
        data["strategy"] = self._strategy(now) if sess else ""
        try:
            os.makedirs(self.cfg.data_dir, exist_ok=True)
            tmp = self.live_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.live_path)
        except OSError:
            pass

    def _krw(self, usd: float) -> str:
        return f"{usd * self.cfg.usdkrw:+,.0f}원"

    # ── 시작 시 계좌와 상태 맞추기 ──────────────────────────
    def reconcile(self) -> None:
        held = [p for s in self.cfg.symbols if (p := self.broker.position(s))]
        t = self.st.open
        if t and not any(p.symbol == t.symbol for p in held):
            log.warning("상태에는 %s 보유인데 계좌에 없음 → 상태 정리", t.symbol)
            self.st.open = None
        if held and not self.st.open:
            p = held[0]
            log.warning("계좌에 기존 %s %d주 발견 → 기본 손절/익절로 관리 시작", p.symbol, p.qty)
            self.st.open = OpenTrade(p.symbol, p.qty, p.avg_price, self.clock().isoformat(),
                                     self.cfg.max_stop_loss_pct, self.cfg.default_take_profit_pct,
                                     self.risk.fee(p.avg_price, p.qty))
        elif self.st.open:
            self.st.open.qty = next(p.qty for p in held if p.symbol == self.st.open.symbol)
        self.st.save(self.state_path)

    # ── 실주문 모드의 사전 점검 ─────────────────────────────
    def _ok_file(self, mode: str, session: str = "regular") -> str:
        suffix = "" if session == "regular" else f"_{session}"
        return os.path.join(self.cfg.data_dir, f"ordertest_{mode}{suffix}.ok")

    def _test_passed(self, mode: str, session: str, sym: str) -> bool:
        """그 세션 주문 경로를 이 종목으로 확인했는지. 종목이 바뀌면(예: 인텔 → SOXL, 레버리지 요건이 다름) 다시 확인한다."""
        try:
            with open(self._ok_file(mode, session), encoding="utf-8") as f:
                parts = f.read().split()
        except FileNotFoundError:
            return False
        return len(parts) > 1 and parts[1] == sym

    def preflight(self, now: datetime) -> bool:
        """kis-demo / live 는 1주 왕복 주문 테스트를 통과해야 매매를 시작한다(통과하면 다음부터 생략).
        세션(정규장/프리마켓/주간거래)마다 주문 방식이 달라 따로 확인한다. 실패하면 1분 뒤 재시도."""
        c = self.cfg
        sess = market_hours.current(now)
        sname = sess.name if sess else "regular"
        if c.mode == "kis-demo" and sname != "regular":
            return False             # 모의투자는 정규장에서만 돌린다(주간거래·프리마켓 주문 미지원)
        if c.mode not in ("kis-demo", "live"):
            return True
        # 정규장·프리마켓·애프터마켓은 같은 주문 API, 주간거래만 다르다 → 같은 경로는 한 번만 확인
        same = ("day",) if sname == "day" else ("regular", "pre", "post")
        sym = c.order_test_symbol or c.bull
        if any(self._test_passed(c.mode, x, sym) for x in same):
            return True
        if self.st.halted or minutes_since_open(now) < c.no_entry_after_open_min:
            return False
        if minutes_to_close(now) < c.no_entry_before_close_min:
            return False
        st = self.st
        if st.test_last_ts and (now - datetime.fromisoformat(st.test_last_ts)).total_seconds() < 60:
            return False             # 실패 후 1분 뒤 재시도
        lines: list[str] = []

        def out(msg: str) -> None:
            lines.append(msg)
            log.info(msg)

        try:
            ok = order_test(c, self.market, self.broker, out=out)
        except Exception as e:
            log.exception("주문 테스트 중 오류")
            lines.append(f"오류: {type(e).__name__}: {e}")
            ok = False
        st.test_attempts += 1
        st.test_last_ts = now.isoformat()
        st.test_symbol = c.order_test_symbol or c.bull
        self._journal("ordertest", ok=ok, session=sname, attempt=st.test_attempts, detail=" / ".join(lines))
        if ok:
            with open(self._ok_file(c.mode, sname), "w") as f:
                f.write(f"{now.isoformat()} {sym}")
            log.info("주문 테스트 통과 — %s (%s 세션) 매매를 시작합니다.", c.mode, sname)
            if not c.order_test_sell:
                self.reconcile()     # 테스트로 산 1주를 보유 포지션으로 넘겨받는다
                if t := self.st.open:
                    self._journal("buy", symbol=t.symbol, qty=t.qty, price=t.entry_price, stop_pct=t.stop_pct,
                                  take_pct=t.take_pct, reason="주문 테스트 매수 (보유로 전환)")
        elif any("APBK16" in x for x in lines):
            # 계좌 요건(거래 신청, 교육 이수, 기본예탁금 등) 거절은 재시도해도 같으므로 이번 세션은 멈춘다
            st.halted = "계좌 요건 미충족으로 주문 거절"
            log.error("계좌 요건 미충족으로 주문이 거절됨 — 이번 세션 %s 매매 중단, 다음 세션에 다시 확인", c.mode)
        else:
            if st.test_attempts >= 200:
                st.halted = "주문 테스트 반복 실패"
                log.error("주문 테스트 200회 실패 — 이번 세션 %s 매매는 하지 않습니다.", c.mode)
            else:
                log.error("주문 테스트 실패 (%d회차) — 1분 뒤 다시 시도합니다.", st.test_attempts)
            self.reconcile()         # 테스트로 산 1주가 남았다면 손절/익절/마감청산으로 관리
        st.save(self.state_path)
        return ok

    # ── 주문 ────────────────────────────────────────────────
    def _recent(self) -> list:
        """최근 거래 승패 (True=이익). 장부에 없으면 거래 기록(journal)에서 채운다: 매수 사이의 매도들을 한 거래로 묶음."""
        if "recent" not in self.ledger:
            wins, acc, open_ = [], 0.0, False
            try:
                with open(self.log_path, encoding="utf-8") as f:
                    for ln in f:
                        try:
                            ev = json.loads(ln)
                        except ValueError:
                            continue
                        if ev.get("kind") == "buy" and open_:
                            wins.append(acc > 0); acc, open_ = 0.0, False
                        elif ev.get("kind") == "sell" and ev.get("pnl_usd") is not None:
                            acc += ev["pnl_usd"]; open_ = True
            except FileNotFoundError:
                pass
            if open_:
                wins.append(acc > 0)
            self.ledger["recent"] = wins[-30:]
        return self.ledger["recent"]

    def recent_factor(self) -> tuple[float, str]:
        """최근 n 번 승률(1승 1패를 미리 더해 흔들림을 줄임)로 투입 비율을 정한다."""
        n = self.cfg.recent_size_n
        if not n:
            return 1.0, ""
        r = self._recent()[-n:]
        p = (sum(r) + 1) / (len(r) + 2)
        f = 0.25 if p < 0.4 else 0.5 if p < 0.55 else 1.0
        return f, f"최근 {len(r)}회 {sum(r)}승 → 승률 {p * 100:.0f}% → 금액 {f * 100:.0f}%"

    def _enter(self, d: Decision, last: float, atr_pct: float | None = None, trail: float | None = None,
               kind: str = "", qty: int | None = None) -> None:
        if not qty:
            qty = self.risk.size(self.st, d, last, self.equity_usd)
            if self.cfg.recent_size_n:
                f, why = self.recent_factor()
                if f < 1 and qty:
                    qty = max(1, int(qty * f))
                    d = d.model_copy(update={"reason": f"{d.reason} · {why}"})
        if qty < 1:
            self._reject(d, "수량 0 (자금 또는 손실 여유 부족)")
            return
        later = 0
        if kind == "orb" and self.cfg.scale_in_frac < 1 and qty >= 2:   # 분할매수: 일부만 먼저
            first = max(1, int(qty * self.cfg.scale_in_frac))
            qty, later = first, qty - first
        fill = self.broker.buy(d.symbol, qty, last)
        if not fill:
            self._reject(d, "매수 미체결")
            return
        stop, take = self.risk.stops(d)
        trail = trail if trail is not None else self.risk.trail(stop, atr_pct)
        self.st.open = OpenTrade(d.symbol, fill.qty, fill.price, self.clock().isoformat(),
                                 stop, take, self.risk.fee(fill.price, fill.qty), fill.price, trail, kind,
                                 later, fill.price * (1 + self.cfg.scale_in_add_pct / 100) if later else 0.0)
        self.st.save(self.state_path)
        log.info("▶ 매수 %s %d주 @ $%.2f  (손절 -%.1f%% / 익절 +%.1f%% / 추적 %.1f%%)  %s",
                 d.symbol, fill.qty, fill.price, stop, take, trail, d.reason)
        self._journal("buy", symbol=d.symbol, qty=fill.qty, price=fill.price,
                      stop_pct=stop, take_pct=take, reason=d.reason, entry_kind=kind)

    def _scale_in(self, t: OpenTrade, last: float) -> None:
        """분할매수 나머지: 처음 산 뒤 예상 방향으로 움직였을 때 추가. 손절·익절 가격은 그대로 두고 평균단가 기준 %만 다시 계산."""
        stop_px = t.entry_price * (1 - t.stop_pct / 100)
        take_px = t.entry_price * (1 + t.take_pct / 100)
        fill = self.broker.buy(t.symbol, t.add_qty, last)
        t.add_qty = 0                                  # 체결이 안 돼도 다시 쫓아가 사지 않는다
        if fill:
            q0 = t.qty
            t.entry_price = (t.entry_price * q0 + fill.price * fill.qty) / (q0 + fill.qty)
            t.qty = q0 + fill.qty
            t.buy_fee += self.risk.fee(fill.price, fill.qty)
            t.stop_pct = (1 - stop_px / t.entry_price) * 100
            t.take_pct = (take_px / t.entry_price - 1) * 100
            log.info("▶ 분할매수 추가 %s %d주 @ $%.2f → 평균 $%.2f, %d주", t.symbol, fill.qty, fill.price, t.entry_price, t.qty)
            self._journal("buy", symbol=t.symbol, qty=fill.qty, price=fill.price, reason="분할매수 추가 (예상 방향으로 움직임)",
                          entry_kind=t.kind)
        self.st.save(self.state_path)

    def _close(self, reason: str, last: float) -> bool:
        t = self.st.open
        assert t is not None
        fill = self.broker.sell(t.symbol, t.qty, last)
        if not fill:
            log.error("매도 미체결(%s) — 다음 틱에 재시도", reason)
            return False
        share = fill.qty / t.qty
        pnl = (fill.price - t.entry_price) * fill.qty - t.buy_fee * share - self.risk.fee(fill.price, fill.qty)
        st = self.st
        st.realized_usd += pnl
        self.ledger["realized_usd"] += pnl
        self.ledger["trades"] += 1 if fill.qty >= t.qty else 0
        self._save_ledger()
        if fill.qty < t.qty:        # 부분 체결: 남은 수량은 계속 보유
            t.buy_fee *= 1 - share
            t.qty -= fill.qty
        else:
            st.open = None
            st.trades += 1
            total = sum(h.get("pnl_usd", 0) for h in st.history if h.get("entry_ts") == t.entry_ts) + pnl
            self.ledger["recent"] = (self._recent() + [total > 0])[-30:]
            self._save_ledger()
            if pnl >= 0:
                st.wins, st.consecutive_losses = st.wins + 1, 0
            else:
                st.losses, st.consecutive_losses = st.losses + 1, st.consecutive_losses + 1
                st.last_loss_ts, st.last_loss_symbol = self.clock().isoformat(), t.symbol
        st.history.append({"symbol": t.symbol, "kind": t.kind, "entry_ts": t.entry_ts, "qty": fill.qty, "entry": t.entry_price,
                           "exit": fill.price, "pnl_usd": round(pnl, 2), "reason": reason,
                           "ts": self.clock().strftime("%H:%M"), "exit_ts": self.clock().isoformat()})
        log.info("◀ 매도 %s %d주 @ $%.2f  손익 $%+.2f (%s)  [%s]  당일 누적 $%+.2f (%s)",
                 t.symbol, fill.qty, fill.price, pnl, self._krw(pnl), reason,
                 st.realized_usd, self._krw(st.realized_usd))
        self._journal("sell", symbol=t.symbol, qty=fill.qty, price=fill.price,
                      pnl_usd=round(pnl, 2), reason=reason, day_usd=round(st.realized_usd, 2))
        if not st.halted and (h := self.risk.halt_reason(st)):
            st.halted = h
            log.info("■ 당일 매매 종료: %s", h)
        st.save(self.state_path)
        return st.open is None

    def _reject(self, d: Decision, why: str) -> None:
        log.info("진입 거부: %s  (AI: %s %s)", why, d.action, d.symbol)
        if self.recent_decisions:
            self.recent_decisions[-1]["rejected"] = why

    # ── AI 판단 ─────────────────────────────────────────────
    def snapshot(self, now: datetime) -> dict:
        c, st = self.cfg, self.st
        sess = market_hours.current(now)
        since = sess.open if sess else None
        market = {}
        for s in c.symbols:
            q, bars = self.market.quote(s), self.market.bars(s, 120)
            today = [b for b in bars if since and b.ts >= since]
            market[s] = {
                "last": q.last,
                "day_change_pct": round((q.last / q.prev_close - 1) * 100, 2) if q.prev_close else None,
                "day_high": max((b.high for b in today), default=None),
                "day_low": min((b.low for b in today), default=None),
                **indicators.summarize(bars, since),
                "last_bar_age_min": round((now - bars[-1].ts).total_seconds() / 60, 1) if bars else None,
            }
            if s == c.bull:   # 봉 데이터는 한 종목만(반대 종목은 거의 거울상)
                market[s]["bars_1m"] = {
                    "columns": "HH:MM,open,high,low,close,volume",
                    "rows": [f"{b.ts:%H:%M},{b.open:.2f},{b.high:.2f},{b.low:.2f},{b.close:.2f},{b.volume:.0f}"
                             for b in bars[-40:]]}
        sector = {}                                  # 주변 종목: 실패해도 판단은 계속한다
        for i, s in enumerate(c.context):
            try:
                q = self.market.quote(s)
                row = {"last": q.last,
                       "day_change_pct": round((q.last / q.prev_close - 1) * 100, 2) if q.prev_close else None}
                if i < c.context_bars:
                    b = self.market.bars(s, 120)
                    full = indicators.summarize(b)
                    row.update({k: full[k] for k in ("ret_5m_pct", "ret_15m_pct", "ret_60m_pct", "rsi14")})
                sector[s] = row
            except Exception as e:
                log.warning("주변 종목 %s 시세 실패: %s", s, e)
        pos = None
        if t := st.open:
            last = market[t.symbol]["last"]
            pos = {"symbol": t.symbol, "qty": t.qty, "entry_price": t.entry_price,
                   "change_pct": round((last / t.entry_price - 1) * 100, 2),
                   "unrealized_usd": round(self.risk.unrealized(t, last), 2),
                   "held_min": round((now - datetime.fromisoformat(t.entry_ts)).total_seconds() / 60),
                   "peak_change_pct": round((max(t.peak_price, last) / t.entry_price - 1) * 100, 2),
                   "stop_loss_pct": t.stop_pct, "take_profit_pct": t.take_pct,
                   "trailing_stop_pct": t.trail_pct}
        return {
            "time_et": now.strftime("%Y-%m-%d %H:%M"),
            "trigger": self.trigger,
            "session": {"day": "daytime_korea_hours", "pre": "us_premarket", "post": "us_afterhours"}.get(
                sess.name if sess else "", "us_regular"),
            "minutes_since_open": round(minutes_since_open(now)),
            "minutes_to_close": round(minutes_to_close(now)),
            "market": market,
            "sector": sector,
            "account": {
                "capital_usd": round(self.equity_usd, 2),
                "day_realized_usd": round(st.realized_usd, 2),
                "day_target_usd": round(c.target_usd, 2),
                "day_max_loss_usd": round(c.max_loss_usd, 2),
                "trades_today": st.trades, "max_trades": c.max_trades_per_day,
                "wins": st.wins, "losses": st.losses,
                "round_trip_fee_pct": c.fee_pct * 2,
                "max_stop_loss_pct": c.max_stop_loss_pct,
                "min_confidence_to_enter": c.min_confidence,
                "take_profit_cap_pct": min(10.0, c.take_profit_max_pct),
                "max_hold_min": c.max_hold_min or None,
                "position": pos,
            },
            "closed_trades_today": st.history[-6:],
            "recent_decisions": self.recent_decisions[-6:],
        }

    def _ask_ai(self, now: datetime) -> None:
        snap = self.snapshot(now)
        self.ref_prices = {s: m["last"] for s, m in snap["market"].items()}
        d: Decision = self.brain.decide(snap)
        log.info("AI: %s %s (확신 %.2f) — %s", d.action, d.symbol, d.confidence, d.reason)
        self.recent_decisions.append({"time": now.strftime("%H:%M"), "action": d.action,
                                      "symbol": d.symbol, "reason": d.reason})
        del self.recent_decisions[:-20]
        self._journal("decision", **d.model_dump())
        t = self.st.open

        if d.action == "HOLD":
            return
        if d.action == "SELL":
            if t:
                self._close("AI 청산: " + d.reason, self.market.quote(t.symbol).last)
            return
        # BUY
        if t and t.symbol == d.symbol:
            return                                   # 추가 매수(물타기) 없음
        if why := self.risk.entry_block(self.st, now, d):
            self._reject(d, why)
            return
        ages = [m["last_bar_age_min"] for m in snap["market"].values()]
        stale = 6 if snap["session"] != "us_regular" else 3
        if any(a is None or a > stale for a in ages):
            self._reject(d, "시세가 갱신되지 않음(휴장/지연 추정)")
            return
        if t and not self._close("반대 방향 전환: " + d.reason, self.market.quote(t.symbol).last):
            return
        if self.st.halted:
            return
        last = self.market.quote(d.symbol).last      # 판단에 걸린 시간 동안 가격이 달아났는지 확인
        if abs(last / snap["market"][d.symbol]["last"] - 1) * 100 > 0.5:
            self._reject(d, "판단 중 가격이 0.5% 이상 움직임")
            return
        self._enter(d, last, snap["market"][d.symbol].get("atr14_pct"))

    def _strategy(self, now: datetime) -> str:
        sess = market_hours.current(now)
        if sess and sess.name != "regular" and self.cfg.ext_strategy:
            return self.cfg.ext_strategy
        return self.cfg.strategy

    # ── 개장 범위 돌파(ORB) 전략 ────────────────────────────
    def _orb_tick(self, now: datetime) -> None:
        """개장 후 orb_minutes 분의 고가·저가를 범위로 잡고, 1분봉 종가가 범위를 벗어나면 그 방향으로 진입한다.
        엔비디아·SOXX 가 개장가 대비 같은 방향이어야 한다. 청산은 손절·익절·추적 손절·장 마감 청산(코드).
        최근 20거래일 백테스트에서 고른 규칙이다(research/README.md)."""
        c = self.cfg
        sess = market_hours.current(now)
        if not sess or sess.name != "regular":
            self.orb_status = "정규장에서만 매매"
            return
        since = minutes_since_open(now)
        if c.open_fade and self._fade_tick(now, sess, since):
            return
        if since < c.orb_minutes:
            self.orb_status = f"범위 형성 중 ({c.orb_minutes - since:.0f}분 남음)"
            return
        minute = now.replace(second=0, microsecond=0)
        if self._orb_minute == minute:               # 1분봉 기준이라 분당 한 번만 본다
            return
        self._orb_minute = minute
        o = self.orb.get(sess.key)
        if o is None:
            end = sess.open + timedelta(minutes=c.orb_minutes)
            rb = [b for b in self.market.bars(c.bull, 120) if sess.open <= b.ts < end]
            if len(rb) < c.orb_minutes * 0.7:
                self.orb_status = "개장 범위 데이터 부족"
                log.warning("개장 범위 봉이 부족함 (%d개)", len(rb))
                return
            o = {"hh": max(b.high for b in rb), "ll": min(b.low for b in rb), "peers": {}}
            o["broke"] = any(b.close > o["hh"] or b.close < o["ll"]                # 재시작 시: 이미 범위를 벗어났었는지
                             for b in self.market.bars(c.bull, 120) if end <= b.ts < minute)
            for p in dict.fromkeys(c.orb_peers + (c.orb_lead_syms if c.orb_lead_min else ())):
                try:
                    pb = [b for b in self.market.bars(p, 120) if b.ts >= sess.open]
                    o["peers"][p] = pb[0].open if pb else None
                except Exception as e:
                    log.warning("동조 종목 %s 시가 조회 실패: %s", p, e)
                    o["peers"][p] = None
            o["vol5"], o["vol_src"] = self._vol5(sess)
            o["gap"] = self._gap(sess, rb[0].open)
            self.orb[sess.key] = o
            log.info("개장 %d분 범위: $%.2f ~ $%.2f · 5일 평균 변동폭 %s", c.orb_minutes, o["ll"], o["hh"],
                     f"{o['vol5']:.1f}% ({o['vol_src']})" if o["vol5"] is not None else f"없음 ({o['vol_src']})")
        self._record_day_range(sess, o)
        done = [b for b in self.market.bars(c.bull, 5) if b.ts < minute]
        bar = done[-1] if done else None
        if bar and (bar.close > o["hh"] or bar.close < o["ll"]):
            o["broke"] = True                        # 보유 중에도 범위 이탈은 기록 (박스권 종료 판단)
        if c.noise and bar and self._noise_tick(now, sess, o, since, bar):
            return
        if self.st.open:
            self.orb_status = "보유 중"
            return
        if self.st.halted:
            self.orb_status = f"종료 ({self.st.halted})"
            return
        def orb_sig(sg_, why, taken=False, **feat):
            """돌파 신호를 장부에 (걸러진 것도 '샀다면' 결과를 보려고)."""
            sd_ = c.bull if sg_ > 0 else c.bear
            if not sd_ or not bar:
                return
            mid_ = (o["hh"] + o["ll"]) / 2
            sp = min(max(abs(bar.close / mid_ - 1) * 100, 0.5), 6.0) if c.orb_stop_mode == "mid" else c.orb_stop_pct
            try:
                ref_ = self.market.quote(sd_).last
            except Exception:
                return
            self._signal(now, "orb", sd_, ref_, sp, c.orb_take_pct, taken, why, since=round(since), **feat)
        if c.vol_filter_min and o["vol5"] is not None and o["vol5"] < c.vol_filter_min:
            self.orb_status = (f"오늘 쉼: 5일 평균 변동폭 {o['vol5']:.1f}% < {c.vol_filter_min}% "
                               f"(조용한 장은 가짜 돌파가 많음)")
            if bar and (bar.close > o["hh"] or bar.close < o["ll"]) and since <= c.orb_window_min:
                orb_sig(1 if bar.close > o["hh"] else -1, f"조용한 장 쉼: 5일 변동 {o['vol5']:.1f}%")
            return
        if not bar or (now - bar.ts).total_seconds() > 240:
            self.orb_status = "시세 지연"
            return
        close = bar.close
        sg = 1 if close > o["hh"] else -1 if close < o["ll"] else 0
        n_orb = self._entries("orb")
        if not sg or since > c.orb_window_min or n_orb >= c.orb_max_trades:
            if c.box and not o["broke"]:
                self._box_tick(now, o, bar)
            elif since > c.orb_window_min:
                self.orb_status = "오늘 돌파 진입 마감" + (" · 박스권 종료(범위 이탈)" if c.box and o["broke"] else "")
            elif n_orb >= c.orb_max_trades:
                self.orb_status = "돌파 매매 꺼짐 (개장 쏠림 되돌림만)" if c.orb_max_trades == 0 else f"오늘 돌파 {c.orb_max_trades}회 모두 사용"
                if sg:
                    orb_sig(sg, f"돌파 횟수 소진: {c.orb_max_trades}회")
            else:
                self.orb_status = "돌파 대기" + (" · 박스권 종료(범위 이탈)" if c.box and o["broke"] else "")
            return
        side = c.bull if sg > 0 else c.bear
        if not side:                                 # 하락 쪽 종목이 없으면 상단 돌파만
            self.orb_status = "돌파 대기 (하락 종목 없음)"
            return
        lag = []
        for p, p0 in o["peers"].items():
            if p0 and p in c.orb_peers:
                chg = (self.market.quote(p).last / p0 - 1) * 100
                if sg * chg <= 0:
                    lag.append(f"{p} {chg:+.2f}%")
        if lag:
            self.orb_status = f"{'상단' if sg > 0 else '하단'} 돌파했지만 동조 안 됨: {', '.join(lag)}"
            orb_sig(sg, f"동조 안 됨: {', '.join(lag)}")
            return
        lead_txt, avg = "", None
        if c.orb_lead_min:                           # 주도주가 돌파 방향으로 충분히 움직였나 (약하면 가짜 돌파가 많음)
            ch = [(self.market.quote(p).last / o["peers"][p] - 1) * 100 for p in c.orb_lead_syms if o["peers"].get(p)]
            avg = sg * sum(ch) / len(ch) if ch else None
        if c.orb_lead_min:
            if avg is None or avg < c.orb_lead_min:
                self.orb_status = (f"{'상단' if sg > 0 else '하단'} 돌파했지만 주도주 힘 부족: "
                                   + (f"{'/'.join(c.orb_lead_syms)} 평균 {avg:+.2f}% < {c.orb_lead_min:.1f}%" if avg is not None else "시가 없음"))
                orb_sig(sg, f"주도주 힘 부족: 평균 {avg:+.2f}%" if avg is not None else "주도주 시가 없음", lead=avg)
                return
            lead_txt = f", 주도주 평균 {avg:+.1f}%"
        last = self.market.quote(side).last
        stop_pct = c.orb_stop_pct
        if c.orb_stop_mode == "mid":                 # 범위 중간값까지의 거리(SOXL 기준 %)를 보유 종목에 적용
            mid = (o["hh"] + o["ll"]) / 2
            stop_pct = min(max(abs(close / mid - 1) * 100, 0.5), 6.0)
        d = Decision(action="BUY", symbol=side, confidence=1.0, size_pct=100,
                     stop_loss_pct=stop_pct, take_profit_pct=c.orb_take_pct,
                     reason=f"개장 {c.orb_minutes}분 범위(${o['ll']:.2f}~${o['hh']:.2f}) "
                            f"{'상단' if sg > 0 else '하단'} 돌파, 종가 ${close:.2f}, 동조 종목 같은 방향{lead_txt}")
        self.recent_decisions.append({"time": now.strftime("%H:%M"), "action": "BUY", "symbol": side,
                                      "reason": d.reason})
        self._enter(d, last, trail=c.orb_trail_pct, kind="orb")
        took = bool(self.st.open and self.st.open.kind == "orb")
        self._signal(now, "orb", side, last, stop_pct, c.orb_take_pct, took, "" if took else "주문 안 됨",
                     since=round(since), lead=avg)
        if self.st.open:
            self.orb_status = "보유 중 (돌파)"
            self._ai_review(now)

    # ── 개장 쏠림 되돌림 ────────────────────────────────────
    def _fade_tick(self, now: datetime, sess, since: float) -> bool:
        """개장 open_fade_min 분에 SOXL 이 시가 대비 open_fade_pct% 넘게 쏠려 있으면 반대로 산다
        (빠졌으면 SOXL, 올랐으면 SOXS). 목표 = 시가까지 거리의 open_fade_tgt, 손절 = 쏠림 극단 너머 open_fade_stop%.
        SOXL 가격 기준 거리를 % 로 바꿔 산 종목에 그대로 쓴다(SOXS 는 거의 정확히 반대로 움직임).
        진입 시도는 그 시점 3분 안에 하루 한 번. 진입했으면 True (돌파 매매는 이번 분 건너뜀)."""
        c = self.cfg
        key = sess.key
        if since < c.open_fade_min:
            if since < c.orb_minutes:
                self.orb_status = f"개장 쏠림 확인 대기 ({c.open_fade_min - since:.0f}분 남음)"
            return True
        if self.fade_seen == key or since > c.open_fade_min + 3:
            return False
        if self._entries("fade"):
            self.fade_seen = key
            return False
        end = sess.open + timedelta(minutes=c.open_fade_min)
        rb = [b for b in self.market.bars(c.bull, 60) if sess.open <= b.ts < end]
        if len(rb) < c.open_fade_min * 0.6:
            log.warning("개장 쏠림 확인: 봉 부족 (%d개)", len(rb))
            self.fade_seen = key
            return False
        self.fade_seen = key
        o, p = rb[0].open, rb[-1].close
        mv = (p / o - 1) * 100
        if abs(mv) < c.open_fade_pct:
            self._activity(now, f"개장 {c.open_fade_min}분 {mv:+.1f}% — 쏠림 작음, 되돌림 매매 안 함")
            return False
        sd = 1 if mv < 0 else -1
        ext = min(b.low for b in rb) if sd > 0 else max(b.high for b in rb)
        stp = ext * (1 - c.open_fade_stop / 100) if sd > 0 else ext * (1 + c.open_fade_stop / 100)
        tg = p + (o - p) * c.open_fade_tgt
        stop_pct, take_pct = abs(stp / p - 1) * 100, abs(tg / p - 1) * 100
        side = c.bull if sd > 0 else c.bear
        if not side:
            return False
        last = self.market.quote(side).last
        busy = "보유 중" if self.st.open else f"중단: {self.st.halted}" if self.st.halted else ""
        if busy:
            self._signal(now, "fade", side, last, stop_pct, take_pct, False, busy, c.open_fade_hold, mv10=mv)
            return False
        d = Decision(action="BUY", symbol=side, confidence=1.0, size_pct=100, stop_loss_pct=stop_pct, take_profit_pct=take_pct,
                     reason=f"개장 {c.open_fade_min}분 {c.bull} {mv:+.1f}% 쏠림 → 되돌림 (목표 +{take_pct:.1f}%, "
                            f"손절 -{stop_pct:.1f}%, 최대 {c.open_fade_hold}분)")
        self.recent_decisions.append({"time": now.strftime("%H:%M"), "action": "BUY", "symbol": side, "reason": d.reason})
        self._enter(d, last, trail=0.0, kind="fade")
        took = bool(self.st.open and self.st.open.kind == "fade")
        self._signal(now, "fade", side, last, stop_pct, take_pct, took, "" if took else "주문 안 됨", c.open_fade_hold, mv10=mv)
        if took:
            self.orb_status = "보유 중 (개장 쏠림 되돌림)"
            return True
        return False

    # ── 신호 장부 ───────────────────────────────────────────
    def _signal(self, now: datetime, kind: str, sym: str, ref: float | None, stop_pct: float, take_pct: float,
                taken: bool, why: str = "", hold_min: float = 0, **feat) -> None:
        """산 신호와 걸러서 안 산 신호를 모두 적는다 (web 이 나중에 '샀다면' 결과를 붙인다: autostock/signals.py)."""
        if not sym or not ref:
            return
        k = (kind, sym, bool(taken), why.split(":")[0][:30])
        last = self._sig_seen.get(k)
        if last is not None and (now - last).total_seconds() < 900:
            return
        self._sig_seen[k] = now
        row = {"ts": now.isoformat(), "kind": kind, "symbol": sym, "ref": round(float(ref), 4),
               "stop_pct": round(float(stop_pct), 3), "take_pct": round(float(take_pct), 3), "hold_min": hold_min or None,
               "taken": bool(taken), "why": why,
               **{a: (round(b, 4) if isinstance(b, float) else b) for a, b in feat.items() if b is not None}}
        try:
            os.makedirs(self.cfg.data_dir, exist_ok=True)
            with open(os.path.join(self.cfg.data_dir, f"signals_{self.cfg.mode}.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ── 변동성 필터 자료 ────────────────────────────────────
    def _ranges_path(self) -> str:
        return os.path.join(self.cfg.data_dir, f"day_ranges_{self.cfg.bull}.json")

    def _record_day_range(self, sess, o: dict) -> None:
        """정규장 고가·저가를 직접 기록해 둔다 (일봉 조회가 안 될 때 대신 쓰려고)."""
        if not self.cfg.vol_filter_min:
            return
        try:
            bars = [b for b in self.market.bars(self.cfg.bull, 120) if b.ts >= sess.open]
            if not bars:
                return
            o["dh"] = max([o.get("dh") or 0] + [b.high for b in bars])
            o["dl"] = min([o.get("dl") or 1e18] + [b.low for b in bars])
            o.setdefault("dopen", bars[0].open if bars[0].ts < sess.open + timedelta(minutes=2) else None)
            if not o.get("dopen"):
                return
            try:
                with open(self._ranges_path(), encoding="utf-8") as f:
                    rec = json.load(f)
            except (FileNotFoundError, ValueError):
                rec = {}
            rec[sess.key] = round((o["dh"] - o["dl"]) / o["dopen"] * 100, 3)
            rec = dict(sorted(rec.items())[-15:])
            with open(self._ranges_path(), "w", encoding="utf-8") as f:
                json.dump(rec, f)
        except Exception as e:
            log.debug("변동폭 기록 실패: %s", e)

    def _vol5(self, sess) -> tuple[float | None, str]:
        """오늘 이전 최근 5거래일 평균 하루 변동폭(%). 증권사 일봉 → 직접 기록 순으로 시도, 3일치 미만이면 None."""
        if not self.cfg.vol_filter_min:
            return None, "필터 꺼짐"
        today = sess.open.strftime("%Y%m%d")
        try:
            rows = [r for d, r in self.market.daily_ranges(self.cfg.bull) if d < today][:5]
            if len(rows) >= 3:
                return sum(rows) / len(rows), "증권사 일봉"
            src = f"증권사 일봉 {len(rows)}일뿐"
        except Exception as e:
            log.warning("일봉 조회 실패 — 직접 기록한 변동폭 사용: %s", e)
            src = "일봉 조회 실패"
        try:
            with open(self._ranges_path(), encoding="utf-8") as f:
                rec = json.load(f)
            rows = [v for k, v in sorted(rec.items()) if k < sess.key][-5:]
            if len(rows) >= 3:
                return sum(rows) / len(rows), "봇 기록"
        except (FileNotFoundError, ValueError):
            pass
        return None, src + " · 기록 부족 → 필터 없이 매매"

    # ── 노이즈 영역 돌파 ────────────────────────────────────
    def _noise_tick(self, now: datetime, sess, o: dict, since: float, bar) -> bool:
        """30분마다(개장 후 30, 60, … 분) 노이즈 영역 밖이면 그 방향으로 진입, 영역 안으로 돌아오면 청산.
        기록도 여기서 남긴다. 이번 분에 할 일을 다 했으면 True (돌파·박스권 판단으로 넘어가지 않음)."""
        c, book = self.cfg, self.noise_book
        day = sess.key
        if "O" not in o:
            first = [b for b in self.market.bars(c.bull, 120) if b.ts >= sess.open]
            o["O"] = first[0].open if first and first[0].ts < sess.open + timedelta(minutes=2) else None
            book.record(day, open_=o["O"])
        book.record(day, close=bar.close)
        cp = int(since // c.noise_every) * c.noise_every
        t = self.st.open
        holding = bool(t and t.kind == "noise")
        if t and not holding:
            return False
        fresh = cp >= c.noise_every and since - cp < 1.5 and self._noise_cp != (day, cp)
        if not fresh:
            if holding:
                self.orb_status = f"보유 중 (노이즈) · 다음 확인 개장 후 {cp + c.noise_every}분"
            return holding
        self._noise_cp = (day, cp)
        book.record(day, offset=cp, price=bar.close)
        book.save()
        sigma = book.sigma(day, cp, c.noise_lookback)
        base_o = o.get("O")
        if sigma is None or not base_o:
            o["noise_note"] = (f"노이즈 기록 부족 ({book.count(day, cp)}/{c.noise_lookback}일)" if sigma is None
                               else "오늘 시가 없음")
            return holding
        pc = book.prev_close(day) or base_o
        up, lo = max(base_o, pc) * (1 + sigma), min(base_o, pc) * (1 - sigma)
        px = bar.close
        want = 1 if px > up else -1 if px < lo else 0
        o["noise_note"] = f"노이즈 영역 ${lo:.2f}~${up:.2f} (개장 후 {cp}분, {c.bull} ${px:.2f})"
        o["noise_lvls"] = (lo, up)
        if holding:
            side = 1 if t.symbol == c.bull else -1
            if (side > 0 and px < up) or (side < 0 and px > lo) or (want and want != side):
                self._close(f"노이즈 영역 복귀 ({c.bull} ${px:.2f}, 영역 ${lo:.2f}~${up:.2f})",
                            self.market.quote(t.symbol).last)
            else:
                self.orb_status = f"보유 중 (노이즈) · {o['noise_note']}"
            return True
        if not want or self.st.halted or minutes_to_close(now) < c.no_entry_before_close_min:
            return False
        if c.vol_filter_min and o.get("vol5") is not None and o["vol5"] < c.vol_filter_min:
            return False
        side = c.bull if want > 0 else c.bear
        if not side:
            return False
        d = Decision(action="BUY", symbol=side, confidence=1.0, size_pct=100,
                     stop_loss_pct=c.noise_stop_pct, take_profit_pct=c.orb_take_pct,
                     reason=f"노이즈 영역 {'위' if want > 0 else '아래'}로 이탈: {o['noise_note']}")
        self.recent_decisions.append({"time": now.strftime("%H:%M"), "action": "BUY", "symbol": side, "reason": d.reason})
        self._enter(d, self.market.quote(side).last, trail=0, kind="noise")
        if self.st.open:
            self.orb_status = f"보유 중 (노이즈) · {o['noise_note']}"
            self._ai_review(now)
            return True
        return False

    def _entries(self, kind: str) -> int:
        """이번 세션에 이 종류로 진입한 횟수 (부분 체결로 기록이 나뉘어도 한 번으로 센다)."""
        seen = {h.get("entry_ts") for h in self.st.history if h.get("kind") == kind}
        if self.st.open and self.st.open.kind == kind:
            seen.add(self.st.open.entry_ts)
        return len(seen)

    # ── 항상 매매 (가상매매 실험: 쉬지 않고 사고판다) ───────────
    def _always_tick(self, now: datetime) -> None:
        """포지션이 없으면 바로 산다. 방향은 SOXL 최근 15분 흐름(오르면 SOXL, 내리면 SOXS).
        고정 수량(FIXED_QTY, 기본 100주), 손절 1.5% · 익절 2% · 30분 지나면 정리하고 다시 산다."""
        from . import extbox
        c = self.cfg
        minute = now.replace(second=0, microsecond=0)
        if self._orb_minute == minute:
            return
        self._orb_minute = minute
        if t := self.st.open:
            held = (now - datetime.fromisoformat(t.entry_ts)).total_seconds() / 60
            if t.kind == "always" and c.always_hold_min and held >= c.always_hold_min:
                self._close(f"항상 매매: {c.always_hold_min:.0f}분 보유 후 정리", self.market.quote(t.symbol).last)
            else:
                self.orb_status = f"보유 중 (항상 매매, {held:.0f}분째)"
            return
        if minutes_to_close(now) < c.no_entry_before_close_min:
            self.orb_status = "마감 전 진입 금지"
            return
        if c.always_cooldown_min and self.st.history:
            try:
                last_exit = datetime.fromisoformat(self.st.history[-1].get("exit_ts", ""))
                wait = c.always_cooldown_min - (now - last_exit).total_seconds() / 60
                if wait > 0:
                    self.orb_status = f"항상 매매: 직전 청산 후 쉬는 중 ({wait:.0f}분 남음)"
                    return
            except (ValueError, TypeError):
                pass
        sess = market_hours.current(now)
        try:
            bars = [b for b in self.market.bars(c.bull, 30) if b.ts < minute]
        except Exception:
            bars = []
        if (not bars or (now - bars[-1].ts).total_seconds() > 600) and sess and sess.name in ("pre", "post"):
            try:
                bars = [b for b in extbox.yahoo_1m(c.bull) if b.ts < minute][-30:]
            except Exception as e:
                log.info("야후 1분봉 실패: %s", e)
        mom = (bars[-1].close / bars[-16].close - 1) * 100 if len(bars) >= 16 else 0.0
        side = c.bull if mom >= 0 or not c.bear else c.bear
        why = f"{c.bull} 최근 15분 {mom:+.2f}%"
        if c.news_pick and sess and sess.name in ("day", "pre") and c.bear:
            from .news import NewsBook
            if self._news is None:
                self._news = NewsBook(os.path.join(c.data_dir, "news_picks.jsonl"))
            np_ = self._news.get(market_hours.session_key(now), c)
            if np_["pick"] in (c.bull, c.bear):
                side, why = np_["pick"], f"뉴스 판단 {np_['pick']} (세기 {np_['strength']:.2f}): {np_['reason'][:60]}"
        try:
            price = self.market.quote(side).last
        except Exception as e:
            self.orb_status = f"항상 매매: {side} 시세 없음 ({e})"
            return
        hold = f"{c.always_hold_min:.0f}분 뒤 정리" if c.always_hold_min else "세션 마감까지 보유"
        d = Decision(action="BUY", symbol=side, confidence=1.0, size_pct=100, stop_loss_pct=c.always_stop_pct,
                     take_profit_pct=c.always_take_pct,
                     reason=f"항상 매매: {why} → {side} (손절 {c.always_stop_pct:g}% · 익절 {c.always_take_pct:g}% · {hold})")
        self.recent_decisions.append({"time": now.strftime("%H:%M"), "action": "BUY", "symbol": side, "reason": d.reason})
        self._enter(d, price, trail=0, kind="always", qty=c.fixed_qty or None)
        self.orb_status = "보유 중 (항상 매매)" if self.st.open else "항상 매매: 매수 실패"

    # ── 시간외 고정 박스 전략 (프리·애프터·주간거래) ───────────
    def _extbox_tick(self, now: datetime) -> None:
        """결과 페이지 '시간외' 탭과 같은 규칙: 위·아래 경계에 2번 이상 닿은 고정 박스에서 SOXL 이 아래 20% 면 SOXL,
        위 20% 면 SOXS 를 산다. 목표는 반대쪽 80% 지점, 손절은 경계 밖 폭의 10%. 같은 박스·같은 위치는 한 번만."""
        from . import extbox
        c = self.cfg
        minute = now.replace(second=0, microsecond=0)
        if self._orb_minute == minute:
            return
        self._orb_minute = minute
        if self.st.open:
            self.orb_status = "보유 중 (시간외 박스)"
            return
        if self.st.halted:
            self.orb_status = f"종료 ({self.st.halted})"
            return
        if minutes_to_close(now) < c.no_entry_before_close_min:
            self.orb_status = "마감 전 진입 금지"
            return
        sess = market_hours.current(now)
        stale = extbox.STALE_MIN.get(sess.name if sess else "", 5)

        def box_of(sym):
            """한국투자증권 최근 1분봉 + (부족하면) 야후 2일치 1분봉으로, 이전 시간대 시세까지 이어서 박스를 찾는다.
            그래서 장외 거래를 켜거나 시간대가 바뀌어도 박스를 새로 만들 때까지 기다리지 않는다."""
            kis = [b for b in self.market.bars(sym, 120) if b.ts < minute]
            bars = kis
            if sess and sess.name in ("pre", "post", "day"):    # 야후에는 주간거래가 없지만 바로 앞 애프터 시세가 있다
                try:
                    old = [b for b in extbox.yahoo_1m(sym) if b.ts < (kis[0].ts if kis else minute)]
                    bars = old[-240:] + kis
                except Exception as e:
                    log.info("야후 1분봉 실패 %s: %s", sym, e)
            if not bars or (now - bars[-1].ts).total_seconds() > stale * 60:
                return None, None
            rows = [[b.ts.timestamp(), b.open, b.high, b.low, b.close] for b in bars]
            return extbox.find_boxes(rows, 1, gap=extbox.SPAN_GAP)[1]["box"], bars[-1].close
        bx, last = box_of(c.bull)
        if not bx:
            self.orb_status = "시간외 박스 없음 (경계에 2번씩 닿는 옆걸음 구간을 찾는 중)" if last else "시간외 시세 없음/지연"
            return
        hi, lo = bx["hi"], bx["lo"]
        z = extbox.zone(last, hi, lo)
        key = (bx["start"], z)
        if z not in ("top", "bottom") or key in self._extbox_used:
            self.orb_status = f"시간외 박스 ${lo:.2f}~${hi:.2f} · {extbox.ZLABEL[z]} · 대기"
            return
        if z == "bottom":
            side, lv, px = c.bull, extbox.box_levels(hi, lo), last
        else:
            if not c.bear:
                return
            sb, spx = box_of(c.bear)
            if sb:
                side, lv, px = c.bear, extbox.box_levels(sb["hi"], sb["lo"]), spx
            else:                                     # SOXS 박스가 없으면 SOXL 박스를 뒤집어 비율로
                w = hi - lo
                side, px = c.bear, spx or self.market.quote(c.bear).last
                tp, sp = (last - (hi - extbox.BOX_TARGET * w)) / last, ((hi + extbox.BOX_STOP * w) - last) / last
                lv = {"target": px * (1 + tp), "stop": px * (1 - sp)}
        self._extbox_used.add(key)
        price = self.market.quote(side).last
        take = (lv["target"] / price - 1) * 100
        stop = (1 - lv["stop"] / price) * 100
        if take <= 2 * c.fee_pct + 0.2:
            self.orb_status = f"시간외 박스가 좁아 목표 {take:.2f}% 가 수수료보다 작음 — 건너뜀"
            return
        d = Decision(action="BUY", symbol=side, confidence=1.0, size_pct=100,
                     stop_loss_pct=min(max(stop, 0.3), 6.0), take_profit_pct=take,
                     reason=f"시간외 박스(${lo:.2f}~${hi:.2f}, {c.bull}) {'아래' if z == 'bottom' else '위'} 구간 → {side} · "
                            f"목표 ${lv['target']:.2f} · 손절 ${lv['stop']:.2f}")
        self.recent_decisions.append({"time": now.strftime("%H:%M"), "action": "BUY", "symbol": side, "reason": d.reason})
        self._enter(d, price, trail=0, kind="extbox")
        self.orb_status = "보유 중 (시간외 박스)" if self.st.open else self.orb_status

    def _gap(self, sess, open_px: float) -> float | None:
        """개장 갭 % (전 거래일 정규장 종가 대비). 노이즈 기록이나 일봉에서 전일 종가를 찾고, 없으면 None."""
        try:
            from .noise import NoiseBook
            pc = NoiseBook(os.path.join(self.cfg.data_dir, f"noise_{self.cfg.bull}.json")).prev_close(sess.key)
            if not pc:
                pc = self.market.quote(self.cfg.bull).prev_close or None
            return (open_px / pc - 1) * 100 if pc else None
        except Exception as e:
            log.info("개장 갭 계산 실패: %s", e)
            return None

    def _box_off(self, o: dict) -> str:
        """오늘 박스권 매매를 더 하지 않는 이유 (할 수 있으면 빈 문자열)."""
        c = self.cfg
        w, mid = o["hh"] - o["ll"], (o["hh"] + o["ll"]) / 2
        if o.get("broke"):
            return "범위를 벗어나 오늘 박스권 끝"
        if w / mid * 100 < c.box_min_width:
            return f"범위 폭 {w / mid * 100:.1f}% < {c.box_min_width}%"
        if c.vol_filter_min and o.get("vol5") is not None and o["vol5"] < c.vol_filter_min:
            return f"변동성 필터로 오늘 쉼 (5일 평균 {o['vol5']:.1f}%)"
        if c.box_max and self._entries("box") >= c.box_max:
            return f"오늘 박스권 {c.box_max}회 모두 사용"
        return ""

    def _box_tick(self, now: datetime, o: dict, bar) -> None:
        """범위를 아직 벗어나지 않았을 때, 아래 경계 근처에서 반등하면 상승 종목, 위 경계 근처에서 꺾이면 하락 종목.
        익절은 반대 경계 쪽, 손절은 경계 바깥. 범위가 좁은 날은 수수료에 먹히므로 하지 않는다."""
        c = self.cfg
        hh, ll = o["hh"], o["ll"]
        w, mid = hh - ll, (hh + ll) / 2
        width = w / mid * 100
        if width < c.box_min_width:
            self.orb_status = f"돌파 대기 · 범위 폭 {width:.1f}% < {c.box_min_width}% 라 박스권 안 함"
            return
        if c.box_max and self._entries("box") >= c.box_max:
            self.orb_status = f"돌파 대기 · 박스권 {c.box_max}회 모두 사용"
            return
        if minutes_to_close(now) < c.no_entry_before_close_min:
            self.orb_status = "장 마감 전 진입 금지"
            return
        side = None
        if bar.low <= ll + c.box_zone * w and bar.close > bar.open and bar.close < mid:
            side, stop_lvl, take_lvl = c.bull, ll - c.box_stop * w, ll + c.box_target * w
        elif c.bear and bar.high >= hh - c.box_zone * w and bar.close < bar.open and bar.close > mid:
            side, stop_lvl, take_lvl = c.bear, hh + c.box_stop * w, hh - c.box_target * w
        if not side:
            self.orb_status = f"돌파 대기 · 박스권 경계 대기 (아래 ${ll + c.box_zone * w:.2f} 이하 / 위 ${hh - c.box_zone * w:.2f} 이상)"
            return
        sg = 1 if side == c.bull else -1
        ref = bar.close
        b_stop = min(max(abs(stop_lvl / ref - 1) * 100, 0.3), 6.0)
        b_take = abs(take_lvl / ref - 1) * 100
        def box_sig(why, taken=False):
            try:
                self._signal(now, "box", side, self.market.quote(side).last, b_stop, b_take, taken, why, width=width)
            except Exception:
                pass
        if c.box_peer_max:                           # 시장 전체가 반대로 가는 날의 역추세 매수를 피한다
            against = []
            for p, p0 in o["peers"].items():
                if p0 and p in c.orb_peers:
                    chg = (self.market.quote(p).last / p0 - 1) * 100
                    if sg * chg < -c.box_peer_max:
                        against.append(f"{p} {chg:+.2f}%")
            if against:
                self.orb_status = f"돌파 대기 · 박스권 {side} 신호지만 동조 종목이 반대로 움직임: {', '.join(against)}"
                box_sig(f"동조 종목 반대: {', '.join(against)}")
                return
        if c.box_gap_max and o.get("gap") is not None and sg * o["gap"] < -c.box_gap_max:
            self.orb_status = f"돌파 대기 · 박스권 {side} 신호지만 개장 갭 {o['gap']:+.1f}% 와 반대 방향"
            box_sig(f"갭 반대: {o['gap']:+.1f}%")
            return
        d = Decision(action="BUY", symbol=side, confidence=1.0, size_pct=100,
                     stop_loss_pct=b_stop,
                     take_profit_pct=b_take,
                     reason=f"박스권 {'아래' if side == c.bull else '위'} 경계 ${ll if side == c.bull else hh:.2f} 근처에서 "
                            f"{'반등' if side == c.bull else '반락'} (봉 ${bar.open:.2f}→${bar.close:.2f}), "
                            f"목표 ${take_lvl:.2f} · 손절 ${stop_lvl:.2f} ({c.bull} 기준)")
        self.recent_decisions.append({"time": now.strftime("%H:%M"), "action": "BUY", "symbol": side, "reason": d.reason})
        self._enter(d, self.market.quote(side).last, trail=0, kind="box")
        took = bool(self.st.open and self.st.open.kind == "box")
        box_sig("" if took else "주문 안 됨", took)
        if self.st.open:
            self.orb_status = "보유 중 (박스권)"

    def _ai_review(self, now: datetime) -> None:
        """규칙이 방금 들어간 진입을 Claude 가 검토한다. 주문에는 반영하지 않고 기록만 한다
        (Claude 의 판단이 실제로 도움이 되는지 쌓인 기록으로 확인한 뒤에 반영하기 위해)."""
        try:
            snap = self.snapshot(now)
            snap["trigger"] = "orb_entry_review"
            d = self.brain.decide(snap)
        except Exception as e:
            log.warning("AI 검토 실패: %s", e)
            return
        agree = d.action != "SELL"
        log.info("AI 검토: %s — %s", "동의" if agree else "반대", d.reason)
        self._journal("decision", **{**d.model_dump(), "action": "AGREE" if agree else "DISAGREE", "review": True})

    # ── 루프 ────────────────────────────────────────────────
    # ── 활동 기록: 1분마다 무엇을 보고 있는지 한 줄 ─────────
    def _activity(self, now: datetime, msg: str, **data) -> None:
        try:
            os.makedirs(self.cfg.data_dir, exist_ok=True)
            with open(self.act_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": now.isoformat(), "msg": msg, **data}, ensure_ascii=False) + "\n")
            if os.path.getsize(self.act_path) > 3_000_000:          # 약 2주치 넘으면 앞쪽 절반을 버린다
                with open(self.act_path, encoding="utf-8") as f:
                    lines = f.readlines()
                with open(self.act_path, "w", encoding="utf-8") as f:
                    f.writelines(lines[len(lines) // 2:])
        except OSError:
            pass

    def _note_minute(self, now: datetime) -> None:
        m = now.replace(second=0, microsecond=0)
        if self._act_min == m:
            return
        self._act_min = m
        c, st = self.cfg, self.st
        sess = market_hours.current(now)
        label = market_hours.LABEL.get(sess.name, "") if sess else ""
        strat = self._strategy(now)
        sname = {"orb": "개장 범위 돌파", "box": "시간외 고정 박스", "always": "항상 매매"}.get(strat, "Claude 판단")
        pnl = f"세션 실현 {self._krw(st.realized_usd)}"
        if t := st.open:
            last = self._last_price or t.entry_price
            chg = (last / t.entry_price - 1) * 100
            msg = (f"보유 {t.symbol} {t.qty}주 @ ${t.entry_price:.2f} → ${last:.2f} ({chg:+.2f}%, 평가 "
                   f"{self._krw(self.risk.unrealized(t, last))}) · 손절 ${t.entry_price * (1 - t.stop_pct / 100):.2f}"
                   f" / 익절 ${t.entry_price * (1 + t.take_pct / 100):.2f}")
        else:
            try:
                px = f"{c.bull} ${self.market.quote(c.bull).last:.2f}"
            except Exception:
                px = f"{c.bull} 시세 없음"
            if st.halted:
                msg = f"세션 종료: {st.halted} · {px}"
            elif strat == "orb":
                o = self.orb.get(sess.key) if sess else None
                rng = f" · 범위 ${o['ll']:.2f}~${o['hh']:.2f}" if o else ""
                if o and o.get("noise_note") and c.noise:
                    rng += f" · {o['noise_note']}"
                msg = f"{self.orb_status or '대기'}{rng} · {px}"
            else:
                last = self.recent_decisions[-1] if self.recent_decisions else None
                nxt = ""
                if self.last_decision_at:
                    left = c.decision_interval_sec - (now - self.last_decision_at).total_seconds()
                    nxt = f" · 다음 판단 {max(left, 0):.0f}초 후"
                prev = (f" · 직전 판단 {last['time']} {last['action']} {last['symbol']}"
                        + (f" (거부: {last['rejected']})" if last.get("rejected") else "")) if last else ""
                msg = f"현금 대기 · {px}{nxt}{prev}"
        self._activity(now, msg, session=label, strategy=sname, pnl=pnl)

    def tick(self) -> None:
        now = self.clock()
        try:
            self._tick(now)
        finally:
            self._note_minute(now)

    def _tick(self, now: datetime) -> None:
        if self.st.roll(market_hours.session_key(now)):
            log.info("새 거래일 %s 시작 — 목표 %s / 손실한도 %s", self.st.date,
                     self._krw(self.cfg.target_usd), self._krw(-self.cfg.max_loss_usd))
            self.recent_decisions.clear()
            self.st.save(self.state_path)

        watch = self.cfg.bull
        last = None
        if t := self.st.open:                        # 1) 보유 포지션 보호가 항상 먼저
            watch = t.symbol
            last = self._last_price = self.market.quote(t.symbol).last
            if t.add_qty and last >= t.add_at:
                self._scale_in(t, last)
            if last > t.peak_price:
                t.peak_price = last
                self.st.save(self.state_path)
            held = (now - datetime.fromisoformat(t.entry_ts)).total_seconds() / 60
            if t.kind == "fade" and held >= self.cfg.open_fade_hold:
                if self._close(f"개장 되돌림: {self.cfg.open_fade_hold}분 보유 후 정리", last):
                    self.st.save(self.state_path)
                return
            if why := self.risk.exit_reason(self.st, now, last):
                if self._close(why, last) and not self.st.halted:
                    self.last_decision_at = None     # 코드가 청산했으면 바로 다음 틱에 AI 에게 다음 수를 묻는다
                    self.trigger = "after_exit"
                return
        if self.st.halted in ("주문 테스트 실패", "주문 테스트 3회 실패"):   # 예전 버전이 남긴 중단 → 재시도 허용
            self.st.halted, self.st.test_last_ts = "", ""
        if (self.st.halted == "계좌 요건 미충족으로 주문 거절"
                and self.st.test_symbol != (self.cfg.order_test_symbol or self.cfg.bull)):
            self.st.halted, self.st.test_last_ts = "", ""       # 테스트 종목이 바뀌었으면 다시 확인
        if self.st.halted and not self.st.open:
            return
        if not self.preflight(now):
            return
        if self._strategy(now) == "orb":
            self._orb_tick(now)
            return
        if self._strategy(now) == "box":
            self._extbox_tick(now)
            return
        if self._strategy(now) == "always":
            self._always_tick(now)
            return
        since = None if self.last_decision_at is None else (now - self.last_decision_at).total_seconds()
        due = since is None or since >= self.cfg.decision_interval_sec
        if not due and since >= 45 and (ref := self.ref_prices.get(watch)):
            if last is None:
                last = self.market.quote(watch).last
            if abs(last / ref - 1) * 100 >= self.cfg.surge_pct:
                due, self.trigger = True, "price_move"
        if due:                                      # 2) 주기가 됐거나 가격이 급변했으면 AI에게 묻기
            self.last_decision_at = now
            try:
                self._ask_ai(now)
            finally:
                self.trigger = "scheduled"

    def bootstrap(self) -> None:
        if self.noise_book is not None:
            today = market_hours.now_et().strftime("%Y-%m-%d")
            if self.noise_book.count(today, self.cfg.noise_every) < self.cfg.noise_lookback:
                self.noise_book.bootstrap_yahoo(self.cfg.bull, self.cfg.noise_every)

    def _check_overrides(self, now: datetime) -> None:
        """결과 페이지에서 '장외 거래'를 켜고 끄면 재시작 없이 거래 세션을 바꾼다.
        보유 중인데 그 세션이 꺼지면 포지션이 정리될 때까지 미룬다(관리 안 되는 포지션 방지)."""
        try:
            mt = os.path.getmtime(config.overrides_path(self.cfg.data_dir))
        except OSError:
            return
        if mt == self._ov_mt:
            return
        try:
            new = config.load(self.cfg.mode)
        except Exception as e:
            log.warning("설정 다시 읽기 실패: %s", e)
            return
        if (new.sessions, new.ext_strategy) == (self.cfg.sessions, self.cfg.ext_strategy):
            self._ov_mt = mt
            return
        sess = market_hours.current(now)
        if self.st.open and sess and sess.name not in new.sessions:
            return
        self._ov_mt = mt
        self.cfg = dataclasses.replace(self.cfg, sessions=new.sessions, ext_strategy=new.ext_strategy)
        market_hours.ENABLED = self.cfg.sessions
        log.info("결과 페이지 설정 반영: 거래 세션 %s · 정규장 밖 전략 %s", ",".join(self.cfg.sessions),
                 self.cfg.ext_strategy or "-")
        self._activity(now, "장외 거래 " + ("켜짐" if any(x != "regular" for x in self.cfg.sessions) else "꺼짐")
                       + f" (세션 {','.join(self.cfg.sessions)})")

    def run(self, max_minutes: float = 0, exit_when_closed: bool = False) -> str:
        """exit_when_closed: 장이 끝났거나 개장이 2시간 넘게 남았으면 "closed"를 반환하고 끝낸다.
        max_minutes: 실행 시간이 이만큼 지나면 "handoff"를 반환한다(다음 실행이 이어받음).
        둘 다 GitHub Actions처럼 실행 시간이 제한된 환경을 위한 것."""
        self.reconcile()
        self.bootstrap()
        started = time.monotonic()
        was_open = None
        errors = 0
        while True:
            now = self.clock()
            if max_minutes and (time.monotonic() - started) / 60 >= max_minutes:
                return "handoff"
            self._check_overrides(now)
            if not is_open(now):
                if exit_when_closed and (not market_hours.trading_day(now.date()) or now.time() >= market_hours.close_time(now.date())
                                         or minutes_since_open(now) < -120):
                    log.info("장 종료(또는 개장까지 2시간 이상) — 실행 종료")
                    return "closed"
                if was_open is not False:
                    nxt = market_hours.next_open(now)
                    log.info("장 시간이 아님 (ET %s). 다음 개장: 한국시간 %s", now.strftime("%a %H:%M"),
                             nxt.astimezone(market_hours.KST).strftime("%m-%d %H:%M") if nxt else "?")
                    was_open = False
                if self._closed_note is None or (now - self._closed_note).total_seconds() >= 600:
                    self._closed_note = now
                    nxt = market_hours.next_open(now)
                    self._activity(now, "장 닫힘 · 다음 개장 " + (nxt.astimezone(market_hours.KST).strftime("%m-%d %H:%M")
                                                            if nxt else "?"))
                self._beat(now, "closed")
                self.sleep(30)
                continue
            if was_open is not True:
                log.info("장 진행 중 (%s 세션) — 매매 루프 시작", market_hours.current(now).name)
                was_open = True
            try:
                self.tick()
                errors = 0
                self._beat(now, "halted" if self.st.halted and not self.st.open else "running")
            except Exception:                        # 시세/주문 오류로 루프가 죽으면 포지션이 방치된다
                errors += 1
                log.exception("틱 처리 오류 (%d회 연속)", errors)
                import traceback as _tb
                self._activity(now, "오류: " + _tb.format_exc(limit=1).strip().splitlines()[-1][:200])
                if errors in (1, 30) or errors % 180 == 0:      # 결과 페이지에서 원인을 볼 수 있게 가끔 기록
                    import traceback
                    self._journal("error", detail=traceback.format_exc(limit=1).strip().splitlines()[-1][:300])
                self._beat(now, "error")
                if errors >= 30:
                    log.critical("오류가 계속됨 — 계좌를 직접 확인하세요. 보유: %s", self.st.open)
            self.sleep(self.cfg.hold_tick_sec if self.st.open else self.cfg.tick_sec)
