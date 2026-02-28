"""
Spread Manager - Bid-Ask Spread Analysis & Control
===================================================
Version: 1.0 for C:\mes
Date: 2026-02-13

Monitors and filters trades based on bid-ask spread quality.
Prevents entries when spreads are too wide (high cost).
"""

from typing import NamedTuple, Optional, Dict
from datetime import datetime
import logging


class SpreadInfo(NamedTuple):
    """Information about current spread"""
    symbol: str
    bid: float
    ask: float
    spread_points: float
    spread_dollars: float
    timestamp: datetime


class SpreadDecision(NamedTuple):
    """Decision about whether spread is acceptable"""
    can_trade: bool
    reason: str
    spread_info: SpreadInfo
    effective_max: float
    regime: str


class SpreadManager:
    """
    Manages bid-ask spread filtering for trade entries.
    
    Prevents trading when spreads are too wide, which increases:
    - Slippage costs
    - Entry costs
    - Reduces net profit
    
    Features:
    - Dynamic spread limits based on market regime
    - Per-symbol spread thresholds
    - Signal strength adjustments
    - Statistics tracking
    """
    
    # Default spread limits (in points)
    DEFAULT_SPREAD_LIMITS = {
        'MNQ': {
            'QUIET': 1.0,
            'NORMAL': 2.0,
            'VOLATILE': 4.0,
            'TRENDING_UP': 2.5,
            'TRENDING_DOWN': 2.5,
            'ABSOLUTE_MAX': 6.0
        },
        'MES': {
            'QUIET': 0.25,     # 1 tick
            'NORMAL': 0.50,    # 2 ticks
            'VOLATILE': 1.00,  # 4 ticks
            'TRENDING_UP': 0.75,
            'TRENDING_DOWN': 0.75,
            'ABSOLUTE_MAX': 2.0
        }
    }
    
    def __init__(self, logger: logging.Logger, custom_limits: Optional[Dict] = None):
        """
        Initialize SpreadManager
        
        Args:
            logger: Logger instance
            custom_limits: Custom spread limits per symbol (optional)
        """
        self.logger = logger
        self.spread_limits = custom_limits or self.DEFAULT_SPREAD_LIMITS.copy()
        
        # Statistics
        self.stats = {
            'total_checks': 0,
            'allowed': 0,
            'blocked': 0,
            'blocked_by_regime': {},
            'avg_spread_by_symbol': {}
        }
        
        # Recent spreads tracking
        self.recent_spreads: Dict[str, list] = {}
        self.max_recent_spreads = 100
        
        self.logger.info("=" * 70)
        self.logger.info("📊 SPREAD MANAGER INITIALIZED")
        self.logger.info(f"   Symbols: {list(self.spread_limits.keys())}")
        for symbol, limits in self.spread_limits.items():
            self.logger.info(f"   {symbol}: Normal={limits['NORMAL']:.2f} pts, Max={limits['ABSOLUTE_MAX']:.2f} pts")
        self.logger.info("=" * 70)
    
    def can_trade(
        self,
        symbol: str,
        bid: float,
        ask: float,
        market_regime: str = 'NORMAL',
        signal_strength: Optional[str] = None,
        expected_move: Optional[float] = None
    ) -> SpreadDecision:
        """
        Check if spread is acceptable for trading
        
        Args:
            symbol: Trading symbol (MNQ, MES)
            bid: Current bid price
            ask: Current ask price
            market_regime: Market regime
            signal_strength: Signal strength (WEAK, MEDIUM, STRONG, VERY_STRONG)
            expected_move: Expected price move in points
        
        Returns:
            SpreadDecision with can_trade flag and details
        """
        self.stats['total_checks'] += 1
        
        # Calculate spread
        spread_points = ask - bid

        # Guard: corrupted market data — bid >= ask produces negative spread
        if spread_points < 0:
            self.logger.warning(
                f"[SPREAD] Invalid bid/ask for {symbol}: bid={bid:.2f} >= ask={ask:.2f} "
                f"— spread check skipped")
            spread_info = SpreadInfo(
                symbol=symbol, bid=bid, ask=ask,
                spread_points=spread_points, spread_dollars=0.0,
                timestamp=datetime.now()
            )
            return SpreadDecision(
                can_trade=True,
                reason="Invalid bid/ask data — spread check skipped",
                spread_info=spread_info,
                effective_max=0.0,
                regime=market_regime
            )

        # Get tick value
        tick_value = self._get_tick_value(symbol)
        spread_dollars = spread_points * tick_value
        
        # Create spread info
        spread_info = SpreadInfo(
            symbol=symbol,
            bid=bid,
            ask=ask,
            spread_points=spread_points,
            spread_dollars=spread_dollars,
            timestamp=datetime.now()
        )
        
        # Track for statistics
        self._track_spread(symbol, spread_points)
        
        # Get limits for this symbol
        if symbol not in self.spread_limits:
            self.logger.warning(f"⚠️ No spread limits for {symbol}, using MNQ defaults")
            limits = self.DEFAULT_SPREAD_LIMITS['MNQ']
        else:
            limits = self.spread_limits[symbol]
        
        # Get effective limit based on regime
        effective_max = limits.get(market_regime, limits['NORMAL'])
        
        # Adjust for signal strength
        if signal_strength == 'VERY_STRONG':
            effective_max *= 1.3
        elif signal_strength == 'STRONG':
            effective_max *= 1.15
        elif signal_strength == 'WEAK':
            effective_max *= 0.8
        
        # Never exceed absolute max
        effective_max = min(effective_max, limits['ABSOLUTE_MAX'])
        
        # Check spread
        if spread_points > effective_max:
            self.stats['blocked'] += 1
            regime_key = f"{symbol}_{market_regime}"
            self.stats['blocked_by_regime'][regime_key] = \
                self.stats['blocked_by_regime'].get(regime_key, 0) + 1
            
            reason = (
                f"Spread too wide: {spread_points:.2f} pts (${spread_dollars:.2f}) > "
                f"{effective_max:.2f} pts max"
            )
            
            self.logger.debug(f"🚫 [SPREAD BLOCKED] {symbol}: {reason}")
            
            return SpreadDecision(
                can_trade=False,
                reason=reason,
                spread_info=spread_info,
                effective_max=effective_max,
                regime=market_regime
            )
        
        # Check cost/benefit
        if expected_move is not None and expected_move > 0:
            spread_to_move_ratio = spread_points / expected_move
            
            if spread_to_move_ratio > 0.20:
                self.stats['blocked'] += 1
                reason = f"Spread cost too high: {spread_points:.2f} pts is {spread_to_move_ratio*100:.1f}% of expected {expected_move:.2f} pt move"
                self.logger.debug(f"🚫 [SPREAD BLOCKED] {symbol}: {reason}")
                return SpreadDecision(
                    can_trade=False,
                    reason=reason,
                    spread_info=spread_info,
                    effective_max=effective_max,
                    regime=market_regime
                )
        
        # All checks passed
        self.stats['allowed'] += 1
        self.logger.debug(f"✅ [SPREAD OK] {symbol}: {spread_points:.2f} pts")
        
        return SpreadDecision(
            can_trade=True,
            reason="Spread acceptable",
            spread_info=spread_info,
            effective_max=effective_max,
            regime=market_regime
        )
    
    def _get_tick_value(self, symbol: str) -> float:
        """Get tick value for symbol"""
        defaults = {
            'MNQ': 0.50,
            'MES': 1.25
        }
        return defaults.get(symbol, 1.0)
    
    def _track_spread(self, symbol: str, spread_points: float):
        """Track spread for statistics"""
        if symbol not in self.recent_spreads:
            self.recent_spreads[symbol] = []
        
        self.recent_spreads[symbol].append(spread_points)
        
        if len(self.recent_spreads[symbol]) > self.max_recent_spreads:
            self.recent_spreads[symbol].pop(0)
        
        avg = sum(self.recent_spreads[symbol]) / len(self.recent_spreads[symbol])
        self.stats['avg_spread_by_symbol'][symbol] = avg
    
    def get_statistics(self) -> dict:
        """Get spread manager statistics"""
        total = self.stats['total_checks']
        if total == 0:
            return self.stats.copy()
        
        stats = self.stats.copy()
        stats['allow_rate_pct'] = (self.stats['allowed'] / total) * 100
        stats['block_rate_pct'] = (self.stats['blocked'] / total) * 100
        return stats
    
    def log_statistics(self):
        """Log current statistics"""
        stats = self.get_statistics()
        
        self.logger.info("=" * 70)
        self.logger.info("📊 [SPREAD MANAGER STATS]")
        self.logger.info(f"  Checks: {stats['total_checks']}")
        self.logger.info(f"  ✅ Allowed: {stats['allowed']} ({stats.get('allow_rate_pct', 0):.1f}%)")
        self.logger.info(f"  ❌ Blocked: {stats['blocked']} ({stats.get('block_rate_pct', 0):.1f}%)")
        
        if self.stats['avg_spread_by_symbol']:
            self.logger.info(f"  Avg Spreads:")
            for symbol, avg in self.stats['avg_spread_by_symbol'].items():
                self.logger.info(f"     {symbol}: {avg:.3f} points")
        
        self.logger.info("=" * 70)
