"""
MNQ Trading Bot - Professional Edition
======================================
With Brain Controller, OrderManager, Real-time Bars, Exit Reason Logging.
"""

import logging
import os
import json

# Load .env file if exists
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv not installed, will use system env vars

from core.connection import IBConnection
from core.data_manager import DataManager
from core.entry_logic import EntryLogic
from core.exit_manager import ExitManager, EXIT_STOP_LOSS, EXIT_TAKE_PROFIT, EXIT_BREAKEVEN, EXIT_TRAILING_STOP
from core.order_manager import OrderManager
from core.brain import Brain
from core.event_logger import EventLogger
from core.session_manager import SessionManager
from core.news_manager import NewsManager
from core.tws_keepalive import TWSKeepAlive
from core.telegram_notifier import TelegramNotifier
from core.spread_manager import SpreadManager
from core.position_reconciler import PositionReconciler
from config.settings import TWS_PORT, ACTIVE_SYMBOL, RISK_CONFIG, get_point_value
from core.market_hours import is_market_open, get_market_status_line


def setup_logger():
    """Setup logging with file and console handlers"""
    import os
    from datetime import datetime as _dt

    logger = logging.getLogger("MNQ_BOT")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s - %(message)s")

    # Console handler
    ch = logging.StreamHandler()
    ch.setFormatter(formatter)
    logger.addHandler(ch)

    # File handler - daily log file
    log_dir = "logs"
    os.makedirs(log_dir, exist_ok=True)
    today = _dt.now().strftime('%Y%m%d')
    fh = logging.FileHandler(
        f"{log_dir}/bot_{today}.log",
        encoding='utf-8'
    )
    fh.setLevel(logging.INFO)
    fh.setFormatter(logging.Formatter('%(asctime)s | %(levelname)-8s | %(message)s'))
    logger.addHandler(fh)

    return logger


def load_and_display_optimized_params(logger):
    """Load optimized params from file and display"""
    params_file = "data/optimized_params.json"
    if os.path.exists(params_file):
        try:
            with open(params_file, 'r', encoding='utf-8') as f:
                params = json.load(f)
            pnl = params.get('backtest_pnl', 0)
            logger.info("Loaded OPTIMIZED parameters from backtest!")
            logger.info(f"   SL={params.get('stop_loss_points', 0):.1f}, TP={params.get('take_profit_points', 0):.1f}")
            logger.info(f"   BE={params.get('breakeven_trigger', 0):.1f}, Trail={params.get('trailing_trigger', 0):.1f}/{params.get('trailing_distance', 0):.1f}")
            logger.info(f"   Backtest P/L: +{pnl:.1f} pts")
            return params
        except Exception as e:
            logger.warning(f"Could not load optimized params: {e}")
    return None


