"""
MNQ Trading Bot - Configuration Settings
=========================================
All parameters defined with user - DO NOT CHANGE without approval!
"""

from dataclasses import dataclass
from typing import Dict, Tuple

# =============================================================================
# CONNECTION SETTINGS
# =============================================================================
TWS_HOST = '127.0.0.1'
TWS_PORT = 7496  # Paper: 7497, Live: 7496 ← LIVE MODE!
CLIENT_ID = 1
CONNECTION_TIMEOUT = 20
MAX_RECONNECT_ATTEMPTS = 3

# =============================================================================
# CONTRACT SETTINGS
# =============================================================================
@dataclass
class ContractSpec:
    symbol: str
    exchange: str
    trading_class: str
    multiplier: int
    tick_size: float
    tick_value: float
    point_value: float  # Value per 1 point move
    min_price: int
    max_price: int

CONTRACT_CONFIG: Dict[str, ContractSpec] = {
    'MNQ': ContractSpec(
        symbol='MNQ',
        exchange='CME',  # CME for qualify; trading is GLOBEX
        trading_class='MNQ',
        multiplier=2,
        tick_size=0.25,
        tick_value=0.50,
        point_value=2.0,  # $2 per point
        min_price=15000,
        max_price=35000
    ),
    'MES': ContractSpec(
        symbol='MES',
        exchange='CME',
        trading_class='MES',
        multiplier=5,
        tick_size=0.25,
        tick_value=1.25,
        point_value=5.0,  # $5 per point
        min_price=4000,
        max_price=8000
    )
}

# Active symbol — MNQ is PRIMARY, MES is secondary
ACTIVE_SYMBOL = 'MNQ'
SYMBOL_PRIORITY = ['MNQ', 'MES']  # MNQ first, MES second

# =============================================================================
# BASE PARAMS BY SYMBOL
# Proper per-symbol point values so dollar risk is consistent across contracts.
#   MNQ: $2/point  — Nasdaq micro (faster, more aggressive)
#   MES: $5/point  — S&P micro  (slower, more conservative)
# Target: ~$40 risk / ~$80 reward per trade (2:1 R:R) regardless of symbol.
# =============================================================================
BASE_PARAMS_BY_SYMBOL = {
    'MNQ': {
        # $2/point — target $40 risk, $80 reward
        'stop_loss_points':    20,   # $40 risk
        'take_profit_points':  40,   # $80 reward  (2:1 R:R)
        'breakeven_trigger':   12,   # Move SL to entry after +12 pts
        'breakeven_buffer':     2,   # SL sits at entry +2 pts
        'trailing_trigger':    20,   # Activate trailing after +20 pts (1R)
        'trailing_distance':   10,   # Trail 10 pts behind peak (MNQ moves fast)
    },
    'MES': {
        # $5/point — target $40 risk, $80 reward
        'stop_loss_points':     8,   # $40 risk
        'take_profit_points':  16,   # $80 reward  (2:1 R:R)
        'breakeven_trigger':    5,   # Move SL to entry after +5 pts
        'breakeven_buffer':     1,   # SL sits at entry +1 pt
        'trailing_trigger':     8,   # Activate trailing after +8 pts (1R)
        'trailing_distance':    4,   # Trail 4 pts behind peak
    },
}

# =============================================================================
# REGIME QUALITY (should_trade_in_regime - conservative blocking)
# =============================================================================
# Skip when: RANGING + vol<X + trend<Y + confidence>Z = "too quiet"
REGIME_QUIET_VOL_MAX = 25
REGIME_QUIET_TREND_MAX = 25
REGIME_QUIET_CONFIDENCE_MIN = 65
# Skip when: VOLATILE + transitions>X + no clear direction = "too choppy"
REGIME_CHOPPY_TRANSITIONS = 12
REGIME_CHOPPY_CONSEC_DIFF = 3  # |consec_down - consec_up| < this = choppy

# =============================================================================
# TIMEFRAME SETTINGS
# =============================================================================
TIMEFRAMES = {
    'primary': '1 min',      # Main analysis
    'secondary': '5 mins',   # Trend confirmation
    'tertiary': '15 mins'    # Higher timeframe context
}

# History requirements
MIN_BARS_BEFORE_TRADING = 50
IDEAL_BARS_HISTORY = 100

# =============================================================================
# TRADING HOURS (Israel Time)
# =============================================================================
TRADING_START_HOUR = 1   # 01:00
TRADING_END_HOUR = 23    # 23:59
TRADING_END_MINUTE = 59

# =============================================================================
# ENTRY CONDITIONS
# =============================================================================
@dataclass
class EntryConfig:
    # Trend identification
    swing_lookback: int = 10  # Bars to look for swing high/low
    
    # Break of Structure
    bos_min_move: float = 5.0  # Minimum points for valid BOS
    
    # Order Block
    ob_lookback: int = 20  # Bars to look for OB
    
    # Fair Value Gap
    fvg_min_size: float = 2.0  # Minimum gap size in points
    
    # Impulsive candle
    impulsive_atr_multiplier: float = 1.5  # Candle > ATR * this = impulsive
    
    # Return to zone
    zone_tolerance: float = 3.0  # Points tolerance for zone entry
    
    # Spike filter
    spike_atr_multiplier: float = 2.5  # Candle > ATR * this = spike (don't enter!)
    candles_after_spike: int = 3  # Wait this many candles after spike
    
    # Delta threshold
    delta_min_ratio: float = 1.2  # Buyers/Sellers ratio for confirmation

