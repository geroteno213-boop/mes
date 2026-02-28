"""
MNQ Trading Bot - Daily Risk Budget
===================================
Manages daily risk allocation to prevent catastrophic losses.

Features:
- Daily loss limit (stops trading when exceeded)
- Risk per trade calculation
- Dynamic budget based on performance
- Automatic reset at day start
"""

from dataclasses import dataclass
from datetime import datetime, time
from typing import Optional, Tuple
import json
import os

from config.settings import get_point_value


@dataclass
class BudgetStatus:
    """Current budget status"""
    daily_budget: float
    used: float
    remaining: float
    percent_used: float
    trades_allowed: bool
    reason: str


class RiskBudget:
    """
    Daily risk budget manager.
    
    The bot gets a "budget" at the start of each day.
    When the budget runs out, trading stops.
    """
    
    def __init__(self,
                 account_balance: float = 10000.0,
                 daily_risk_percent: float = 3.0,
                 max_risk_per_trade_percent: float = 1.0,
                 logger=None,
                 symbol: str = 'MNQ'):
        """
        Initialize risk budget.
        
        Args:
            account_balance: Total account balance
            daily_risk_percent: Max daily loss as % of account (default 3%)
            max_risk_per_trade_percent: Max risk per trade as % of account
        """
        self.logger = logger
        self.account_balance = account_balance
        self.daily_risk_percent = daily_risk_percent
        self.max_risk_per_trade_percent = max_risk_per_trade_percent
        self.point_value = get_point_value(symbol)  # $2 MNQ, $5 MES
        
        # Calculate daily budget in dollars
        self.daily_budget = account_balance * (daily_risk_percent / 100)
        self.max_risk_per_trade = account_balance * (max_risk_per_trade_percent / 100)
        
        # Tracking
        self.daily_loss = 0.0
        self.daily_profit = 0.0
        self.trades_today = 0
        self.session_date = datetime.now().date()
        
        # Limits
        self.MAX_TRADES_PER_DAY = 6
        self.CONSECUTIVE_LOSS_LIMIT = 3
        self.consecutive_losses = 0
        
        # State file
        self.state_file = "data/risk_budget_state.json"
        self._load_state()
        
        if self.logger:
            self.logger.info(f"💰 Risk Budget initialized:")
            self.logger.info(f"   Daily budget: ${self.daily_budget:.2f} ({daily_risk_percent}%)")
            self.logger.info(f"   Max per trade: ${self.max_risk_per_trade:.2f}")
            
    def check_budget(self) -> BudgetStatus:
        """Check current budget status"""
        # Auto-reset if new day
        self._check_day_reset()
        
        net_pnl = self.daily_profit - self.daily_loss
        remaining = self.daily_budget - self.daily_loss
        percent_used = (self.daily_loss / self.daily_budget * 100) if self.daily_budget > 0 else 0
        
        # Determine if trading allowed
        trades_allowed = True
        reason = "OK"
        
        if remaining <= 0:
            trades_allowed = False
            reason = f"Daily budget exhausted (${self.daily_budget:.2f} lost)"
            
        elif percent_used >= 80:
            trades_allowed = False
            reason = f"Near budget limit ({percent_used:.0f}% used)"
            
        elif self.trades_today >= self.MAX_TRADES_PER_DAY:
            trades_allowed = False
            reason = f"Max trades reached ({self.trades_today}/{self.MAX_TRADES_PER_DAY})"
            
        elif self.consecutive_losses >= self.CONSECUTIVE_LOSS_LIMIT:
            trades_allowed = False
            reason = f"Consecutive loss limit ({self.consecutive_losses} losses)"
            
        return BudgetStatus(
            daily_budget=self.daily_budget,
            used=self.daily_loss,
            remaining=remaining,
            percent_used=percent_used,
            trades_allowed=trades_allowed,
            reason=reason
        )
        
    def can_trade(self) -> Tuple[bool, str]:
        """Simple check if trading is allowed"""
        status = self.check_budget()
        return status.trades_allowed, status.reason
        
    def get_position_size(self, stop_loss_points: float) -> float:
        """
        Calculate position size based on risk budget.
        
        Args:
            stop_loss_points: Distance to stop loss in points
            
        Returns:
            Number of contracts (can be fractional for sizing)
        """
        if stop_loss_points <= 0:
            return 0.5  # Minimum
            
        # Dollar risk per contract — uses symbol-specific point value (MNQ=$2, MES=$5)
        dollar_risk = stop_loss_points * self.point_value
        
        # How many contracts to risk max_risk_per_trade?
        contracts = self.max_risk_per_trade / dollar_risk
        
        # Adjust based on remaining budget
        remaining = self.daily_budget - self.daily_loss
        remaining_ratio = remaining / self.daily_budget if self.daily_budget > 0 else 0
        
        # Reduce size as budget depletes
        if remaining_ratio < 0.5:
            contracts *= 0.5
        elif remaining_ratio < 0.75:
            contracts *= 0.75
            
        # Reduce after losses
        if self.consecutive_losses >= 2:
            contracts *= 0.5
        elif self.consecutive_losses >= 1:
            contracts *= 0.75
            
        # Clamp to reasonable values
        contracts = max(0.25, min(2.0, contracts))
        
        if self.logger:
            self.logger.debug(f"Position size: {contracts:.2f} (SL={stop_loss_points:.0f}pts, Risk=${dollar_risk * contracts:.2f})")
            
        return contracts
        
    def record_trade(self, pnl_dollars: float):
        """Record completed trade"""
        self.trades_today += 1
        
        if pnl_dollars >= 0:
            self.daily_profit += pnl_dollars
            self.consecutive_losses = 0
        else:
            self.daily_loss += abs(pnl_dollars)
            self.consecutive_losses += 1
            
        self._save_state()
        
        if self.logger:
            status = self.check_budget()
            self.logger.info(f"💰 Budget Update: ${status.remaining:.2f} remaining ({status.percent_used:.0f}% used)")
            
    def _check_day_reset(self):
        """Reset budget if new trading day"""
        today = datetime.now().date()
        
        if today != self.session_date:
            if self.logger:
                self.logger.info("🔄 New trading day - resetting budget")
                
            self.session_date = today
            self.daily_loss = 0.0
            self.daily_profit = 0.0
            self.trades_today = 0
            self.consecutive_losses = 0
            self._save_state()
            
    def update_account_balance(self, new_balance: float):
        """Update account balance (e.g., after deposits/withdrawals)"""
        self.account_balance = new_balance
        self.daily_budget = new_balance * (self.daily_risk_percent / 100)
        self.max_risk_per_trade = new_balance * (self.max_risk_per_trade_percent / 100)
        
        if self.logger:
            self.logger.info(f"💰 Account updated: ${new_balance:.2f}")
            self.logger.info(f"   New daily budget: ${self.daily_budget:.2f}")
            
    def _save_state(self):
        """Save state to file"""
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            state = {
                'session_date': self.session_date.isoformat(),
                'daily_loss': self.daily_loss,
                'daily_profit': self.daily_profit,
                'trades_today': self.trades_today,
                'consecutive_losses': self.consecutive_losses,
                'account_balance': self.account_balance
            }
            with open(self.state_file, 'w') as f:
                json.dump(state, f, indent=2)
        except Exception as e:
            if self.logger:
                self.logger.error(f"Failed to save budget state: {e}")
                
    def _load_state(self):
        """Load state from file"""
        try:
            if os.path.exists(self.state_file):
                with open(self.state_file, 'r') as f:
                    state = json.load(f)
                    
                saved_date = datetime.fromisoformat(state['session_date']).date()
                
                # Only load if same day
                if saved_date == datetime.now().date():
                    self.daily_loss = state['daily_loss']
                    self.daily_profit = state['daily_profit']
                    self.trades_today = state['trades_today']
                    self.consecutive_losses = state['consecutive_losses']
                    self.session_date = saved_date
                    
                    if self.logger:
                        self.logger.info(f"💰 Loaded budget state: ${self.daily_budget - self.daily_loss:.2f} remaining")
        except Exception as e:
            if self.logger:
                self.logger.warning(f"Failed to load budget state: {e}")
                
    def get_status_report(self) -> str:
        """Get formatted status report"""
        status = self.check_budget()
        net = self.daily_profit - self.daily_loss
        
        lines = [
            "═" * 50,
            "💰 RISK BUDGET STATUS",
            "═" * 50,
            f"Account Balance:  ${self.account_balance:.2f}",
            f"Daily Budget:     ${self.daily_budget:.2f} ({self.daily_risk_percent}%)",
            "─" * 50,
            f"Daily Profit:     ${self.daily_profit:+.2f}",
            f"Daily Loss:       ${self.daily_loss:.2f}",
            f"Net P/L:          ${net:+.2f}",
            "─" * 50,
            f"Budget Used:      {status.percent_used:.0f}%",
            f"Budget Remaining: ${status.remaining:.2f}",
            f"Trades Today:     {self.trades_today}/{self.MAX_TRADES_PER_DAY}",
            f"Loss Streak:      {self.consecutive_losses}/{self.CONSECUTIVE_LOSS_LIMIT}",
            "─" * 50,
            f"Status:           {'✅ Can Trade' if status.trades_allowed else '🛑 ' + status.reason}",
            "═" * 50
        ]
        return "\n".join(lines)

