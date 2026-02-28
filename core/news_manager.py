"""
MNQ Trading Bot - News Manager
==============================
Manages trading around major economic news events.

Critical Events:
- NFP (Non-Farm Payrolls)
- CPI (Inflation)
- FOMC (Fed meetings)
- Unemployment
- Retail Sales

Blackout: 30 minutes before/after high-impact news.
"""

from datetime import datetime, time, timedelta
from typing import List, Tuple, Optional
import logging


class NewsEvent:
    """Economic news event"""
    def __init__(self, name: str, time: time, impact: str = "HIGH"):
        self.name = name
        self.time = time
        self.impact = impact  # HIGH, MEDIUM, LOW


class NewsManager:
    """
    Manages trading restrictions around economic news.
    
    Prevents trading during high-impact news releases.
    """
    
    def __init__(self, logger: logging.Logger):
        self.logger = logger
        
        # Blackout periods (minutes before/after news)
        self.BLACKOUT_BEFORE = 30
        self.BLACKOUT_AFTER = 30
        
        # Regular economic calendar (Israel time = US ET + 7h in winter, +6h in summer)
        # Assuming winter time for now
        self.REGULAR_EVENTS = {
            # Daily/Weekly events
            "JOBLESS_CLAIMS": NewsEvent("Jobless Claims", time(15, 30), "MEDIUM"),
            
            # Monthly critical (first Friday)
            "NFP": NewsEvent("Non-Farm Payrolls", time(15, 30), "HIGH"),
            "UNEMPLOYMENT": NewsEvent("Unemployment Rate", time(15, 30), "HIGH"),
            
            # Monthly critical (mid-month)
            "CPI": NewsEvent("CPI", time(15, 30), "HIGH"),
            "RETAIL_SALES": NewsEvent("Retail Sales", time(15, 30), "HIGH"),
            "PPI": NewsEvent("PPI", time(15, 30), "MEDIUM"),
            
            # Fed
            "FOMC_DECISION": NewsEvent("FOMC Decision", time(21, 0), "HIGH"),
            "FED_MINUTES": NewsEvent("Fed Minutes", time(21, 0), "HIGH"),
            
            # Market open/close
            "US_OPEN": NewsEvent("US Market Open", time(16, 30), "MEDIUM"),
        }
        
        # FOMC meeting dates (2026)
        self.FOMC_DATES_2026 = [
            datetime(2026, 1, 29),
            datetime(2026, 3, 18),
            datetime(2026, 5, 6),
            datetime(2026, 6, 17),
            datetime(2026, 7, 29),
            datetime(2026, 9, 16),
            datetime(2026, 11, 4),
            datetime(2026, 12, 16),
        ]
        
        # NFP dates (first Friday of month, approximate)
        self.NFP_MONTHS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]

        self._check_dst_consistency()
        
    def _check_dst_consistency(self):
        """
        Warn if Israel and US/Eastern are in a DST transition window where
        the offset deviates from the standard 7 hours. Events are hardcoded
        in Israel local time; a 1-hour drift during transition weeks would
        shift blackout windows by 60 minutes.
        """
        try:
            from zoneinfo import ZoneInfo
            now_utc = datetime.now(ZoneInfo('UTC'))
            il_off = now_utc.astimezone(ZoneInfo('Asia/Jerusalem')).utcoffset().total_seconds() / 3600
            et_off = now_utc.astimezone(ZoneInfo('America/New_York')).utcoffset().total_seconds() / 3600
            diff = round(il_off - et_off)
            if diff != 7:
                self.logger.warning(
                    f"[NEWS] DST transition detected: Israel-ET offset is {diff}h "
                    f"(standard 7h). News blackout times may be off by 1 hour this week.")
            else:
                self.logger.debug(f"[NEWS] DST check OK: Israel-ET offset = {diff}h")
        except Exception:
            pass  # zoneinfo unavailable — skip silently

    def is_news_blackout(self) -> Tuple[bool, Optional[str]]:
        """
        Check if we're in a news blackout period.
        
        Returns:
            (is_blackout, reason)
        """
        now = datetime.now()
        current_time = now.time()
        
        # Check FOMC days (all day blackout)
        for fomc_date in self.FOMC_DATES_2026:
            if now.date() == fomc_date.date():
                return True, "FOMC day - high volatility"
        
        # Check NFP (first Friday of month at 15:30)
        if now.weekday() == 4:  # Friday
            if 1 <= now.day <= 7:  # First week
                nfp_time = time(15, 30)
                if self._is_near_time(current_time, nfp_time):
                    return True, "NFP (Non-Farm Payrolls)"
        
        # Check CPI (usually 13th-15th of month at 15:30)
        if 13 <= now.day <= 15:
            cpi_time = time(15, 30)
            if self._is_near_time(current_time, cpi_time):
                return True, "CPI release"
        
        # Check regular events
        for event_name, event in self.REGULAR_EVENTS.items():
            if event.impact == "HIGH":
                if self._is_near_time(current_time, event.time):
                    return True, f"{event.name}"
        
        return False, None
    
    def _is_near_time(self, current: time, event_time: time) -> bool:
        """Check if current time is within blackout of event time"""
        # Convert to datetime for arithmetic
        now = datetime.now()
        event_dt = datetime.combine(now.date(), event_time)
        
        blackout_start = event_dt - timedelta(minutes=self.BLACKOUT_BEFORE)
        blackout_end = event_dt + timedelta(minutes=self.BLACKOUT_AFTER)
        
        return blackout_start <= now <= blackout_end
    
    def get_next_event(self) -> Optional[Tuple[str, datetime]]:
        """Get next major news event"""
        now = datetime.now()
        
        # Check today's events (exclude FOMC - it's date-specific)
        for event_name, event in self.REGULAR_EVENTS.items():
            # Skip FOMC events - they're only on specific dates
            if "FOMC" in event_name or "FED" in event_name:
                continue
            
            if event.impact == "HIGH":
                event_dt = datetime.combine(now.date(), event.time)
                if event_dt > now:
                    return event.name, event_dt
        
        return None
    
    def get_status(self) -> str:
        """Get news status report"""
        is_blackout, reason = self.is_news_blackout()
        
        if is_blackout:
            return f"🔴 NEWS BLACKOUT: {reason}"
        
        next_event = self.get_next_event()
        if next_event:
            name, event_time = next_event
            minutes_away = int((event_time - datetime.now()).total_seconds() / 60)
            return f"✅ Clear | Next: {name} in {minutes_away}m"
        
        return "✅ No major news today"
