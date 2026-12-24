"""환경변수(.env) 기반 설정."""
from __future__ import annotations

import dataclasses
import json
import os
from dataclasses import dataclass

from dotenv import load_dotenv


# 모드별 덮어쓰기: PAPER__CAPITAL_KRW 처럼 접두어를 붙인 값이 있으면 그 모드에서는 그것을 쓴다.
PREFIX = {"paper": "PAPER__", "kis-demo": "DEMO__", "live": "LIVE__"}
_prefix = ""


def _raw(name: str) -> str:
    return (os.getenv(_prefix + name) or os.getenv(name) or "").strip() if _prefix else (os.getenv(name) or "").strip()


def _f(name: str, default: float) -> float:
    return float(_raw(name) or default)


def _i(name: str, default: int) -> int:
    return int(_raw(name) or default)


def _s(name: str, default: str = "") -> str:
    return _raw(name) or default


@dataclass(frozen=True)
class KisCreds:
    env: str                 # demo | real
    app_key: str = ""
    app_secret: str = ""
    account_no: str = ""
    account_product: str = "01"

    @property
    def ok(self) -> bool:
        return bool(self.app_key and self.app_secret)


@dataclass(frozen=True)
class Settings:
    mode: str = "paper"                 # paper | kis-demo | live (이 프로세스가 돌리는 모드)
    modes: tuple[str, ...] = ("paper",)  # .env 의 MODE 에 쉼표로 적은 전체 목록 (동시 실행)
    live_confirm: str = ""

    model: str = "claude-opus-5-5"
    effort: str = "medium"
    decision_interval_sec: int = 180

    kis_real: KisCreds = KisCreds("real")
    kis_demo: KisCreds = KisCreds("demo")

    capital_krw: float = 1_000_000
    daily_target_krw: float = 100_000
    daily_max_loss_krw: float = 50_000
    usdkrw: float = 1400.0

    max_stop_loss_pct: float = 2.0
    default_take_profit_pct: float = 3.0
    take_profit_max_pct: float = 10.0   # AI 익절폭 상한 (스캘핑은 작게)
    max_hold_min: float = 0             # 이 시간 넘게 들고 있는데 수수료 이상 못 벌었으면 청산 (0=끔)
    max_trades_per_day: int = 8
    max_consecutive_losses: int = 3
    cooldown_after_loss_min: int = 10
    min_confidence: float = 0.6
    no_entry_after_open_min: int = 5
    no_entry_before_close_min: int = 20
    flatten_before_close_min: int = 5
    fee_pct: float = 0.25
    tick_sec: int = 10
    hold_tick_sec: float = 3            # 보유 중에는 더 자주 가격을 본다 (급락 때 손절이 늦게 걸리지 않게)
    trail_atr_mult: float = 2.5         # 추적 손절 폭 = 1분 ATR × 이 값 (아래 범위로 제한)
    trail_min_pct: float = 0.6
    surge_pct: float = 1.0              # 직전 판단 이후 이만큼 움직이면 주기와 무관하게 AI 를 다시 부른다

    # 판단 참고용 주변 종목(매매하지 않음). 앞의 context_bars 개는 분봉 추세까지 본다.
    context: tuple[str, ...] = ("NVDA", "SOXX", "AMD", "AVGO", "TSM", "MU", "QQQ")
    context_bars: int = 2
    strategy: str = "ai"                # ai(매 판단을 Claude) | orb(개장 범위 돌파 규칙 + Claude 검토 의견)
    ext_strategy: str = ""              # 정규장 밖 세션의 전략 (비우면 strategy 와 같음)
    orb_minutes: int = 20               # 개장 후 이 시간 동안의 고가·저가가 범위
    orb_window_min: int = 120           # 개장 후 이 시간까지만 신규 진입
    orb_max_trades: int = 2
    orb_stop_pct: float = 1.5
    orb_take_pct: float = 10.0
    orb_trail_pct: float = 3.0
    orb_peers: tuple[str, ...] = ("NVDA", "SOXX")   # 돌파 방향으로 같이 움직여야 하는 종목
    discover_buy_now: str = ""          # 값을 바꿔 넣으면 다음 거래 시간에 최근 추천 1개를 바로 삼 (한 값당 한 번)
    discover_live_per_krw: float = 0.0  # AI 발굴 실계좌 종목당 금액(원). 0이면 예산의 25%
    discover_live_max: int = 0          # AI 발굴 실계좌 최대 종목 수. 0이면 예산 ÷ 종목당 금액
    discover_live_adopt: str = ""       # 계좌에 이미 있는 종목 중 AI 장부가 넘겨받아 손절·추적 매도할 종목 (쉼표로)
    liquidate: str = ""                 # 실계좌에 있으면 정규장에 전부 팔 종목 (쉼표로). liquidate_id 마다 한 번
    liquidate_id: str = ""
    discover_kr_live: bool = False      # 국내 주식 AI 실매매 (예산 = 계좌 원화 주문가능금액 전부) — autostock/discover_kr.py
    discover_kr_max: int = 0            # 국내 동시 보유 최대 종목 수 (0=5)
    discover_live_all_cash: bool = False   # True: AI 예산 = 계좌에서 지금 주문 가능한 돈 전부 (매수 직전 증권사에 확인)
    core_frac: float = 0.0              # 핵심 ETF 전략(autostock/core.py: QQQ 50/200일선 골든크로스 + 변동성 맞춤 QQQ~TQQQ, 남는 몫·하락 추세면 AI 가 씀)에 줄 비율. 0=끔
    discover_live_krw: float = 0.0      # AI 발굴 실계좌 예산(원). 0=끔 (autostock/discover.py)
    engine_off: bool = False            # True 면 이 모드의 SOXL/SOXS 매매 엔진을 돌리지 않음 (보유 중이면 청산만 관리)
    start_krw: float = 0.0              # 실계좌에 넣은 돈(원). 있으면 '입금 대비 손익'을 보여줌
    regular_only: bool = False          # True 면 정규장만 (페이지의 시간외 켜기를 무시)
    recent_size_n: int = 0              # 최근 n 번 거래 승률로 금액 조절 (<40% 25%, 40~55% 절반, 55%↑ 전액). 0=끔 (research/probsize.py)
    open_fade: bool = False             # 개장 쏠림 되돌림: 개장 N분에 시가 대비 큰 쏠림이면 반대로 (research/openrev.py)
    open_fade_min: int = 10
    open_fade_pct: float = 4.0          # 이만큼 넘게 쏠렸을 때만
    open_fade_tgt: float = 0.5          # 목표 = 시가까지 거리의 이 비율 되돌림
    open_fade_stop: float = 2.0         # 손절 = 쏠림 극단 너머 이 %
    open_fade_hold: int = 120           # 최대 보유 시간(분)
    orb_lead_min: float = 0.0           # 돌파 때 주도주(엔비디아·브로드컴·AMD) 시가 대비 평균이 돌파 방향으로 이 % 이상이어야 (0=끔, research/constfilter.py)
    orb_lead_syms: tuple[str, ...] = ("NVDA", "AVGO", "AMD")
    orb_stop_mode: str = "pct"          # pct(orb_stop_pct) | mid(개장 범위 중간값 — 진입가 대비 %로 바꿔 보유 종목에 적용)
    vol_filter_min: float = 0.0         # 최근 5일 평균 하루 변동폭(%)이 이보다 작으면 그날 정규장 매매 안 함 (0=끔)
    risk_per_trade_pct: float = 0.0     # 손절까지 가면 잃는 돈이 자본의 이 % 가 되도록 수량을 줄임 (0=끔, 전액 매수)
    noise: bool = False                 # 노이즈 영역 돌파 (30분마다, 지난 14일 같은 시점 평균 움직임 밖이면 추세로 봄)
    noise_lookback: int = 14
    noise_every: int = 30
    noise_stop_pct: float = 6.0         # 30분 확인 사이의 안전 손절
    box: bool = False                   # 범위를 아직 벗어나지 않았으면 경계 근처에서 반대로 매매(박스권)
    box_zone: float = 0.2               # 경계에서 범위 폭의 이 비율 안쪽까지 오면 후보
    box_target: float = 0.8             # 반대 경계 쪽으로 범위 폭의 이 비율 지점에서 익절
    box_stop: float = 0.1               # 경계 바깥으로 범위 폭의 이 비율만큼 벗어나면 손절
    box_max: int = 1                    # 세션당 박스권 거래 수
    box_min_width: float = 5.0          # 범위 폭(%)이 이보다 좁은 날은 박스권 매매 안 함(수수료에 먹힘)
    news_pick: bool = False             # 가상매매 실험: 시간외 '항상 매매' 방향을 뉴스 판단(SOXL/SOXS)으로
    scale_in_frac: float = 1.0          # 돌파 진입 때 처음 살 비율 (1=한 번에). 0.5 면 절반 사고
    scale_in_add_pct: float = 1.0       # 보유 종목이 진입가 대비 이 % 오르면 나머지를 산다
    always_hold_min: float = 30.0       # '항상 매매' 보유 시간 상한(분). 0 이면 손절·익절·세션 마감까지 보유
    always_stop_pct: float = 1.5
    always_take_pct: float = 2.0
    always_cooldown_min: float = 0.0    # 청산 뒤 다시 사기까지 쉬는 시간(분)
    fixed_qty: int = 0                  # >0: '항상 매매(always)' 전략이 사는 고정 수량 (가상매매용)
    box_peer_max: float = 0.0           # >0: 동조 종목(엔비디아·SOXX)이 개장가 대비 반대로 이 % 넘게 움직였으면 박스권 진입 안 함
    box_gap_max: float = 0.0            # >0: 개장 갭이 반대 방향으로 이 % 넘으면 그 방향 박스권 진입 안 함 (갭 하락 날 SOXL 반등 매수 등)
    order_test_symbol: str = ""         # 주문 테스트에 쓸 종목 (비우면 매매 종목)
    order_test_sell: bool = True        # False 면 주문 테스트에서 1주를 사기만 하고 포지션으로 넘긴다
    style: str = "normal"               # normal | aggressive(분 단위 초단타)
    sessions: tuple[str, ...] = ("regular",)   # regular(정규장), pre(프리마켓), day(한국 낮 주간거래)
    bull: str = "SOXL"
    bear: str = "SOXS"
    data_dir: str = "data"

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(s for s in (self.bull, self.bear) if s)

    @property
    def capital_usd(self) -> float:
        return self.capital_krw / self.usdkrw

    @property
    def target_usd(self) -> float:
        return self.daily_target_krw / self.usdkrw

    @property
    def max_loss_usd(self) -> float:
        return self.daily_max_loss_krw / self.usdkrw


