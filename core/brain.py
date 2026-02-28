"""
MNQ Trading Bot - Brain Controller
==================================
The central intelligence that coordinates all systems.

Components Managed:
- Market State Detection
- Signal Scoring  
- Adaptive Parameters
- Trading Filters
- Protection Mechanisms
- Memory System
- Trade Journal
- Risk Budget
- Smart Logging

This is the "brain" that makes intelligent trading decisions.
"""

from dataclasses import dataclass
from typing import List, Optional, Tuple
import logging
from datetime import datetime

# Import all components
from core.market_state import MarketStateManager, MarketState, StateInfo
from core.signal_scorer import SignalScorer, SignalScore
from core.adaptive_params import AdaptiveParams, TradingParams
from core.trading_filters import TradingFilters, FilterResult
from core.protection_manager import ProtectionManager, ProtectionStatus
from core.memory import Memory, TradeMemory
from core.trade_journal import TradeJournal
from core.risk_budget import RiskBudget
from core.smart_logger import SmartLogger


@dataclass
class TradeDecision:
    """Final decision from the brain"""
    should_trade: bool
    signal: Optional[str]  # "LONG", "SHORT", or None
    confidence_score: int  # 0-100
    position_size: float  # 0.0 to 1.0
    params: Optional[TradingParams]
    market_state: Optional[StateInfo]
    reasons: List[str]


