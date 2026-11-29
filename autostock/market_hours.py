"""거래 세션 시간 계산.

- regular: 미국 정규장 09:30~16:00 ET (평일)
- pre    : 미국 프리마켓 04:00~09:25 ET (한국시간 겨울 18:00~23:25). 정규장 직전에 끝낸다.
- post   : 미국 애프터마켓 16:00~19:55 ET (한국시간 겨울 06:00~09:55).
- day    : 한국 낮의 미국주식 주간거래. 한국시간 평일 10:00 시작, 미국 동부 03:15 에 끝난 것으로 본다
           (실제 마감은 04:00 ET 이지만 증권사 마감이 더 이를 수 있어 여유를 둠. 겨울 17:15, 여름 16:15 KST).

미국 휴장일·조기폐장(13:00 ET 마감)은 아래 달력(NYSE 공지)으로 거른다. 달력에 없는 해는 주말만 거르므로
엔진의 '최근 봉이 오래됨' 검사가 마지막 방어선이다. 해가 바뀌면 HOLIDAYS·EARLY_CLOSE 에 다음 해를 추가할 것.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
KST = ZoneInfo("Asia/Seoul")
OPEN, CLOSE = time(9, 30), time(16, 0)
ENABLED: tuple[str, ...] = ("regular",)      # 설정(SESSIONS)에 따라 실행 시작 시 바뀐다

# NYSE 휴장일 (주말과 겹쳐 금/월로 옮겨진 날 포함)
HOLIDAYS = {date.fromisoformat(x) for x in (
    "2025-01-01", "2025-01-09", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04",
    "2025-09-01", "2025-11-27", "2025-12-25",
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
    "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06",
    "2027-11-25", "2027-12-24",
)}
# 정규장 13:00 ET 조기폐장 (애프터마켓은 17:00 까지)
EARLY_CLOSE = {date.fromisoformat(x) for x in ("2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27", "2026-12-24", "2027-11-26")}


def trading_day(d: date) -> bool:
    """미국 정규장이 열리는 날인가 (주말·휴장일 제외)."""
    return d.weekday() < 5 and d not in HOLIDAYS


def close_time(d: date) -> time:
    return time(13, 0) if d in EARLY_CLOSE else CLOSE


def post_close_time(d: date) -> time:
    return time(17, 0) if d in EARLY_CLOSE else time(19, 55)


@dataclass(frozen=True)
class Session:
    name: str            # regular | pre | post | day
    open: datetime
    close: datetime

    @property
    def key(self) -> str:
        """일일 손익·한도를 묶는 단위. 주간거래는 한국 날짜 기준으로 따로 센다."""
        if self.name == "day":
            return self.open.astimezone(KST).strftime("%Y-%m-%d") + "D"
        return self.open.strftime("%Y-%m-%d") + {"pre": "P", "post": "A"}.get(self.name, "")


def now_et() -> datetime:
    return datetime.now(ET)


def _sessions(now: datetime):
    base = now.astimezone(ET).date()
    for off in range(-1, 5):
        d = base + timedelta(days=off)
        if not trading_day(d):
            continue
        if "regular" in ENABLED:
            yield Session("regular", datetime.combine(d, OPEN, ET), datetime.combine(d, close_time(d), ET))
        if "post" in ENABLED:
            yield Session("post", datetime.combine(d, close_time(d), ET), datetime.combine(d, post_close_time(d), ET))
        if "pre" in ENABLED:
            yield Session("pre", datetime.combine(d, time(4, 0), ET), datetime.combine(d, time(9, 25), ET))
        if "day" in ENABLED:
            yield Session("day", datetime.combine(d, time(10, 0), KST).astimezone(ET),
                          datetime.combine(d, time(3, 15), ET))


def current(now: datetime) -> Session | None:
    return next((s for s in _sessions(now) if s.open <= now < s.close), None)


def next_open(now: datetime) -> datetime | None:
    return min((s.open for s in _sessions(now) if s.open > now), default=None)


def last_session(now: datetime) -> Session | None:
    """지금 진행 중이거나 가장 최근에 열렸던 세션."""
    past = [s for s in _sessions(now - timedelta(days=4)) if s.open <= now] + \
           [s for s in _sessions(now) if s.open <= now]
    return max(past, key=lambda s: s.open, default=None)


LABEL = {"regular": "정규장", "pre": "프리마켓", "post": "애프터마켓", "day": "주간거래"}


def session_of(ts: str) -> str:
    """기록 시각으로 세션 이름을 추정한다 (설정과 무관하게 시간대만 보고)."""
    try:
        t = datetime.fromisoformat(ts).astimezone(ET)
    except ValueError:
        return ""
    hm = (t.hour, t.minute)
    if (9, 30) <= hm < (16, 0):
        return "regular"
    if (4, 0) <= hm < (9, 30):
        return "pre"
    if (16, 0) <= hm < (20, 0):
        return "post"
    return "day"


def is_open(now: datetime) -> bool:
    return current(now) is not None


def session_key(now: datetime) -> str:
    s = current(now)
    return s.key if s else now.strftime("%Y-%m-%d")


def minutes_since_open(now: datetime) -> float:
    s = current(now)
    start = s.open if s else now.replace(hour=9, minute=30, second=0, microsecond=0)
    return (now - start).total_seconds() / 60


def minutes_to_close(now: datetime) -> float:
    s = current(now)
    end = s.close if s else now.replace(hour=16, minute=0, second=0, microsecond=0)
    return (end - now).total_seconds() / 60