def _creds(env: str) -> KisCreds:
    """KIS_REAL_* / KIS_DEMO_* 를 읽는다. 예전 방식(KIS_APP_KEY + KIS_ENV)도 받아준다."""
    p = f"KIS_{env.upper()}_"
    if not _s(p + "APP_KEY") and _s("KIS_APP_KEY") and _s("KIS_ENV", "demo") == env:
        p = "KIS_"
    return KisCreds(env, _s(p + "APP_KEY"), _s(p + "APP_SECRET"), _s(p + "ACCOUNT_NO"),
                    _s(p + "ACCOUNT_PRODUCT", "01"))


def load(mode: str | None = None) -> Settings:
    """mode 를 주면 그 모드의 덮어쓰기(PAPER__/DEMO__/LIVE__)를 적용한 설정을 돌려준다."""
    global _prefix
    load_dotenv()
    _prefix = ""
    modes = tuple(m.strip() for m in _s("MODE", "paper").split(",") if m.strip()) or ("paper",)
    mode = mode or modes[0]
    _prefix = PREFIX.get(mode, "")
    try:
        return apply_overrides(_build(mode, modes))
    finally:
        _prefix = ""


EXT_SESSIONS = ("pre", "post", "day")


def overrides_path(data_dir: str) -> str:
    return os.path.join(data_dir, "overrides.json")