class Brain:
    """
    The central trading intelligence.
    
    Coordinates all components to make intelligent,
    protected, and adaptive trading decisions.
    """
    
    def __init__(self, logger: logging.Logger, starting_balance: float = 10000.0, fast_mode: bool = False, symbol: str = 'MNQ'):
        self.logger = logger
        self.starting_balance = starting_balance
        self.fast_mode = fast_mode
        
        # Initialize all components
        mode_str = "FAST MODE" if fast_mode else "FULL MODE"
        self.logger.info(f"🧠 Initializing Brain Controller ({mode_str})...")
        
        # Core analysis
        self.market_state = MarketStateManager(logger)
        self.signal_scorer = SignalScorer(logger)
        self.adaptive_params = AdaptiveParams(logger)
        
        # Protection systems
        self.trading_filters = TradingFilters(logger)
        self.protection = ProtectionManager(logger, starting_balance)
        self.risk_budget = RiskBudget(starting_balance, logger=logger, symbol=symbol)
        
        # Memory and logging
        self.memory = Memory(logger=logger)
        self.journal = TradeJournal()
        self.smart_log = SmartLogger()
        
        # =========================================
        # POSITION SIZING CONFIG
        # =========================================
        self.MIN_POSITION_SIZE = 0.25      # Never go below 25%
        self.SMOOTHING_FACTOR = 0.3        # 30% new, 70% previous
        self.previous_position_size = 0.5  # Start at 50%
        
        # Caps by market state
        self.STATE_SIZE_CAPS = {
            MarketState.TRENDING_UP: 1.0,    # Full size OK
            MarketState.TRENDING_DOWN: 1.0,  # Full size OK
            MarketState.RANGING: 0.6,        # Max 60% in range
            MarketState.VOLATILE: 0.25,      # Max 25% in volatile
            MarketState.NO_TRADE: 0.0,       # No trading
            MarketState.UNKNOWN: 0.3,        # Conservative
        }
        
        # State
        self.current_state: Optional[StateInfo] = None
        self.last_decision_time = None
        
        self.logger.info("🧠 Brain initialized with all components")
        self.logger.info(self.adaptive_params.get_params_comparison())
        
    def analyze_market(self, bars: List) -> StateInfo:
        """
        Analyze current market conditions.
        
        Updates internal state and returns analysis.
        """
        self.current_state = self.market_state.analyze(bars)
        return self.current_state
        
    def evaluate_signal(self, signal: str, bars: List,
                        smc_score: Optional[int] = None) -> TradeDecision:
        """
        Evaluate a trading signal through all systems.

        Fast mode: 5 core checks only (speed priority)
        Full mode: 14 comprehensive checks (safety priority)

        Args:
            signal:    "LONG" or "SHORT"
            bars:      Recent price bars
            smc_score: Score from SmartMoneyEngine (optional).
                       When provided, used directly in fast mode instead
                       of the hardcoded 75 fallback.

        Returns:
            TradeDecision with final verdict
        """
        if self.fast_mode:
            return self._evaluate_signal_fast(signal, bars, smc_score)
        
        reasons = []
        self.last_decision_time = datetime.now()
        
        # 1. Check market state — always re-analyze so state stays current
        self.current_state = self.market_state.analyze(bars)
        state_info = self.current_state
        reasons.append(f"Market: {state_info.state.value} ({state_info.confidence:.0f}%)")
        
        # 2. Check protections
        protection_status = self.protection.check_all_protections(
            current_price=bars[-1].close if bars else 0,
            bars=bars
        )
        
        if not protection_status.trading_allowed:
            reasons.extend(protection_status.reasons)
            return TradeDecision(
                should_trade=False,
                signal=None,
                confidence_score=0,
                position_size=0.0,
                params=None,
                market_state=state_info,
                reasons=reasons
            )
            
        # 3. Check trading filters
        filters_ok, filter_results = self.trading_filters.check_all_filters()
        
        if not filters_ok:
            blocked_filters = [f for f in filter_results if not f.allowed]
            reasons.extend([f.reason for f in blocked_filters])
            return TradeDecision(
                should_trade=False,
                signal=None,
                confidence_score=0,
                position_size=0.0,
                params=None,
                market_state=state_info,
                reasons=reasons
            )
            
        # 4. Check if market state allows trading
        can_trade, state_reason = self.market_state.should_trade()
        if not can_trade:
            reasons.append(state_reason)
            return TradeDecision(
                should_trade=False,
                signal=None,
                confidence_score=0,
                position_size=0.0,
                params=None,
                market_state=state_info,
                reasons=reasons
            )
        
        # 4b. Enhanced regime check (quiet/choppy - skip bad conditions)
        can_trade, regime_reason = self.market_state.should_trade_in_regime(state_info)
        if not can_trade:
            reasons.append(regime_reason)
            self._log_no_trade(signal, 0, state_info, reasons)
            return TradeDecision(
                should_trade=False,
                signal=None,
                confidence_score=0,
                position_size=0.0,
                params=None,
                market_state=state_info,
                reasons=reasons
            )
            
        # 5. Check signal direction alignment
        preferred_direction = self.market_state.get_preferred_direction()
        if preferred_direction and signal != preferred_direction:
            # Counter-trend - allow but warn
            reasons.append(f"⚠️ Counter-trend signal ({signal} in {state_info.state.value})")
            
        # 6. Score the signal
        score = self.signal_scorer.score_signal(signal, bars, state_info)
        reasons.append(f"Signal Score: {score.total_score}/100 ({score.recommendation})")
        
        # 7. Check if signal meets minimum quality
        should_take, take_reason = self.signal_scorer.should_take_signal(score)
        if not should_take:
            reasons.append(take_reason)
            self._log_no_trade(signal, score.total_score, state_info, reasons)
            return TradeDecision(
                should_trade=False,
                signal=None,
                confidence_score=score.total_score,
                position_size=0.0,
                params=None,
                market_state=state_info,
                reasons=reasons
            )
            
        # 8. Check risk budget
        can_trade, budget_reason = self.risk_budget.can_trade()
        if not can_trade:
            reasons.append(f"💰 {budget_reason}")
            self._log_no_trade(signal, score.total_score, state_info, reasons)
            return TradeDecision(
                should_trade=False,
                signal=None,
                confidence_score=score.total_score,
                position_size=0.0,
                params=None,
                market_state=state_info,
                reasons=reasons
            )
            
        # 9. Check memory - should we pause?
        should_pause, pause_reason = self.memory.should_pause()
        if should_pause:
            reasons.append(f"🧠 Memory: {pause_reason}")
            self._log_no_trade(signal, score.total_score, state_info, reasons)
            return TradeDecision(
                should_trade=False,
                signal=None,
                confidence_score=score.total_score,
                position_size=0.0,
                params=None,
                market_state=state_info,
                reasons=reasons
            )
            
        # 10. Get adaptive parameters
        params = self.adaptive_params.get_params(state_info)
        
        # 11. Calculate position size (multi-factor with smoothing)
        final_size = self._calculate_position_size(
            score=score,
            params=params,
            state_info=state_info
        )
        
        reasons.append(f"Position Size: {final_size:.0%}")
        
        # 12. Get filter results for logging
        passed_filters = [f.filter_name for f in filter_results if f.allowed]
        failed_filters = [f.filter_name for f in filter_results if not f.allowed]
        
        # 13. Log decision with smart logger
        self.smart_log.log_decision(
            decision="TRADE",
            signal=signal,
            score=score.total_score,
            reasons=reasons,
            market_state=state_info.state.value,
            params={
                'stop_loss': params.stop_loss_points,
                'take_profit': params.take_profit_points,
                'breakeven': params.breakeven_trigger,
                'trailing': params.trailing_trigger
            },
            filters_passed=passed_filters,
            filters_failed=failed_filters,
            position_size=final_size
        )
        
        # 14. Final decision
        self.logger.info("=" * 50)
        self.logger.info(f"🧠 BRAIN DECISION: ✅ {signal}")
        self.logger.info(f"   Score: {score.total_score}/100")
        self.logger.info(f"   State: {state_info.state.value}")
        self.logger.info(f"   Size: {final_size:.0%}")
        self.logger.info(f"   Params: SL={params.stop_loss_points:.0f}, TP={params.take_profit_points:.0f}")
        self.logger.info("=" * 50)
        
        return TradeDecision(
            should_trade=True,
            signal=signal,
            confidence_score=score.total_score,
            position_size=final_size,
            params=params,
            market_state=state_info,
            reasons=reasons
        )
        
    def _log_no_trade(self, signal: str, score: int, state: StateInfo, reasons: List[str]):
        """Log when signal is rejected"""
        self.smart_log.log_decision(
            decision="NO_TRADE",
            signal=signal,
            score=score,
            reasons=reasons,
            market_state=state.state.value if state else "UNKNOWN",
            params={},
            filters_passed=[],
            filters_failed=[],
            position_size=0
        )
        
    def _calculate_position_size(self, score: SignalScore, params: TradingParams,
                                  state_info: StateInfo) -> float:
        """
        Calculate position size with multiple factors, smoothing, and caps.
        
        Factors:
        1. Signal quality (score)
        2. Market state multiplier
        3. Protection modifier (circuit breakers)
        4. Memory modifier (win/loss streak)
        5. Risk budget cap
        6. State-based cap
        7. Smoothing (prevents sharp jumps)
        8. Minimum floor
        """
        # =========================================
        # STEP 1: Calculate raw size from all factors
        # =========================================
        base_size = score.position_multiplier  # From signal quality
        state_mult = params.position_size_multiplier  # From market state
        protection_mult = self.protection.get_position_size_modifier()  # From protections
        memory_mult = self.memory.get_position_size_modifier()  # From memory
        budget_size = self.risk_budget.get_position_size(params.stop_loss_points)  # From budget
        
        # Combine multiplicative factors
        raw_size = base_size * state_mult * protection_mult * memory_mult
        
        # =========================================
        # STEP 2: Apply state-based cap
        # =========================================
        state_cap = self.STATE_SIZE_CAPS.get(state_info.state, 0.5)
        capped_size = min(raw_size, state_cap)
        
        # =========================================
        # STEP 3: Apply budget cap
        # =========================================
        budget_capped = min(capped_size, budget_size)
        
        # =========================================
        # STEP 4: Apply smoothing (prevent sharp jumps)
        # =========================================
        smoothed_size = (
            (1 - self.SMOOTHING_FACTOR) * self.previous_position_size +
            self.SMOOTHING_FACTOR * budget_capped
        )
        
        # =========================================
        # STEP 5: Apply minimum floor
        # =========================================
        final_size = max(self.MIN_POSITION_SIZE, smoothed_size)
        final_size = min(1.0, final_size)  # Cap at 100%
        
        # =========================================
        # STEP 6: Log detailed breakdown
        # =========================================
        prev_size_for_log = self.previous_position_size
        self.logger.info("─" * 50)
        self.logger.info("📊 POSITION SIZE CALCULATION:")
        self.logger.info(f"   Base (signal):     {base_size:.2f}")
        self.logger.info(f"   × State mult:      {state_mult:.2f}")
        self.logger.info(f"   × Protection:      {protection_mult:.2f}")
        self.logger.info(f"   × Memory:          {memory_mult:.2f}")
        self.logger.info(f"   = Raw size:        {raw_size:.2f}")
        self.logger.info(f"   State cap ({state_info.state.value}): {state_cap:.2f}")
        self.logger.info(f"   → After cap:       {capped_size:.2f}")
        self.logger.info(f"   Budget cap:        {budget_size:.2f}")
        self.logger.info(f"   → After budget:    {budget_capped:.2f}")
        self.logger.info(f"   Previous size:     {prev_size_for_log:.2f}")
        self.logger.info(f"   Smoothing ({self.SMOOTHING_FACTOR}):   {smoothed_size:.2f}")
        self.logger.info(f"   Min floor:         {self.MIN_POSITION_SIZE:.2f}")
        self.logger.info(f"   ════════════════════════════")
        self.logger.info(f"   📈 FINAL SIZE:     {final_size:.0%}")
        self.logger.info("─" * 50)
        
        # =========================================
        # STEP 7: Update previous size for next calculation
        # =========================================
        self.previous_position_size = final_size
        
        return final_size
    
    def _evaluate_signal_fast(self, signal: str, bars: List,
                              smc_score: Optional[int] = None) -> TradeDecision:
        """
        FAST MODE: Simplified evaluation for MNQ/MES speed.
        5 critical checks + optional SMC score instead of hardcoded 75.
        """
        reasons = []
        self.last_decision_time = datetime.now()
        
        # 1. Market state — always re-analyze so state stays current
        self.current_state = self.market_state.analyze(bars)
        state_info = self.current_state
        reasons.append(f"State: {state_info.state.value}")
        
        # 2. Check if state allows trading
        can_trade, state_reason = self.market_state.should_trade()
        if not can_trade:
            reasons.append(state_reason)
            return TradeDecision(False, None, 0, 0.0, None, state_info, reasons)
        
        # 2b. Enhanced regime check (quiet/choppy)
        can_trade, regime_reason = self.market_state.should_trade_in_regime(state_info)
        if not can_trade:
            reasons.append(regime_reason)
            return TradeDecision(False, None, 0, 0.0, None, state_info, reasons)
        
        # 3. Risk budget
        can_trade, budget_reason = self.risk_budget.can_trade()
        if not can_trade:
            reasons.append(f"Budget: {budget_reason}")
            return TradeDecision(False, None, 0, 0.0, None, state_info, reasons)
        
        # 4. Memory - loss streak check only
        if self.memory.current_streak <= -3:
            reasons.append(f"Loss streak: {abs(self.memory.current_streak)}")
            return TradeDecision(False, None, 0, 0.0, None, state_info, reasons)

        # 4b. Volume sanity check — block very-low-volume signals even in fast mode
        if bars and len(bars) >= 20:
            last_bar = bars[-1]
            vols = [b.volume for b in bars[-20:]
                    if hasattr(b, 'volume') and b.volume and b.volume > 0]
            if vols:
                avg_vol = sum(vols) / len(vols)
                last_vol = getattr(last_bar, 'volume', 0) or 0
                if avg_vol > 0 and last_vol < avg_vol * 0.25:
                    reasons.append(
                        f"Volume too low: {last_vol:.0f} < 25% of avg {avg_vol:.0f}"
                    )
                    return TradeDecision(False, None, 0, 0.0, None, state_info, reasons)

        # 5. Get params and position size
        params = self.adaptive_params.get_params(state_info)
        
        # Simple position size: state multiplier only
        final_size = params.position_size_multiplier
        final_size = max(0.25, min(1.0, final_size))
        
        reasons.append(f"Size: {final_size:.0%}")
        
        # Use the SMC engine score when available; fall back to signal scorer;
        # absolute last resort is 65 (reflects a medium-quality SMC signal).
        if smc_score is not None:
            confidence_score = smc_score
        else:
            try:
                scored = self.signal_scorer.score_signal(signal, bars, state_info)
                confidence_score = scored.total_score
            except Exception as e:
                self.logger.warning(
                    f"[BRAIN] SignalScorer error in fast mode: {e} — using fallback score 65")
                confidence_score = 65

        self.logger.info(
            f"⚡ FAST DECISION: {signal} | State: {state_info.state.value}"
            f" | Score: {confidence_score} | Size: {final_size:.0%}"
        )

        return TradeDecision(
            should_trade=True,
            signal=signal,
            confidence_score=confidence_score,
            position_size=final_size,
            params=params,
            market_state=state_info,
            reasons=reasons
        )
        
    def record_trade_result(self, pnl_points: float, pnl_dollars: float,
                           direction: str = "", entry_price: float = 0,
                           exit_price: float = 0, exit_reason: str = "",
                           signal_score: int = 0, duration_bars: int = 0):
        """Record completed trade for learning across all systems"""
        
        # Record in protection manager
        self.protection.record_trade(pnl_points, pnl_dollars)
        
        # Record in trading filters
        self.trading_filters.record_trade(pnl_dollars)
        
        # Record in risk budget
        self.risk_budget.record_trade(pnl_dollars)
        
        # Record in memory
        trade_memory = TradeMemory(
            timestamp=datetime.now(),
            direction=direction,
            entry_price=entry_price,
            exit_price=exit_price,
            pnl_points=pnl_points,
            pnl_dollars=pnl_dollars,
            signal_score=signal_score,
            market_state=self.current_state.state.value if self.current_state else "UNKNOWN",
            exit_reason=exit_reason,
            duration_bars=duration_bars
        )
        self.memory.remember_trade(trade_memory)
        
        # End journal entry
        self.journal.end_trade(exit_price, exit_reason)
        
        # Log exit
        self.smart_log.log_exit(
            direction=direction,
            entry=entry_price,
            exit_price=exit_price,
            reason=exit_reason,
            pnl_points=pnl_points,
            pnl_dollars=pnl_dollars
        )
        
    def start_trade_journal(self, direction: str, entry_price: float,
                           signal_score: int, position_size: float,
                           params: TradingParams):
        """Start tracking a trade in the journal"""
        self.journal.start_trade(
            direction=direction,
            entry_price=entry_price,
            market_state=self.current_state.state.value if self.current_state else "UNKNOWN",
            signal_score=signal_score,
            position_size=position_size,
            sl=params.stop_loss_points,
            tp=params.take_profit_points,
            be_trigger=params.breakeven_trigger,
            trail_trigger=params.trailing_trigger,
            atr=self.current_state.atr if self.current_state else 0,
            trend_strength=self.current_state.trend_strength if self.current_state else 0
        )
        
        # Log entry
        self.smart_log.log_entry(
            direction=direction,
            price=entry_price,
            score=signal_score,
            sl=entry_price - params.stop_loss_points if direction == "LONG" else entry_price + params.stop_loss_points,
            tp=entry_price + params.take_profit_points if direction == "LONG" else entry_price - params.take_profit_points,
            size=position_size
        )
        
    def update_trade_journal(self, current_price: float):
        """Update journal with current price for MFE/MAE tracking"""
        self.journal.update_trade(current_price)
        
    def reset_daily(self):
        """Reset daily counters"""
        self.protection.reset_daily()
        self.trading_filters.reset_daily()
        self.risk_budget._check_day_reset()
        self.logger.info("🔄 Brain: Daily reset complete")
        
    def get_full_status(self) -> str:
        """Get comprehensive status report"""
        lines = [
            "=" * 60,
            "🧠 BRAIN STATUS REPORT",
            "=" * 60,
            "",
            "📊 MARKET STATE:",
        ]
        
        if self.current_state:
            stability = self.market_state.get_state_stability()
            lines.extend([
                f"   State: {self.current_state.state.value}",
                f"   Confidence: {self.current_state.confidence:.0f}%",
                f"   Stability: {stability:.0f}%",
                f"   ATR: {self.current_state.atr:.1f}",
                f"   Trend: {self.current_state.trend_strength:.0f}%",
                f"   Direction: {self.current_state.direction_bias}",
            ])
        else:
            lines.append("   State: Unknown (no data)")
            
        lines.append("")
        lines.append(self.risk_budget.get_status_report())
        lines.append("")
        lines.append(self.memory.get_summary())
        lines.append("")
        lines.append(self.protection.get_status_report())
        lines.append("")
        lines.append(self.trading_filters.get_status_report())
        lines.append("")
        lines.append(self.journal.get_summary_report())
        
        return "\n".join(lines)
        
    def emergency_stop(self, reason: str = "Manual"):
        """Activate emergency stop"""
        self.protection.activate_emergency_stop(reason)
        
    def resume_trading(self):
        """Deactivate emergency stop"""
        self.protection.deactivate_emergency_stop()


# Quick test
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("TEST")
    
    brain = Brain(logger, starting_balance=10000)
    print(brain.get_full_status())

