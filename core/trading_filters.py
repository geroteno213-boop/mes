"""
MNQ Trading Bot - Trading Filters
=================================
Filters that prevent trading in bad conditions.

Filters:
- Time Filter: Avoid dead hours, prefer active sessions
- News Filter: Don't trade around major news events
- Spike Filter: Avoid trading after sudden spikes
- Session Filter: Max trades per day
- Loss Filter: Pause after consecutive losses

These filters protect the bot from bad market conditions.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import List, Tuple, Optional
import logging


@dataclass
class FilterResult:
    """Result of filter check"""
    allowed: bool
    reason: str
    filter_name: str
    severity: str  # "INFO", "WARNING", "BLOCK"


class TradingFilters:
    """
    Collection of trading filters to protect the bot.
    """
    
    def __init__(self, logger: logging.Logger):
        self.logger = logger
        
        # ============================================
        # TIME FILTER CONFIGURATION
        # ============================================
        # Prime trading hours (Israel time - UTC+2/+3)
        self.PRIME_HOURS = [
            (time(16, 30), time(18, 0)),   # US market open (best!)
            (time(18, 0), time(21, 0)),    # US active session
            (time(21, 0), time(23, 0)),    # US afternoon
        ]
        
        # Okay hours - can trade but less ideal
        self.OK_HOURS = [
            (time(10, 0), time(12, 0)),    # European session
            (time(14, 30), time(16, 30)),  # Pre-US open
        ]
        
        # Dead hours - avoid trading (MNQ is 23h, very few dead zones)
        self.DEAD_HOURS = [
            (time(1, 0), time(2, 0)),      # Night dead zone (short)
            (time(6, 0), time(7, 30)),     # Asia/Europe transition (short)
            # Removed 12:00-14:30 - MNQ is active, too restrictive
        ]
        
        # Dangerous hours - high risk (minimal - MNQ is 23h trading)
        self.DANGEROUS_HOURS = [
            (time(16, 28), time(16, 33)),  # US market open (first 5 min only)
        ]
        
        # ============================================
        # NEWS FILTER CONFIGURATION
        # ============================================
        # Major economic events to avoid (approximate times)
        self.NEWS_BLACKOUT_MINUTES = 15  # Minutes before/after news
        
        # Daily news events (Israel time)
        self.DAILY_NEWS_TIMES = [
            time(15, 30),  # US Pre-market data
            time(16, 30),  # US Open
            time(17, 0),   # Often ISM/PMI data
            time(21, 0),   # Sometimes Fed speakers
        ]
        
        # ============================================
        # SESSION LIMITS
        # ============================================
        self.MAX_TRADES_PER_DAY = 15  # Increased from 6 for more opportunities
        self.MAX_CONSECUTIVE_LOSSES = 3
        self.PAUSE_AFTER_LOSSES = 2  # Pause after N consecutive losses
        self.PAUSE_DURATION_MINUTES = 30
        
        # ============================================
        # TRACKING
        # ============================================
        self.trades_today = 0
        self.consecutive_losses = 0
        self.last_trade_time = None
        self.pause_until = None
        self.daily_pnl = 0.0
        
        # Loss tracking
        self.recent_trades: List[dict] = []
        
    def check_all_filters(self, current_price: float = 0) -> Tuple[bool, List[FilterResult]]:
        """
        Run all filters and return combined result.
        
        Returns:
            (allowed, list of filter results)
        """
        results = []
        
        # Time filter
        results.append(self.check_time_filter())
        
        # News filter
        results.append(self.check_news_filter())
        
        # Session limits
        results.append(self.check_session_limits())
        
        # Loss streak filter
        results.append(self.check_loss_streak())
        
        # Pause filter
        results.append(self.check_pause_active())
        
        # Check if any filter blocks
        blocked = [r for r in results if not r.allowed and r.severity == "BLOCK"]
        warnings = [r for r in results if not r.allowed and r.severity == "WARNING"]
        
        if blocked:
            self.logger.warning(f"🚫 Trading BLOCKED: {blocked[0].reason}")
            return False, results
            
        if warnings:
            self.logger.info(f"⚠️ Warning: {warnings[0].reason}")
            
        return True, results
        
    def check_time_filter(self) -> FilterResult:
        """Check if current time is good for trading"""
        now = datetime.now().time()
        
        # Check dangerous hours first
        for start, end in self.DANGEROUS_HOURS:
            if self._time_in_range(now, start, end):
                return FilterResult(
                    allowed=False,
                    reason=f"Dangerous hour ({now.strftime('%H:%M')}) - high volatility",
                    filter_name="TIME",
                    severity="BLOCK"
                )
                
        # Check dead hours
        for start, end in self.DEAD_HOURS:
            if self._time_in_range(now, start, end):
                return FilterResult(
                    allowed=False,
                    reason=f"Dead hour ({now.strftime('%H:%M')}) - low liquidity",
                    filter_name="TIME",
                    severity="BLOCK"
                )
                
        # Check prime hours
        for start, end in self.PRIME_HOURS:
            if self._time_in_range(now, start, end):
                return FilterResult(
                    allowed=True,
                    reason=f"Prime trading time ({now.strftime('%H:%M')})",
                    filter_name="TIME",
                    severity="INFO"
                )
                
        # Check OK hours
        for start, end in self.OK_HOURS:
            if self._time_in_range(now, start, end):
                return FilterResult(
                    allowed=True,
                    reason=f"OK trading time ({now.strftime('%H:%M')})",
                    filter_name="TIME",
                    severity="INFO"
                )
                
        # Default - allowed but not ideal
        return FilterResult(
            allowed=True,
            reason=f"Non-prime hour ({now.strftime('%H:%M')})",
            filter_name="TIME",
            severity="WARNING"
        )
        
    def check_news_filter(self) -> FilterResult:
        """Check if we're near a news event"""
        now_dt = datetime.now()

        for news_time in self.DAILY_NEWS_TIMES:
            try:
                news_dt = now_dt.replace(hour=news_time.hour, minute=news_time.minute,
                                          second=0, microsecond=0)
                start_dt = news_dt - timedelta(minutes=self.NEWS_BLACKOUT_MINUTES)
                end_dt   = news_dt + timedelta(minutes=self.NEWS_BLACKOUT_MINUTES)
                if start_dt <= now_dt <= end_dt:
                    return FilterResult(
                        allowed=False,
                        reason=f"Near news event ({news_time.strftime('%H:%M')})",
                        filter_name="NEWS",
                        severity="BLOCK"
                    )
            except Exception:
                continue
                
        return FilterResult(
            allowed=True,
            reason="No news events nearby",
            filter_name="NEWS",
            severity="INFO"
        )
        
    def check_session_limits(self) -> FilterResult:
        """Check if session trade limits reached"""
        
        # Auto-reset at start of day
        from datetime import datetime
        if hasattr(self, '_last_check_date'):
            current_date = datetime.now().date()
            if current_date != self._last_check_date:
                self.logger.info(f"🔄 New day detected - resetting filters")
                self.reset_daily()
        self._last_check_date = datetime.now().date()
        
        if self.trades_today >= self.MAX_TRADES_PER_DAY:
            return FilterResult(
                allowed=False,
                reason=f"Max trades reached ({self.trades_today}/{self.MAX_TRADES_PER_DAY})",
                filter_name="SESSION",
                severity="BLOCK"
            )
            
        remaining = self.MAX_TRADES_PER_DAY - self.trades_today
        return FilterResult(
            allowed=True,
            reason=f"Trades remaining: {remaining}",
            filter_name="SESSION",
            severity="INFO"
        )
        
    def check_loss_streak(self) -> FilterResult:
        """Check consecutive losses"""
        
        if self.consecutive_losses >= self.MAX_CONSECUTIVE_LOSSES:
            return FilterResult(
                allowed=False,
                reason=f"Max consecutive losses ({self.consecutive_losses})",
                filter_name="LOSS_STREAK",
                severity="BLOCK"
            )
            
        if self.consecutive_losses >= self.PAUSE_AFTER_LOSSES:
            # Activate pause
            if self.pause_until is None:
                self.pause_until = datetime.now() + timedelta(minutes=self.PAUSE_DURATION_MINUTES)
                self.logger.warning(f"⏸️ Pausing for {self.PAUSE_DURATION_MINUTES} min after {self.consecutive_losses} losses")
                
        return FilterResult(
            allowed=True,
            reason=f"Consecutive losses: {self.consecutive_losses}",
            filter_name="LOSS_STREAK",
            severity="INFO" if self.consecutive_losses == 0 else "WARNING"
        )
        
    def check_pause_active(self) -> FilterResult:
        """Check if bot is in pause mode"""
        
        if self.pause_until is not None:
            if datetime.now() < self.pause_until:
                remaining = (self.pause_until - datetime.now()).seconds // 60
                return FilterResult(
                    allowed=False,
                    reason=f"Paused for {remaining} more minutes",
                    filter_name="PAUSE",
                    severity="BLOCK"
                )
            else:
                # Pause ended
                self.pause_until = None
                self.logger.info("▶️ Pause ended, resuming trading")
                
        return FilterResult(
            allowed=True,
            reason="Not paused",
            filter_name="PAUSE",
            severity="INFO"
        )
        
    def record_trade(self, pnl: float):
        """Record a completed trade"""
        self.trades_today += 1
        self.daily_pnl += pnl
        self.last_trade_time = datetime.now()
        
        self.recent_trades.append({
            'time': datetime.now(),
            'pnl': pnl
        })
        
        # Update loss streak
        if pnl < 0:
            self.consecutive_losses += 1
            self.logger.info(f"📉 Loss recorded. Consecutive losses: {self.consecutive_losses}")
        else:
            self.consecutive_losses = 0
            self.logger.info(f"📈 Win recorded. Loss streak reset.")
            
    def reset_daily(self):
        """Reset daily counters (call at start of day)"""
        self.trades_today = 0
        self.consecutive_losses = 0
        self.daily_pnl = 0.0
        self.pause_until = None
        self.recent_trades = []
        self.logger.info("🔄 Daily counters reset")
        
    def _time_in_range(self, check_time: time, start: time, end: time) -> bool:
        """Check if time is within range"""
        if start <= end:
            return start <= check_time <= end
        else:  # Crosses midnight
            return check_time >= start or check_time <= end
            
    def get_status_report(self) -> str:
        """Get current filter status report"""
        lines = [
            "=" * 50,
            "TRADING FILTERS STATUS",
            "=" * 50,
            f"Trades today:        {self.trades_today}/{self.MAX_TRADES_PER_DAY}",
            f"Consecutive losses:  {self.consecutive_losses}/{self.MAX_CONSECUTIVE_LOSSES}",
            f"Daily P/L:           {self.daily_pnl:+.1f} points",
            f"Paused:              {'Yes' if self.pause_until else 'No'}",
            "=" * 50
        ]
        return "\n".join(lines)

