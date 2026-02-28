"""
MNQ Trading Bot - Adaptive Parameters
=====================================
Parameters that automatically adjust based on market state.

TRENDING: Wide SL, High TP, Aggressive trailing
RANGING: Tight SL, Quick TP, Fast exits
VOLATILE: Extra wide SL, Conservative TP, or NO TRADE

This makes the bot respond intelligently to different market conditions.
"""

from dataclasses import dataclass
from typing import Optional
import json
import os
import logging

from core.market_state import MarketState, StateInfo
from config.settings import ACTIVE_SYMBOL, BASE_PARAMS_BY_SYMBOL


@dataclass
class TradingParams:
    """Trading parameters for a specific market state"""
    # Stop Loss
    stop_loss_points: float
    
    # Take Profit
    take_profit_points: float
    
    # Breakeven
    breakeven_trigger: float
    breakeven_buffer: float
    
    # Trailing
    trailing_trigger: float
    trailing_distance: float
    
    # Position sizing
    position_size_multiplier: float  # 0.0 to 1.5
    
    # Description
    state_name: str
    
    def __str__(self):
        return (f"{self.state_name}: SL={self.stop_loss_points}, "
                f"TP={self.take_profit_points}, Size={self.position_size_multiplier}x")


class AdaptiveParams:
    """
    Provides trading parameters adapted to current market state.
    
    Each market state has its own optimized parameters.
    """
    
    def __init__(self, logger: logging.Logger):
        self.logger = logger
        
        # Load base parameters from optimization file
        self.base_params = self._load_optimized_params()
        
        # Define state-specific adjustments
        self._define_state_params()
        self._validate_params()
        
    def _load_optimized_params(self) -> dict:
        """Load base parameters for the active symbol from BASE_PARAMS_BY_SYMBOL."""
        params = BASE_PARAMS_BY_SYMBOL.get(ACTIVE_SYMBOL)
        if params:
            self.logger.info(
                f"Base params for {ACTIVE_SYMBOL}: "
                f"SL={params['stop_loss_points']}, TP={params['take_profit_points']}, "
                f"BE={params['breakeven_trigger']}, "
                f"Trail={params['trailing_trigger']}/{params['trailing_distance']}"
            )
            return dict(params)  # return a copy
        # Fallback (should never hit with MNQ/MES defined above)
        self.logger.warning(f"No BASE_PARAMS_BY_SYMBOL entry for {ACTIVE_SYMBOL}, using defaults")
        return {
            'stop_loss_points': 20,
            'take_profit_points': 40,
            'breakeven_trigger': 12,
            'breakeven_buffer': 2,
            'trailing_trigger': 20,
            'trailing_distance': 10,
        }
        
    def _define_state_params(self):
        """Define parameters for each market state"""
        
        base = self.base_params
        
        # TRENDING UP - Wide SL, High TP, Let winners run
        self.trending_up_params = TradingParams(
            stop_loss_points=base['stop_loss_points'] * 1.2,      # 20% wider
            take_profit_points=base['take_profit_points'] * 1.4,  # 40% higher
            breakeven_trigger=base['breakeven_trigger'] * 1.3,    # Later breakeven
            breakeven_buffer=base['breakeven_buffer'],
            trailing_trigger=base['trailing_trigger'] * 1.2,      # Later trailing
            trailing_distance=base['trailing_distance'] * 1.3,    # Wider trail
            position_size_multiplier=1.0,
            state_name="TRENDING_UP"
        )
        
        # TRENDING DOWN - Wide SL, High TP, Let winners run
        self.trending_down_params = TradingParams(
            stop_loss_points=base['stop_loss_points'] * 1.2,
            take_profit_points=base['take_profit_points'] * 1.4,
            breakeven_trigger=base['breakeven_trigger'] * 1.3,
            breakeven_buffer=base['breakeven_buffer'],
            trailing_trigger=base['trailing_trigger'] * 1.2,
            trailing_distance=base['trailing_distance'] * 1.3,
            position_size_multiplier=1.0,
            state_name="TRENDING_DOWN"
        )
        
        # RANGING - Tight SL, Quick TP, Scalp mode
        self.ranging_params = TradingParams(
            stop_loss_points=base['stop_loss_points'] * 0.8,      # 20% tighter
            take_profit_points=base['take_profit_points'] * 0.6,  # 40% lower (quick profits)
            breakeven_trigger=base['breakeven_trigger'] * 0.7,    # Earlier breakeven
            breakeven_buffer=base['breakeven_buffer'],
            trailing_trigger=base['trailing_trigger'] * 0.7,      # Earlier trailing
            trailing_distance=base['trailing_distance'] * 0.7,    # Tighter trail
            position_size_multiplier=0.8,                         # Reduced size
            state_name="RANGING"
        )
        
        # VOLATILE - Extra wide SL, Conservative, Small size
        self.volatile_params = TradingParams(
            stop_loss_points=base['stop_loss_points'] * 1.5,      # 50% wider
            take_profit_points=base['take_profit_points'] * 0.8,  # Conservative TP
            breakeven_trigger=base['breakeven_trigger'] * 0.8,    # Early protection
            breakeven_buffer=base['breakeven_buffer'] * 2,        # Bigger buffer
            trailing_trigger=base['trailing_trigger'] * 0.8,      # Earlier trailing
            trailing_distance=base['trailing_distance'] * 1.5,    # Much wider trail
            position_size_multiplier=0.3,                         # Very small size!
            state_name="VOLATILE"
        )
        
        # NO TRADE - Don't trade but define anyway
        self.no_trade_params = TradingParams(
            stop_loss_points=base['stop_loss_points'],
            take_profit_points=base['take_profit_points'],
            breakeven_trigger=base['breakeven_trigger'],
            breakeven_buffer=base['breakeven_buffer'],
            trailing_trigger=base['trailing_trigger'],
            trailing_distance=base['trailing_distance'],
            position_size_multiplier=0.0,  # No position!
            state_name="NO_TRADE"
        )
        
        # DEFAULT/UNKNOWN
        self.default_params = TradingParams(
            stop_loss_points=base['stop_loss_points'],
            take_profit_points=base['take_profit_points'],
            breakeven_trigger=base['breakeven_trigger'],
            breakeven_buffer=base['breakeven_buffer'],
            trailing_trigger=base['trailing_trigger'],
            trailing_distance=base['trailing_distance'],
            position_size_multiplier=0.7,  # Reduced until state known
            state_name="DEFAULT"
        )
        
    def _validate_params(self):
        """Log CRITICAL/WARNING for any param set with invalid SL/TP/BE bounds."""
        all_params = [
            self.trending_up_params, self.trending_down_params,
            self.ranging_params, self.volatile_params,
            self.no_trade_params, self.default_params,
        ]
        for p in all_params:
            if p.stop_loss_points <= 0:
                self.logger.critical(
                    f"[PARAMS] {p.state_name}: SL={p.stop_loss_points:.1f} <= 0!")
            if p.take_profit_points <= p.stop_loss_points:
                self.logger.critical(
                    f"[PARAMS] {p.state_name}: TP={p.take_profit_points:.1f} "
                    f"<= SL={p.stop_loss_points:.1f} — invalid R:R!")
            if p.breakeven_trigger >= p.take_profit_points:
                self.logger.warning(
                    f"[PARAMS] {p.state_name}: BE trigger={p.breakeven_trigger:.1f} "
                    f">= TP={p.take_profit_points:.1f} — BE never reached before TP")

    def get_params(self, market_state: Optional[StateInfo] = None) -> TradingParams:
        """
        Get trading parameters for current market state.
        
        Args:
            market_state: Current market state info
            
        Returns:
            TradingParams adapted to the state
        """
        if market_state is None:
            self.logger.info(f"📊 Using DEFAULT params (no state)")
            return self.default_params
            
        state = market_state.state
        
        if state == MarketState.TRENDING_UP:
            params = self.trending_up_params
        elif state == MarketState.TRENDING_DOWN:
            params = self.trending_down_params
        elif state == MarketState.RANGING:
            params = self.ranging_params
        elif state == MarketState.VOLATILE:
            params = self.volatile_params
        elif state == MarketState.NO_TRADE:
            params = self.no_trade_params
        else:
            params = self.default_params

        self.logger.info(f"Adaptive Params [{ACTIVE_SYMBOL}]: {params}")

        return params
        
    def get_params_comparison(self) -> str:
        """Get a comparison table of all state parameters"""
        lines = [
            "=" * 70,
            "ADAPTIVE PARAMETERS BY MARKET STATE",
            "=" * 70,
            f"{'State':<15} {'SL':>8} {'TP':>8} {'BE':>8} {'Trail':>10} {'Size':>8}",
            "-" * 70
        ]
        
        for params in [self.trending_up_params, self.trending_down_params,
                      self.ranging_params, self.volatile_params, 
                      self.no_trade_params, self.default_params]:
            lines.append(
                f"{params.state_name:<15} "
                f"{params.stop_loss_points:>8.1f} "
                f"{params.take_profit_points:>8.1f} "
                f"{params.breakeven_trigger:>8.1f} "
                f"{params.trailing_trigger:>5.1f}/{params.trailing_distance:<4.1f} "
                f"{params.position_size_multiplier:>7.1f}x"
            )
            
        lines.append("=" * 70)
        return "\n".join(lines)