def read_overrides(data_dir: str) -> dict:
    """결과 페이지에서 켜고 끄는 값 (모드별). 저장소 설정(deploy/settings) 위에 덮어쓴다."""
    try:
        with open(overrides_path(data_dir), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def write_override(data_dir: str, mode: str, key: str, value) -> None:
    ov = read_overrides(data_dir)
    ov.setdefault(mode, {})[key] = value
    os.makedirs(data_dir, exist_ok=True)
    tmp = overrides_path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(ov, f)
    os.replace(tmp, overrides_path(data_dir))


def apply_overrides(s: "Settings") -> "Settings":
    """ext_trading=True 면 프리·애프터·주간거래도 매매(정규장 밖 전략이 없으면 시간외 고정 박스), False 면 정규장만."""
    if s.regular_only:                                  # 설정으로 정규장 고정: 시간외 켜기 무시
        return dataclasses.replace(s, sessions=("regular",))
    ext = read_overrides(s.data_dir).get(s.mode, {}).get("ext_trading")
    if ext is True:
        sess = tuple(dict.fromkeys(("regular",) + tuple(s.sessions) + EXT_SESSIONS))
        return dataclasses.replace(s, sessions=sess, ext_strategy=s.ext_strategy or "box")
    if ext is False:
        return dataclasses.replace(s, sessions=tuple(x for x in s.sessions if x not in EXT_SESSIONS) or ("regular",))
    return s


def _build(mode: str, modes: tuple[str, ...]) -> Settings:
    return Settings(
        mode=mode,
        modes=modes,
        style=_s("STYLE", "normal"),
        order_test_symbol=_s("ORDER_TEST_SYMBOL").upper(),
        strategy=_s("STRATEGY", "ai").lower(),
        ext_strategy=_s("EXT_STRATEGY").lower(),
        orb_minutes=_i("ORB_MINUTES", 20),
        orb_window_min=_i("ORB_WINDOW_MIN", 120),
        orb_max_trades=_i("ORB_MAX_TRADES", 2),
        orb_stop_pct=_f("ORB_STOP_PCT", 1.5),
        orb_take_pct=_f("ORB_TAKE_PCT", 10.0),
        orb_trail_pct=_f("ORB_TRAIL_PCT", 3.0),
        orb_peers=tuple(x.strip().upper() for x in _s("ORB_PEERS", "NVDA,SOXX").split(",") if x.strip()),
        orb_stop_mode=_s("ORB_STOP_MODE", "pct").lower(),
        orb_lead_min=_f("ORB_LEAD_MIN", 0.0),
        orb_lead_syms=tuple(x.strip().upper() for x in _s("ORB_LEAD_SYMS", "NVDA,AVGO,AMD").split(",") if x.strip()),
        recent_size_n=_i("RECENT_SIZE_N", 0),
        regular_only=_s("REGULAR_ONLY", "false").lower() in ("true", "1", "yes"),
        start_krw=_f("START_KRW", 0.0),
        engine_off=_s("ENGINE_OFF", "false").lower() in ("true", "1", "yes"),
        discover_live_krw=_f("DISCOVER_LIVE_KRW", 0.0),
        discover_kr_live=_s("DISCOVER_KR_LIVE", "").lower() in ("1", "true", "yes", "on"),
        discover_kr_max=_i("DISCOVER_KR_MAX", 0),
        discover_live_all_cash=_s("DISCOVER_LIVE_ALL_CASH", "").lower() in ("1", "true", "yes", "on"),
        core_frac=min(max(_f("CORE_FRAC", 0.0), 0.0), 1.0),
        discover_live_per_krw=_f("DISCOVER_LIVE_PER_KRW", 0.0),
        discover_buy_now=_s("DISCOVER_BUY_NOW"),
        discover_live_max=_i("DISCOVER_LIVE_MAX", 0),
        discover_live_adopt=_s("DISCOVER_LIVE_ADOPT").upper(),
        liquidate=_s("LIQUIDATE").upper(),
        liquidate_id=_s("LIQUIDATE_ID"),
        open_fade=_s("OPEN_FADE", "false").lower() in ("true", "1", "yes"),
        open_fade_min=_i("OPEN_FADE_MIN", 10),
        open_fade_pct=_f("OPEN_FADE_PCT", 4.0),
        open_fade_tgt=_f("OPEN_FADE_TGT", 0.5),
        open_fade_stop=_f("OPEN_FADE_STOP", 2.0),
        open_fade_hold=_i("OPEN_FADE_HOLD", 120),
        vol_filter_min=_f("VOL_FILTER_MIN", 0.0),
        risk_per_trade_pct=_f("RISK_PER_TRADE_PCT", 0.0),
        noise=_s("NOISE", "false").lower() in ("true", "1", "yes"),
        noise_lookback=_i("NOISE_LOOKBACK", 14),
        noise_every=_i("NOISE_EVERY", 30),
        noise_stop_pct=_f("NOISE_STOP_PCT", 6.0),
        box=_s("BOX", "false").lower() in ("true", "1", "yes"),
        box_zone=_f("BOX_ZONE", 0.2),
        box_target=_f("BOX_TARGET", 0.8),
        box_stop=_f("BOX_STOP", 0.1),
        box_max=_i("BOX_MAX", 1),
        fixed_qty=_i("FIXED_QTY", 0),
        always_hold_min=_f("ALWAYS_HOLD_MIN", 30.0),
        always_stop_pct=_f("ALWAYS_STOP_PCT", 1.5),
        always_take_pct=_f("ALWAYS_TAKE_PCT", 2.0),
        always_cooldown_min=_f("ALWAYS_COOLDOWN_MIN", 0.0),
        scale_in_frac=_f("SCALE_IN_FRAC", 1.0),
        scale_in_add_pct=_f("SCALE_IN_ADD_PCT", 1.0),
        news_pick=_s("NEWS_PICK", "false").lower() in ("1", "true", "yes"),
        box_peer_max=_f("BOX_PEER_MAX", 0.0),
        box_gap_max=_f("BOX_GAP_MAX", 0.0),
        box_min_width=_f("BOX_MIN_WIDTH", 5.0),
        order_test_sell=_s("ORDER_TEST_SELL", "true").lower() not in ("false", "0", "no"),
        live_confirm=_s("LIVE_TRADING_CONFIRM"),
        model=_s("CLAUDE_MODEL", "claude-opus-5-5"),
        effort=_s("CLAUDE_EFFORT", "medium"),
        decision_interval_sec=_i("DECISION_INTERVAL_SEC", 180),
        kis_real=_creds("real"),
        kis_demo=_creds("demo"),
        capital_krw=_f("CAPITAL_KRW", 1_000_000),
        daily_target_krw=_f("DAILY_TARGET_KRW", 100_000),
        daily_max_loss_krw=_f("DAILY_MAX_LOSS_KRW", 50_000),
        usdkrw=_f("USDKRW", 1400),
        max_stop_loss_pct=_f("MAX_STOP_LOSS_PCT", 2.0),
        default_take_profit_pct=_f("DEFAULT_TAKE_PROFIT_PCT", 3.0),
        take_profit_max_pct=_f("TAKE_PROFIT_MAX_PCT", 10.0),
        max_hold_min=_f("MAX_HOLD_MIN", 0),
        max_trades_per_day=_i("MAX_TRADES_PER_DAY", 8),
        max_consecutive_losses=_i("MAX_CONSECUTIVE_LOSSES", 3),
        cooldown_after_loss_min=_i("COOLDOWN_AFTER_LOSS_MIN", 10),
        min_confidence=_f("MIN_CONFIDENCE", 0.6),
        no_entry_after_open_min=_i("NO_ENTRY_AFTER_OPEN_MIN", 5),
        no_entry_before_close_min=_i("NO_ENTRY_BEFORE_CLOSE_MIN", 20),
        flatten_before_close_min=_i("FLATTEN_BEFORE_CLOSE_MIN", 5),
        fee_pct=_f("FEE_PCT", 0.25),
        tick_sec=_i("TICK_SEC", 10),
        hold_tick_sec=_f("HOLD_TICK_SEC", 3),
        bull=_s("BULL_SYMBOL", "SOXL").upper(),
        bear="" if _s("BEAR_SYMBOL", "SOXS").upper() in ("NONE", "-") else _s("BEAR_SYMBOL", "SOXS").upper(),
        trail_atr_mult=_f("TRAIL_ATR_MULT", 2.5),
        trail_min_pct=_f("TRAIL_MIN_PCT", 0.6),
        surge_pct=_f("SURGE_PCT", 1.0),
        sessions=tuple(x.strip() for x in _s("SESSIONS", "regular").split(",")
                       if x.strip() in ("regular", "day", "pre", "post")) or ("regular",),
        context=tuple(x.strip().upper() for x in _s("CONTEXT_SYMBOLS", "NVDA,SOXX,AMD,AVGO,TSM,MU,QQQ").split(",")
                      if x.strip() and x.strip().upper() not in (_s("BULL_SYMBOL", "SOXL").upper(),
                                                                 _s("BEAR_SYMBOL", "SOXS").upper())),
    )
