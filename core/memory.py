"""
MNQ Trading Bot - Memory System
===============================
Remembers recent performance for adaptive decisions.

Tracks:
- Win/Loss streaks
- Recent trade quality
- Volatility patterns
- Signal accuracy
- Time-based performance

Uses this memory to:
- Adjust position sizes
- Skip low-quality periods
- Adapt strategy dynamically
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from collections import deque
import json
import os


@dataclass
class TradeMemory:
    """Memory of a single trade"""
    timestamp: datetime
    direction: str
    entry_price: float
    exit_price: float
    pnl_points: float
    pnl_dollars: float
    signal_score: int
    market_state: str
    exit_reason: str
    duration_bars: int


@dataclass
class HourlyStats:
    """Statistics for a specific hour"""
    hour: int
    trades: int = 0
    wins: int = 0
    losses: int = 0
    total_pnl: float = 0.0
    avg_score: float = 0.0


class Memory:
    """
    Trading memory system for adaptive decision making.
    
    Remembers recent performance to improve future decisions.
    """
    
    def __init__(self, max_trades: int = 100, logger=None):
        self.logger = logger
        
        # Trade history
        self.trades: deque = deque(maxlen=max_trades)
        
        # Streak tracking
        self.current_streak = 0  # Positive = wins, Negative = losses
        self.max_win_streak = 0
        self.max_loss_streak = 0
        
        # Recent performance windows
        self.last_5_trades: List[TradeMemory] = []
        self.last_10_trades: List[TradeMemory] = []
        
        # Time-based performance
        self.hourly_stats: Dict[int, HourlyStats] = {}
        
        # Volatility memory
        self.recent_atrs: deque = deque(maxlen=20)
        
        # Signal quality tracking
        self.signal_accuracy: Dict[int, Dict] = {}  # score_bucket -> {trades, wins}
        
        # State tracking
        self.last_trade_time: Optional[datetime] = None
        self.session_start: datetime = datetime.now()
        self._hourly_stats_date: Optional[datetime] = None  # day hourly_stats covers
        
        # Persistence
        self.memory_file = "data/memory.json"
        self._load_memory()
        
    def remember_trade(self, trade: TradeMemory):
        """Store a trade in memory"""
        self.trades.append(trade)
        
        # Update streak
        if trade.pnl_points > 0:
            if self.current_streak > 0:
                self.current_streak += 1
            else:
                self.current_streak = 1
            self.max_win_streak = max(self.max_win_streak, self.current_streak)
        else:
            if self.current_streak < 0:
                self.current_streak -= 1
            else:
                self.current_streak = -1
            self.max_loss_streak = min(self.max_loss_streak, self.current_streak)
            
        # Update recent trades
        self._update_recent_trades()
        
        # Update hourly stats — reset if new trading day
        today = trade.timestamp.date()
        if self._hourly_stats_date is None:
            self._hourly_stats_date = today
        elif today != self._hourly_stats_date:
            if self.logger:
                self.logger.debug("[MEMORY] New day — resetting hourly stats")
            self.hourly_stats = {}
            self._hourly_stats_date = today

        hour = trade.timestamp.hour
        if hour not in self.hourly_stats:
            self.hourly_stats[hour] = HourlyStats(hour=hour)
        stats = self.hourly_stats[hour]
        stats.trades += 1
        stats.total_pnl += trade.pnl_points
        if trade.pnl_points > 0:
            stats.wins += 1
        else:
            stats.losses += 1
            
        # Update signal accuracy
        score_bucket = (trade.signal_score // 10) * 10  # 0-10, 10-20, etc.
        if score_bucket not in self.signal_accuracy:
            self.signal_accuracy[score_bucket] = {'trades': 0, 'wins': 0}
        self.signal_accuracy[score_bucket]['trades'] += 1
        if trade.pnl_points > 0:
            self.signal_accuracy[score_bucket]['wins'] += 1
            
        self.last_trade_time = trade.timestamp
        
        # Save to file
        self._save_memory()
        
        if self.logger:
            self.logger.debug(f"Memory: Trade stored. Streak: {self.current_streak}")
            
    def remember_atr(self, atr: float):
        """Store ATR for volatility tracking"""
        self.recent_atrs.append({
            'timestamp': datetime.now(),
            'atr': atr
        })
        
    def _update_recent_trades(self):
        """Update recent trade lists"""
        all_trades = list(self.trades)
        self.last_5_trades = all_trades[-5:] if len(all_trades) >= 5 else all_trades
        self.last_10_trades = all_trades[-10:] if len(all_trades) >= 10 else all_trades
        
    # =========================================
    # QUERY METHODS
    # =========================================
    
    def get_recent_win_rate(self, n: int = 10) -> float:
        """Get win rate of last N trades"""
        recent = list(self.trades)[-n:]
        if not recent:
            return 50.0  # Neutral
        wins = sum(1 for t in recent if t.pnl_points > 0)
        return (wins / len(recent)) * 100
        
    def get_recent_pnl(self, n: int = 10) -> float:
        """Get total P/L of last N trades"""
        recent = list(self.trades)[-n:]
        return sum(t.pnl_points for t in recent)
        
    def get_streak(self) -> int:
        """Get current streak (positive = wins, negative = losses)"""
        return self.current_streak
        
    def is_on_loss_streak(self, threshold: int = 2) -> bool:
        """Check if on significant loss streak"""
        return self.current_streak <= -threshold
        
    def is_on_win_streak(self, threshold: int = 3) -> bool:
        """Check if on significant win streak"""
        return self.current_streak >= threshold
        
    def get_hour_performance(self, hour: int) -> Optional[HourlyStats]:
        """Get performance stats for specific hour"""
        return self.hourly_stats.get(hour)
        
    def is_good_hour(self, hour: int) -> bool:
        """Check if this hour historically profitable"""
        stats = self.hourly_stats.get(hour)
        if not stats or stats.trades < 5:
            return True  # Not enough data
        win_rate = stats.wins / stats.trades if stats.trades > 0 else 0
        return win_rate >= 0.4 and stats.total_pnl >= 0
        
    def get_signal_accuracy(self, score: int) -> float:
        """Get historical accuracy for signals with this score"""
        bucket = (score // 10) * 10
        data = self.signal_accuracy.get(bucket, {'trades': 0, 'wins': 0})
        if data['trades'] < 3:
            return 50.0  # Not enough data
        return (data['wins'] / data['trades']) * 100
        
    def get_avg_atr(self) -> float:
        """Get average recent ATR"""
        if not self.recent_atrs:
            return 0
        return sum(a['atr'] for a in self.recent_atrs) / len(self.recent_atrs)
        
    def is_volatility_increasing(self) -> bool:
        """Check if volatility is increasing"""
        if len(self.recent_atrs) < 10:
            return False
        recent = list(self.recent_atrs)
        first_half = sum(a['atr'] for a in recent[:5]) / 5
        second_half = sum(a['atr'] for a in recent[-5:]) / 5
        return second_half > first_half * 1.2
        
    def time_since_last_trade(self) -> Optional[timedelta]:
        """Get time since last trade"""
        if not self.last_trade_time:
            return None
        return datetime.now() - self.last_trade_time
        
    # =========================================
    # ADAPTIVE RECOMMENDATIONS
    # =========================================
    
    def get_position_size_modifier(self) -> float:
        """Get recommended position size modifier based on memory"""
        modifier = 1.0
        
        # Loss streak reduction
        if self.current_streak <= -3:
            modifier *= 0.3  # Heavy reduction
        elif self.current_streak <= -2:
            modifier *= 0.5
        elif self.current_streak == -1:
            modifier *= 0.75
            
        # Win streak - slight increase but careful
        if self.current_streak >= 5:
            modifier *= 0.8  # Don't get overconfident!
        elif self.current_streak >= 3:
            modifier *= 1.1  # Slight increase
            
        # Recent performance
        recent_wr = self.get_recent_win_rate(5)
        if recent_wr < 30:
            modifier *= 0.5
        elif recent_wr < 40:
            modifier *= 0.75
            
        # Volatility
        if self.is_volatility_increasing():
            modifier *= 0.8
            
        return max(0.25, min(1.2, modifier))
        
    def should_pause(self) -> tuple:
        """Check if bot should pause based on memory"""
        # Heavy loss streak
        if self.current_streak <= -3:
            return True, f"Loss streak of {abs(self.current_streak)}"
            
        # Recent performance terrible
        if self.get_recent_win_rate(5) < 20 and len(list(self.trades)) >= 5:
            return True, "Recent win rate below 20%"
            
        # Too many trades too fast
        if self.last_trade_time:
            time_since = self.time_since_last_trade()
            if time_since and time_since < timedelta(minutes=2):
                return True, "Trading too fast"
                
        return False, "OK"
        
    # =========================================
    # PERSISTENCE
    # =========================================
    
    def _save_memory(self):
        """Save memory to file"""
        try:
            os.makedirs(os.path.dirname(self.memory_file), exist_ok=True)
            data = {
                'current_streak': self.current_streak,
                'max_win_streak': self.max_win_streak,
                'max_loss_streak': self.max_loss_streak,
                'hourly_stats': {
                    str(h): {
                        'hour': s.hour,
                        'trades': s.trades,
                        'wins': s.wins,
                        'losses': s.losses,
                        'total_pnl': s.total_pnl
                    } for h, s in self.hourly_stats.items()
                },
                'signal_accuracy': self.signal_accuracy,
                'last_update': datetime.now().isoformat()
            }
            with open(self.memory_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            if self.logger:
                self.logger.error(f"Failed to save memory: {e}")
                
    def _load_memory(self):
        """Load memory from file"""
        try:
            if os.path.exists(self.memory_file):
                with open(self.memory_file, 'r') as f:
                    data = json.load(f)
                self.max_win_streak = data.get('max_win_streak', 0)
                self.max_loss_streak = data.get('max_loss_streak', 0)
                self.signal_accuracy = data.get('signal_accuracy', {})
                
                for h, s in data.get('hourly_stats', {}).items():
                    self.hourly_stats[int(h)] = HourlyStats(
                        hour=s['hour'],
                        trades=s['trades'],
                        wins=s['wins'],
                        losses=s['losses'],
                        total_pnl=s['total_pnl']
                    )
        except Exception as e:
            if self.logger:
                self.logger.warning(f"Failed to load memory: {e}")
                
    def get_summary(self) -> str:
        """Get memory summary"""
        lines = [
            "═" * 50,
            "🧠 MEMORY SUMMARY",
            "═" * 50,
            f"Total trades remembered: {len(self.trades)}",
            f"Current streak: {self.current_streak:+d}",
            f"Max win streak: {self.max_win_streak}",
            f"Max loss streak: {self.max_loss_streak}",
            f"Recent win rate (5): {self.get_recent_win_rate(5):.1f}%",
            f"Recent P/L (10): {self.get_recent_pnl(10):+.1f} pts",
            f"Position modifier: {self.get_position_size_modifier():.0%}",
            "═" * 50
        ]
        return "\n".join(lines)