def run_bot():
    logger = setup_logger()

    print("=" * 60)
    print("  MNQ TRADING BOT - Professional Edition")
    print("  With Brain, OrderManager, Real-time Bars")
    print("=" * 60)

    logger.info("[START] Starting MNQ Trading Bot...")

    conn = IBConnection(port=TWS_PORT)
    if not conn.connect():
        logger.error("[ERROR] Failed to connect: Make sure API port on TWS/IBG is open")
        return

    logger.info("[OK] Connected to Interactive Brokers")

    # ── Market hours check ───────────────────────────────────────────────────
    _mkt_open, _mkt_reason = is_market_open()
    if _mkt_open:
        logger.info(f"[MARKET] {get_market_status_line()}")
    else:
        logger.warning("=" * 60)
        logger.warning(f"  MARKET CLOSED — {get_market_status_line()}")
        logger.warning(f"  No new entries will be placed until market reopens.")
        logger.warning(f"  Existing positions will still be monitored.")
        logger.warning("=" * 60)
    # ────────────────────────────────────────────────────────────────────────

    contract = conn.qualify_contract(ACTIVE_SYMBOL)
    if not contract:
        logger.error("[ERROR] Could not qualify contract")
        conn.disconnect()
        return

    logger.info(f"Contract: {contract.symbol} {conn._get_front_month()}")

    load_and_display_optimized_params(logger)

    account_value = conn.get_account_value() or 10000
    
    # FAST MODE: Speed priority for MES
    # Fast: 0.05s loop, tick price, 5s orders, 1min signals
    # Brain: 5 core checks only (quality over quantity)
    FAST_MODE = True  # Speed priority
    brain = Brain(logger, starting_balance=account_value, fast_mode=FAST_MODE, symbol=ACTIVE_SYMBOL)

    data_manager = DataManager(conn.ib, ACTIVE_SYMBOL, logger, contract=contract)
    entry_logic = EntryLogic(logger, fast_mode=FAST_MODE)
    exit_manager = ExitManager(logger)
    order_manager = OrderManager(conn.ib, contract)
    
    # Event logging and session management
    event_logger = EventLogger()
    session_manager = SessionManager()
    session_manager.start_session(ACTIVE_SYMBOL, account_value)
    
    # News filtering and TWS keep-alive
    news_manager = NewsManager(logger)
    # Keep-alive every 20 minutes with MOUSE movements (prevents TWS auto-lock)
    # Requires: pip install pyautogui
    tws_keepalive = TWSKeepAlive(conn.ib, logger, interval_seconds=1200, use_mouse=True)
    
    # Telegram notifications (optional - needs .env file with token/chat_id)
    telegram_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_chat = os.getenv("TELEGRAM_CHAT_ID", "")
    telegram = TelegramNotifier(telegram_token, telegram_chat, logger)
    
    # NEW: Spread Manager (filters by bid-ask spread)
    spread_manager = SpreadManager(logger)
    
    # NEW: Position Reconciler (syncs positions with TWS)
    position_reconciler = PositionReconciler(conn.ib, logger, auto_sync=True, strict_mode=False)
    
    logger.info(f"📰 News status: {news_manager.get_status()}")
    
    # Telegram: Bot started
    telegram.notify_status(f"🤖 Bot started | {ACTIVE_SYMBOL} | Account: ${account_value:.0f}")

    logger.info("[DATA] Loading historical data...")
    data_manager.load_historical_data()

    logger.info("[LIVE] Starting real-time 1min bar stream...")
    if not data_manager.start_live_1min_bars():
        logger.warning("[LIVE] Live bars failed - using historical only")

    logger.info("[TICK] Starting real-time tick price...")
    if not data_manager.start_tick_price():
        logger.warning("[TICK] Tick price failed - using bar price only")

    contracts_per_trade = max(1, RISK_CONFIG.contracts_per_unit)

    current_position = None
    entry_price = None
    current_params = None
    signal_score = 0
    position_size = 1.0
    position_contracts = contracts_per_trade

    # Orphan position management
    # When the bot detects an existing position at startup (opened before this session),
    # it must NOT immediately fire exit logic. Instead it observes the market for
    # ORPHAN_OBSERVATION_BARS bars, assesses bar feed health and trend alignment,
    # re-sets exit levels from the CURRENT price, then resumes normal management.
    ORPHAN_OBSERVATION_BARS = 10  # ~10 minutes of observation before acting
    orphan_mode = False           # True when position was synced from TWS (not opened here)
    orphan_bars_observed = 0      # How many 1min bars we've seen since sync
    orphan_start_time = None      # When orphan was first detected (for escalation)

    # Exit retry throttle — prevents spamming failed close orders every 5 seconds
    # When a close order fails (e.g. Error 201 margin), wait this many seconds before retrying
    EXIT_RETRY_COOLDOWN = 60      # seconds between retry attempts
    last_failed_exit_time = 0.0   # timestamp of last failed close attempt

    from datetime import datetime as _dt
    import time as _time

    HEARTBEAT_SECONDS = 10  # Print status every 10 seconds (faster feedback)
    LOOP_SLEEP = 0.05  # Check every 50ms - ULTRA FAST for MES (4x faster!)

    print("=" * 60)
    logger.info("Bot is now running with live trading...")
    logger.info(f"   Loop speed: every {LOOP_SLEEP}s | Heartbeat: every {HEARTBEAT_SECONDS}s")
    print("=" * 60)

    last_heartbeat = _time.time()
    loop_count = 0
    last_state_name = ""
    last_position_close_time = 0  # Cooldown: don't trust TWS position right after we close

    try:
        while True:
            try:
                conn.ib.sleep(LOOP_SLEEP)
            except Exception as e:
                logger.error(f"[LOOP] Sleep error: {e}")
                import time as _t; _t.sleep(0.05)
                continue
            
            loop_count += 1
            
            # Keep TWS connection alive
            try:
                tws_keepalive.check_and_send()
            except Exception as e:
                logger.warning(f"Keep-alive error: {e}")

            if not conn.check_connection():
                logger.warning("Connection lost, reconnecting...")
                telegram.notify_error("⚠️ Connection lost - reconnecting...")
                if not conn.reconnect():
                    telegram.notify_error("🚨 Reconnect failed - bot stopped")
                    break
                contract = conn.qualify_contract(ACTIVE_SYMBOL)
                if not contract:
                    continue
                data_manager.contract = contract
                order_manager.contract = contract
                telegram.notify_status("✅ Reconnected successfully")

            try:
                data_manager.poll_live_updates()
            except Exception as e:
                logger.warning(f"Poll updates error: {e}")

            # Get live tick price (real-time, not just bar close)
            try:
                live_price = data_manager.get_live_price()
            except Exception as e:
                logger.warning(f"Get live price error: {e}")
                live_price = None

            bars_1min  = data_manager.data.bars_1min
            bars_5min  = data_manager.data.bars_5min
            bars_15min = data_manager.data.bars_15min
            current_price = live_price or data_manager.data.current_price

            if len(bars_1min) < 2 or len(bars_5min) < 30:
                continue

            last_bar = bars_1min[-1]

            try:
                state_info = brain.analyze_market(bars_5min)
            except Exception as e:
                logger.error(f"Brain analyze error: {e}")
                continue
            
            # Log state changes
            state_name = state_info.state.value if state_info else "UNKNOWN"
            if state_name != last_state_name and last_state_name:
                event_logger.log_state_change(
                    last_state_name, state_name,
                    state_info.atr if state_info else 0,
                    state_info.trend_strength if state_info else 0,
                    state_info.volatility_level if state_info else 0
                )
                session_manager.add_state_change(last_state_name, state_name, 
                                                 state_info.atr if state_info else 0)
            last_state_name = state_name

            # Heartbeat - show bot is alive (every 10 sec for faster feedback)
            now = _time.time()
            if now - last_heartbeat >= HEARTBEAT_SECONDS:
                state_name = state_info.state.value if state_info else "UNKNOWN"
                pos_str = f"{current_position} @ {entry_price:.1f}" if current_position else "FLAT"
                price_str = f"{current_price:.2f}" if current_price else "N/A"
                pnl_str = ""
                if current_position and entry_price and current_price:
                    if current_position == "LONG":
                        unrealized = current_price - entry_price
                    else:
                        unrealized = entry_price - current_price
                    pnl_str = f" | Unrealized: {unrealized:+.1f} pts"

                logger.info(
                    f"[HEARTBEAT] Price: {price_str} | State: {state_name} | "
                    f"Position: {pos_str}{pnl_str} | Bars: {len(bars_1min)}x1m, {len(bars_5min)}x5m"
                )
                last_heartbeat = now
            # Quick status every 5 sec (compact - just price/state when FLAT)
            elif current_position is None and loop_count % 100 == 0 and loop_count > 0:
                state_name = state_info.state.value if state_info else "UNKNOWN"
                price_str = f"{current_price:.2f}" if current_price else "N/A"
                logger.info(f"⚡ Price: {price_str} | State: {state_name} | FLAT (checking...)")

            if current_position is None:
                # Cooldown: right after WE closed, TWS may return stale/wrong position (e.g. +1 instead of 0)
                # Skip position check for 5 sec - we know we're flat
                if _time.time() - last_position_close_time < 5:
                    pos_from_tws = None
                else:
                    # Position Reconciliation - every 2 sec only (ib.positions() is slow)
                    if loop_count % 40 == 0:
                        reconciler_result = position_reconciler.reconcile()
                        if not reconciler_result['match'] and reconciler_result['actual'] != 0:
                            logger.warning(f"⚠️ Position mismatch detected - syncing with TWS...")
                        if not reconciler_result['match']:
                            actual_qty = reconciler_result.get('actual', 0)
                            if actual_qty == 0 and current_position is not None:
                                logger.warning(
                                    f"[RECON] TWS shows FLAT but bot thinks {current_position} — correcting")
                                current_position = None
                                entry_price = None
                                exit_manager = ExitManager(logger)
                    
                    pos_from_tws = order_manager.get_position_from_tws()
                if pos_from_tws:
                    qty, avg_cost = pos_from_tws
                    if qty > 0:
                        current_position = "LONG"
                        entry_price = avg_cost
                        position_contracts = qty
                        position_reconciler.set_expected_position(ACTIVE_SYMBOL, qty)
                    elif qty < 0:
                        current_position = "SHORT"
                        entry_price = avg_cost
                        position_contracts = abs(qty)
                        position_reconciler.set_expected_position(ACTIVE_SYMBOL, -qty)
                    if current_position:
                        # Enter ORPHAN MODE: do NOT set exit levels yet.
                        # The bot will observe the market for ORPHAN_OBSERVATION_BARS
                        # bars before deciding what to do with this position.
                        orphan_mode = True
                        orphan_bars_observed = 0
                        orphan_start_time = _dt.now()
                        unrealized_pts = (
                            (current_price - entry_price) if current_position == "LONG"
                            else (entry_price - current_price)
                        ) if current_price else 0
                        logger.info(
                            f"⚠️  ORPHAN POSITION DETECTED: {current_position} {position_contracts} @ {entry_price:.1f} "
                            f"| Unrealized: {unrealized_pts:+.1f} pts"
                        )
                        logger.info(
                            f"🔍 ORPHAN MODE: Observing market for {ORPHAN_OBSERVATION_BARS} bars "
                            f"before applying any exit logic. Assessing bars, trend, and alignment..."
                        )
                else:
                    # Check market hours first (weekend / daily maintenance)
                    _open, _closed_reason = is_market_open()
                    if not _open:
                        if loop_count % 200 == 0:  # log every ~10 sec
                            logger.info(f"[MARKET CLOSED] {_closed_reason} — no entries")
                        continue

                    # Check news blackout
                    is_blackout, news_reason = news_manager.is_news_blackout()
                    if is_blackout:
                        if loop_count % 100 == 0:  # Log every ~5 sec to avoid spam
                            logger.info(f"🚫 No entry: News blackout - {news_reason}")
                        continue

                    # Fast mode: check on both 5min and 1min; pass 15min for HTF alignment
                    signal = entry_logic.check_entry(bars_5min, bars_1min, bars_15min)

                    if signal:
                        # Pass SMC score so Brain uses it instead of hardcoded 75
                        smc_score = None
                        if entry_logic.last_smc_signal:
                            smc_score = entry_logic.last_smc_signal.score

                        decision = brain.evaluate_signal(signal, bars_5min, smc_score=smc_score)
                        
                        # Log signal
                        session_manager.add_signal(signal, last_bar.close, 
                                                   decision.confidence_score,
                                                   "TRADE" if decision.should_trade else "NO_TRADE")
                        
                        if not decision.should_trade:
                            reasons_str = ", ".join(decision.reasons) if decision.reasons else "Unknown"
                            logger.info(f"🚫 No entry [{signal}]: Brain blocked - {reasons_str}")
                            event_logger.log_no_trade(signal, decision.reasons)

                        if decision.should_trade and decision.params:
                            # NEW: Check spread before entry
                            spread_ok = True
                            if current_price:
                                # Use real bid/ask from live ticker when available
                                _t = getattr(data_manager, '_ticker', None)
                                if (_t and _t.bid and _t.ask
                                        and _t.bid > 0 and _t.ask > 0):
                                    bid_estimate = _t.bid
                                    ask_estimate = _t.ask
                                else:
                                    # Fallback: estimate from last price (1 tick each side)
                                    tick = 0.25
                                    bid_estimate = current_price - tick
                                    ask_estimate = current_price + tick
                                
                                spread_decision = spread_manager.can_trade(
                                    symbol=ACTIVE_SYMBOL,
                                    bid=bid_estimate,
                                    ask=ask_estimate,
                                    market_regime=state_name,
                                    signal_strength='STRONG',
                                    expected_move=decision.params.take_profit_points
                                )
                                
                                if not spread_decision.can_trade:
                                    logger.info(f"🚫 Entry blocked by spread: {spread_decision.reason}")
                                    event_logger.log_no_trade(signal, [spread_decision.reason])
                                    spread_ok = False
                            
                            if spread_ok:
                                action = "BUY" if signal == "LONG" else "SELL"
                                result = order_manager.execute_market_order(action, contracts_per_trade)

                                if result.success:
                                    current_position = signal
                                    entry_price = result.fill_price
                                    current_params = decision.params

                                    # NEW: Update position reconciler
                                    pos_qty = contracts_per_trade if signal == "LONG" else -contracts_per_trade
                                    position_reconciler.set_expected_position(ACTIVE_SYMBOL, pos_qty)

                                    signal_score = decision.confidence_score
                                    position_size = decision.position_size
                                    position_contracts = result.filled_quantity or contracts_per_trade  # fallback if 0

                                    # Pass entry-bar high/low for MICRO_REVERSAL detection
                                    _entry_bar = bars_1min[-1] if bars_1min else None
                                    exit_manager.set_levels_from_params(
                                        entry_price, signal, decision.params,
                                        entry_bar_high=_entry_bar.high if _entry_bar else None,
                                        entry_bar_low =_entry_bar.low  if _entry_bar else None,
                                    )
                                    brain.start_trade_journal(signal, entry_price, signal_score, position_size, decision.params)

                                    # Log entry event
                                    event_logger.log_entry(
                                        direction=signal,
                                        price=entry_price,
                                        score=signal_score,
                                        params={
                                            'sl': decision.params.stop_loss_points,
                                            'tp': decision.params.take_profit_points,
                                            'be': decision.params.breakeven_trigger,
                                            'trail': decision.params.trailing_trigger
                                        },
                                        position_size=position_size
                                    )

                                    # Telegram notification
                                    telegram.notify_entry(signal, entry_price, signal_score, position_size)

                                    logger.info(f"Entered {signal} at {entry_price:.1f} (Score: {signal_score}, Size: {position_size:.0%}, Qty: {position_contracts})")
                                else:
                                    logger.error(f"Order failed: {result.error_message}")

            else:
                # IN POSITION - check exit with live tick price (fast!)
                brain.update_trade_journal(current_price or last_bar.close)

                # ── ORPHAN MODE: observe before acting ───────────────────────────────
                if orphan_mode:
                    orphan_bars_observed += 1
                    unrealized_pts = (
                        (current_price - entry_price) if current_position == "LONG"
                        else (entry_price - current_price)
                    ) if current_price else 0

                    orphan_elapsed = (
                        (_dt.now() - orphan_start_time).total_seconds()
                        if orphan_start_time else 0
                    )
                    orphan_timed_out = orphan_elapsed > 1800  # 30-min hard cap

                    if orphan_bars_observed < ORPHAN_OBSERVATION_BARS and not orphan_timed_out:
                        # Still observing — log status, skip exit logic
                        bars_ok = len(bars_1min) >= 10 and len(bars_5min) >= 10
                        logger.info(
                            f"🔍 Orphan obs [{orphan_bars_observed}/{ORPHAN_OBSERVATION_BARS}]"
                            f" ({orphan_elapsed:.0f}s) | "
                            f"{current_position} @ {entry_price:.1f} | Now: {current_price:.2f} | "
                            f"Unrealized: {unrealized_pts:+.1f} pts | "
                            f"State: {state_name} | Bars OK: {bars_ok}"
                        )
                        continue  # Skip exit check — still observing

                    # ── Observation complete: assess and decide ───────────────────
                    if orphan_timed_out:
                        logger.warning(
                            f"[ORPHAN] Observation timed out after {orphan_elapsed:.0f}s "
                            f"({orphan_bars_observed} bars) — forcing assessment now")
                    orphan_mode = False
                    bars_ok = len(bars_1min) >= 10 and len(bars_5min) >= 10

                    # Determine if position aligns with current market trend
                    trend_aligned = (
                        (current_position == "LONG"  and state_name in ("TRENDING_UP",))
                        or (current_position == "SHORT" and state_name in ("TRENDING_DOWN",))
                    )
                    trend_neutral = state_name in ("RANGING", "DEFAULT", "UNKNOWN")

                    logger.info(
                        f"📊 ORPHAN ASSESSMENT after {ORPHAN_OBSERVATION_BARS} bars:"
                    )
                    logger.info(
                        f"   Position : {current_position} {position_contracts} @ {entry_price:.1f} "
                        f"| Current: {current_price:.2f} | P/L: {unrealized_pts:+.1f} pts"
                    )
                    logger.info(
                        f"   Market   : State={state_name} | Bars OK: {bars_ok} | "
                        f"1min={len(bars_1min)} 5min={len(bars_5min)}"
                    )

                    if not bars_ok:
                        # Data feed not ready — wait longer before acting
                        orphan_mode = True
                        orphan_bars_observed = 0
                        logger.warning(
                            f"⚠️  Bar feed not ready yet (1min={len(bars_1min)}, 5min={len(bars_5min)}) "
                            f"— extending observation period"
                        )
                        continue

                    # Re-set exit levels based on CURRENT price and market state
                    # (not the original entry price — position may have moved significantly)
                    current_params = brain.adaptive_params.get_params(state_info)
                    if current_params:
                        ref_price = current_price or last_bar.close
                        exit_manager.set_levels_from_params(ref_price, current_position, current_params)
                        logger.info(
                            f"   Exit lvls: SL={exit_manager.stop_loss:.1f}  "
                            f"TP={exit_manager.take_profit:.1f}  "
                            f"(set from current price {ref_price:.1f})"
                        )

                    if trend_aligned:
                        logger.info(
                            f"✅ ORPHAN DECISION: Position ALIGNED with {state_name} trend — "
                            f"holding with updated levels"
                        )
                    elif trend_neutral:
                        logger.info(
                            f"⏸️  ORPHAN DECISION: Market is {state_name} — "
                            f"holding, monitoring closely"
                        )
                    else:
                        orphan_mins = (
                            (_dt.now() - orphan_start_time).total_seconds() / 60
                            if orphan_start_time else 0
                        )
                        if orphan_mins > 30:
                            logger.critical(
                                f"[ORPHAN] {orphan_mins:.0f} min AGAINST {state_name} trend — "
                                f"CLOSE MANUALLY IN TWS NOW")
                        else:
                            logger.warning(
                                f"⚠️  ORPHAN DECISION: Position AGAINST {state_name} trend — "
                                f"holding with standard levels from current price. "
                                f"Will exit on next normal signal (SL/TP/Trail)."
                            )
                            logger.warning(
                                f"   *** CONSIDER CLOSING MANUALLY IN TWS ***"
                            )
                    # Skip exit check on the same iteration that assessment ran —
                    # last_bar is a stale CSV bar whose high/low may already breach
                    # the freshly-set SL, causing instant false SL on the very first tick.
                    # The real exit check runs next iteration with live tick data.
                    continue
                # ── END ORPHAN MODE ───────────────────────────────────────────────

                exit_signal = exit_manager.check_exit(last_bar, current_position, current_price=current_price)

                if exit_signal:
                    # Throttle retries — don't spam failed close orders
                    now_t = _time.time()
                    if now_t - last_failed_exit_time < EXIT_RETRY_COOLDOWN:
                        secs_left = int(EXIT_RETRY_COOLDOWN - (now_t - last_failed_exit_time))
                        if loop_count % 20 == 0:  # Log every ~1 sec to avoid spam
                            logger.warning(
                                f"[EXIT WAIT] {exit_signal} signal — close failed previously, "
                                f"retrying in {secs_left}s | *** CLOSE MANUALLY IN TWS IF NEEDED ***"
                            )
                        exit_signal = None  # suppress until cooldown expires

                if exit_signal:
                    result = order_manager.close_position(current_position, position_contracts)

                    if not result.success:
                        # Order was rejected/cancelled — position still open in TWS.
                        # Do NOT record a P/L or clear the position.
                        # Start cooldown to avoid retry spam.
                        last_failed_exit_time = _time.time()
                        is_margin_error = '201' in result.error_message
                        if is_margin_error:
                            logger.warning(
                                f"[EXIT FAILED] Error 201 — margin restriction blocks API close. "
                                f"*** YOU MUST CLOSE THIS POSITION MANUALLY IN TWS *** "
                                f"(Portfolio tab → right-click MNQH6 → Close Position)"
                            )
                        else:
                            logger.warning(
                                f"[EXIT FAILED] Close order rejected for {current_position} "
                                f"({exit_signal}): {result.error_message} — retry in {EXIT_RETRY_COOLDOWN}s"
                            )
                    else:
                        exit_price = result.fill_price

                        if current_position == "LONG":
                            pnl_pts = exit_price - entry_price
                        else:
                            pnl_pts = entry_price - exit_price

                        # Use symbol-specific point value (MNQ=$2, MES=$5)
                        point_value = get_point_value(ACTIVE_SYMBOL)
                        pnl_dollars = pnl_pts * point_value * position_contracts

                        brain.record_trade_result(
                            pnl_pts, pnl_dollars,
                            direction=current_position,
                            entry_price=entry_price,
                            exit_price=exit_price,
                            exit_reason=exit_signal,
                            signal_score=signal_score
                        )

                        # Log exit event
                        event_logger.log_exit(
                            direction=current_position,
                            entry_price=entry_price,
                            exit_price=exit_price,
                            reason=exit_signal,
                            pnl_points=pnl_pts,
                            pnl_dollars=pnl_dollars
                        )

                        session_manager.add_trade(
                            direction=current_position,
                            entry_price=entry_price,
                            exit_price=exit_price,
                            pnl_points=pnl_pts,
                            pnl_dollars=pnl_dollars,
                            exit_reason=exit_signal
                        )

                        # Telegram notification
                        telegram.notify_exit(current_position, entry_price, exit_price,
                                            exit_signal, pnl_pts, pnl_dollars)

                        logger.info(
                            f"Exited {current_position} at {exit_price:.1f} | "
                            f"Reason: {exit_signal} | P/L: {pnl_pts:+.1f} pts (${pnl_dollars:+.2f})"
                        )

                        current_position = None
                        entry_price = None
                        position_contracts = 0
                        current_params = None
                        last_position_close_time = _time.time()
                        position_reconciler.set_expected_position(ACTIVE_SYMBOL, 0)

    except KeyboardInterrupt:
        logger.info("[STOP] Bot stopped by user")
        try:
            telegram.notify_status("🛑 Bot stopped by user")
        except BaseException:
            pass
    except Exception as e:
        logger.error(f"[ERROR] Bot crashed: {e}")
        try:
            telegram.notify_error(f"🚨 Bot crashed: {e}")
        except BaseException:
            pass

    # NEW: Log statistics before shutdown
    logger.info("")
    logger.info("=" * 70)
    logger.info("SESSION STATISTICS")
    logger.info("=" * 70)
    
    try:
        spread_manager.log_statistics()
    except:
        pass
    
    try:
        position_reconciler.log_statistics()
    except:
        pass
    
    try:
        brain.protection.log_statistics()
    except:
        pass
    
    session_manager.end_session("Bot stopped by user")
    data_manager.stop_live_bars()
    order_manager.cancel_all_orders()
    conn.disconnect()
    logger.info("Bot disconnected")
    telegram.notify_status("Bot disconnected")


if __name__ == "__main__":
    run_bot()