ENTRY_CONFIG = EntryConfig()

# =============================================================================
# EXIT CONDITIONS
# =============================================================================
@dataclass
class ExitConfig:
    # Stop Loss
    stop_loss_points: int = 15  # Fixed SL in points
    stop_loss_atr_multiplier: float = 1.2  # Dynamic SL = ATR * this
    use_dynamic_stop: bool = False  # Start with fixed, enable later
    
    # Take Profit
    tp1_rr_ratio: float = 1.0  # Risk:Reward for TP1
    tp2_rr_ratio: float = 2.0  # Risk:Reward for TP2
    
    # Breakeven
    breakeven_trigger_points: int = 10  # Move SL to entry after this profit
    
    # Trailing Stop
    trailing_activation_points: int = 15  # Start trailing after this profit
    trailing_distance_points: int = 15  # Distance from high/low
    
    # Emergency
    opposite_bos_exit: bool = True  # Exit if BOS in opposite direction

EXIT_CONFIG = ExitConfig()

# =============================================================================
# POSITION MANAGEMENT
# =============================================================================
@dataclass
class PositionConfig:
    # Units
    max_units: int = 2
    initial_units: int = 1
    
    # Unit 1 exit
    unit1_exit_points: int = 50  # Exit unit 1 at +50 points ($100)
    
    # Unit 2 entry
    unit2_entry_profit: int = 15  # Add unit 2 after +15 points profit
    unit2_requires_bos: bool = True  # Need new BOS for unit 2
    unit2_requires_delta: bool = True  # Need delta confirmation for unit 2

POSITION_CONFIG = PositionConfig()

# =============================================================================
# RISK MANAGEMENT
# =============================================================================
@dataclass
class RiskConfig:
    # Daily limits
    max_daily_loss_percent: float = 2.0  # 2% of account
    max_trades_per_day: int = 6
    
    # Pause rules
    consecutive_losses_for_pause: int = 2
    pause_duration_minutes: int = 30
    consecutive_losses_for_stop: int = 3  # Stop trading for day
    
    # Position sizing
    contracts_per_unit: int = 1

RISK_CONFIG = RiskConfig()

# =============================================================================
# INDICATORS
# =============================================================================
@dataclass
class IndicatorConfig:
    # ATR
    atr_period: int = 14
    
    # VWAP
    vwap_enabled: bool = True

INDICATOR_CONFIG = IndicatorConfig()

# =============================================================================
# LOGGING
# =============================================================================
LOG_DIR = 'data/logs'
LOG_LEVEL = 'INFO'
LOG_TO_FILE = True
LOG_TO_CONSOLE = True

# =============================================================================
# EXIT TIMING
# =============================================================================
# Force TIME_EXIT after this many minutes in a position (None = disabled)
MAX_HOLD_MINUTES = 120      # 2 hours

# Only check MICRO_REVERSAL in the first N bars after entry
MICRO_REVERSAL_BARS = 5

# =============================================================================
# PRICE VALIDATION
# =============================================================================
def validate_price(price: float, symbol: str = 'MNQ') -> bool:
    """Validate that price is in reasonable range"""
    spec = CONTRACT_CONFIG.get(symbol)
    if spec:
        return spec.min_price <= price <= spec.max_price
    return False

def _validate_base_params():
    for sym, p in BASE_PARAMS_BY_SYMBOL.items():
        sl = p.get('stop_loss_points', 0)
        tp = p.get('take_profit_points', 0)
        if sl >= tp:
            import logging
            logging.getLogger(__name__).critical(
                f"[CONFIG] {sym}: SL ({sl}) >= TP ({tp}) — invalid params!")

_validate_base_params()


def get_multiplier(symbol: str = 'MNQ') -> int:
    """Get contract multiplier"""
    spec = CONTRACT_CONFIG.get(symbol)
    if spec is None:
        import logging
        logging.getLogger(__name__).critical(
            f"[CONFIG] Unknown symbol '{symbol}' — multiplier defaulting to 1! "
            f"P/L will be WRONG. Add '{symbol}' to CONTRACT_CONFIG.")
        return 1
    return spec.multiplier

def get_point_value(symbol: str = 'MNQ') -> float:
    """Get dollar value per point"""
    spec = CONTRACT_CONFIG.get(symbol)
    if spec is None:
        import logging
        logging.getLogger(__name__).critical(
            f"[CONFIG] Unknown symbol '{symbol}' — point_value defaulting to 1.0! "
            f"P/L will be WRONG. Add '{symbol}' to CONTRACT_CONFIG.")
        return 1.0
    return spec.point_value

