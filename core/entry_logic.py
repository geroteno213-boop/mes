"""
MNQ Trading Bot - Entry Logic v3
=================================
Smart Money Concepts (SMC) entry detection for MES / MNQ.

Replaces the v2 simple-breakout engine with institutional signal detection.

Guards applied (in order):
  1. SMC signal    — sweep + OB required; BOS + OB accepted
  2. 15min trend   — suppress counter-trend unless CHOCH present
  3. Volume        — block if last bar < 50 % of 20-bar average
  4. VWAP          — LONG only above VWAP, SHORT only below
  5. 1-bar confirm — trigger sets PENDING; entry fires on NEXT closed bar
                     confirmation level = OB boundary (tighter than prev H/L)

v3 — 2026-02-28
Changes from v2:
  - SMC engine replaces close > prev.high / close < prev.low detection
  - self.last_smc_signal stored for Brain to read the SMC score
  - Confirmation level is OB.low (LONG) or OB.high (SHORT)
  - 15min block bypassed when CHOCH is detected
"""

from typing import Optional, List

from core.models import Bar
from core.smart_money import SmartMoneyEngine, SMCSignal
from core.market_structure import MarketStructure


class EntryLogic:

    def __init__(self, logger, fast_mode: bool = True):
        self.logger     = logger
        self.fast_mode  = fast_mode

        # Trend helper (5min / 15min)
        self.market_structure = MarketStructure(logger)

        # Smart Money engine — runs on 5min bars in fast mode
        self.smc = SmartMoneyEngine(
            logger,
            pivot_strength=3,
            ob_lookback=30,
            fvg_min_size=1.0,
            sweep_tol=0.5,
        )

        # Most recent confirmed SMC signal — Brain reads this for scoring
        self.last_smc_signal: Optional[SMCSignal] = None

        # ── Pending confirmation state ────────────────────────────────────
        self._pending_direction: Optional[str]  = None
        self._pending_level:     Optional[float] = None   # OB boundary to confirm
        self._pending_bar_time                   = None
        self._pending_smc:       Optional[SMCSignal] = None

        # Dedup: rate-limit 15min block log to one per bar
        self._last_15m_block_log = None

    # -----------------------------------------------------------------------
    # PUBLIC ENTRY POINT
    # -----------------------------------------------------------------------

    def check_entry(self, bars_5min: list,
                    bars_1min: list = None,
                    bars_15min: list = None) -> Optional[str]:
        """
        Returns "LONG", "SHORT", or None.
        Sets self.last_smc_signal when a signal fires.
        """
        if self.fast_mode and bars_1min and len(bars_1min) >= 40:
            return self._check_fast_entry(bars_1min, bars_5min, bars_15min)

        if len(bars_5min) < 40:
            return None
        return self._check_normal_entry(bars_5min)

    # -----------------------------------------------------------------------
    # FAST ENTRY  (1min bars + SMC on 5min)
    # -----------------------------------------------------------------------

    def _check_fast_entry(self, bars_1min: list, bars_5min: list,
                          bars_15min: list = None) -> Optional[str]:

        last = bars_1min[-1]

        # Pre-compute helpers
        trend_5m  = (self.market_structure.analyze(bars_5min)
                     if len(bars_5min) >= 20 else None)
        trend_15m = (self.market_structure.analyze(bars_15min)
                     if bars_15min and len(bars_15min) >= 20 else None)

        avg_vol = self._avg_volume(bars_1min, period=20)
        vwap    = self._calculate_vwap(bars_1min[-400:])   # ~6.5 h intraday

        # ── STEP 1: Check pending confirmation ──────────────────────────────
        if self._pending_direction is not None:
            if last.time != self._pending_bar_time:
                direction = self._pending_direction
                level     = self._pending_level
                smc       = self._pending_smc
                self._clear_pending()

                if direction == "LONG":
                    if last.close > level:
                        self.logger.info(
                            f"[ENTRY] LONG confirmed | OB level: {level:.2f}"
                            f" | Bar close: {last.close:.2f}"
                            + (f" | {smc.reason}" if smc else "")
                        )
                        self.last_smc_signal = smc
                        return "LONG"
                    else:
                        self.logger.info(
                            f"[ENTRY] LONG fakeout — closed below {level:.2f}"
                            f" ({last.close:.2f})"
                        )
                        return None

                if direction == "SHORT":
                    if last.close < level:
                        self.logger.info(
                            f"[ENTRY] SHORT confirmed | OB level: {level:.2f}"
                            f" | Bar close: {last.close:.2f}"
                            + (f" | {smc.reason}" if smc else "")
                        )
                        self.last_smc_signal = smc
                        return "SHORT"
                    else:
                        self.logger.info(
                            f"[ENTRY] SHORT fakeout — closed above {level:.2f}"
                            f" ({last.close:.2f})"
                        )
                        return None

            # Same 1min bar still forming — wait
            return None

        # ── STEP 2: Run SMC analysis ─────────────────────────────────────────
        # Use 5min bars (cleaner structure); fall back to 1min if too few
        smc_bars = bars_5min if len(bars_5min) >= 40 else bars_1min
        try:
            smc_signal = self.smc.analyze(smc_bars)
        except Exception as e:
            self.logger.warning(f"[ENTRY] SMC analysis error: {e} — skipping")
            return None

        if smc_signal is None:
            return None

        direction = smc_signal.direction

        # ── STEP 3: 15min counter-trend block ────────────────────────────────
        # Allow through if CHOCH detected (reversal signal overrides HTF bias)
        if direction == "LONG" and trend_15m == "DOWN" and not smc_signal.has_choch:
            if last.time != self._last_15m_block_log:
                self.logger.info("[ENTRY] LONG blocked — 15min trend is DOWN (no CHOCH)")
                self._last_15m_block_log = last.time
            return None

        if direction == "SHORT" and trend_15m == "UP" and not smc_signal.has_choch:
            if last.time != self._last_15m_block_log:
                self.logger.info("[ENTRY] SHORT blocked — 15min trend is UP (no CHOCH)")
                self._last_15m_block_log = last.time
            return None

        # ── STEP 4: Volume filter ─────────────────────────────────────────────
        if avg_vol > 0 and last.volume < avg_vol * 0.5:
            self.logger.info(
                f"[ENTRY] {direction} blocked — low volume"
                f" ({last.volume:.0f} < {avg_vol * 0.5:.0f} avg/2)"
            )
            return None

        # ── STEP 5: VWAP alignment ────────────────────────────────────────────
        if vwap:
            if direction == "LONG" and last.close < vwap * 0.9995:
                self.logger.info(
                    f"[ENTRY] LONG blocked — price below VWAP"
                    f" ({last.close:.2f} < {vwap:.2f})"
                )
                return None
            if direction == "SHORT" and last.close > vwap * 1.0005:
                self.logger.info(
                    f"[ENTRY] SHORT blocked — price above VWAP"
                    f" ({last.close:.2f} > {vwap:.2f})"
                )
                return None

        # ── STEP 6: Set confirmation level ────────────────────────────────────
        # Use OB boundary as the level price must hold on the next bar.
        # This is tighter than prev-bar H/L and anchored to the institutional zone.
        if direction == "LONG":
            confirm_level = (smc_signal.ob.low
                             if smc_signal.ob else smc_signal.swing_low)
        else:
            confirm_level = (smc_signal.ob.high
                             if smc_signal.ob else smc_signal.swing_high)

        self._pending_direction = direction
        self._pending_level     = confirm_level
        self._pending_bar_time  = last.time
        self._pending_smc       = smc_signal

        vwap_str = f"{vwap:.2f}" if vwap else "N/A"
        self.logger.info(
            f"[ENTRY] {direction} pending | {smc_signal.reason}"
            f" | Confirm level: {confirm_level:.2f}"
            f" | Vol: {last.volume:.0f} (avg {avg_vol:.0f})"
            f" | VWAP: {vwap_str}"
        )
        return None

    # -----------------------------------------------------------------------
    # NORMAL ENTRY  (5min bars + SMC, no confirmation bar)
    # -----------------------------------------------------------------------

    def _check_normal_entry(self, bars_5min: list) -> Optional[str]:
        """
        5min SMC analysis.
        No pending confirmation needed — 5min bars are slow enough.
        """
        smc_signal = self.smc.analyze(bars_5min)
        if smc_signal is None:
            return None

        self.last_smc_signal = smc_signal
        self.logger.info(
            f"[ENTRY] {smc_signal.direction} signal | {smc_signal.reason}"
        )
        return smc_signal.direction

    # -----------------------------------------------------------------------
    # UTILITIES
    # -----------------------------------------------------------------------

    def _calculate_vwap(self, bars: list) -> Optional[float]:
        """Intraday VWAP from 1min bars (typical price × volume)."""
        total_pv = 0.0
        total_v  = 0.0
        for b in bars:
            if b.volume and b.volume > 0:
                tp = (b.high + b.low + b.close) / 3.0
                total_pv += tp * b.volume
                total_v  += b.volume
        return (total_pv / total_v) if total_v > 0 else None

    def _avg_volume(self, bars: list, period: int = 20) -> float:
        """Average volume over last N bars (ignores zero-volume bars)."""
        vols = [b.volume for b in bars[-period:]
                if b.volume and b.volume > 0]
        return sum(vols) / len(vols) if vols else 0.0

    def _clear_pending(self):
        """Reset pending confirmation state."""
        self._pending_direction = None
        self._pending_level     = None
        self._pending_bar_time  = None
        self._pending_smc       = None
