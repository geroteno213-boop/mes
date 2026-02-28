"""
MNQ Trading Bot - Data Manager
==============================
Handles historical + real-time bar data.
- Loads from CSV / TWS
- Processes real-time bars via callback
- Aggregates 1min -> 5min for analysis
"""

import time
from datetime import datetime, timedelta
from typing import Optional, List
from ib_insync import IB, Contract, BarData

from core.models import Bar
from core.data_storage import (
    load_bars_from_csv,
    append_bar_to_csv
)

# Max bars to keep in memory (prevent unbounded growth - see ib_insync issue #409)
MAX_BARS_1MIN = 2000
MAX_BARS_5MIN = 500
MAX_BARS_15MIN = 200


class MarketData:
    def __init__(self):
        self.bars_1min = []
        self.bars_5min = []
        self.bars_15min = []
        self.current_price = None


class DataManager:
    def __init__(self, ib: IB, symbol: str, logger, contract=None):
        self.ib = ib
        self.symbol = symbol
        self.logger = logger
        self.data = MarketData()

        if contract is not None:
            self.contract = contract
        else:
            self.contract = Contract()
            self.contract.symbol = symbol
            self.contract.secType = "FUT"
            self.contract.exchange = "CME"
            self.contract.currency = "USD"

        self._price_last_updated: Optional[datetime] = None
        self._stale_price_warned_at: Optional[datetime] = None

    # ---------------------------------------------------------
    # LOAD HISTORICAL DATA (CSV FIRST, THEN TWS)
    # ---------------------------------------------------------
    def load_historical_data(self):
        self.logger.info("Loading historical data...")

        # 1) Load from CSV
        try:
            bars_1 = load_bars_from_csv(self.symbol, "1min")
            if bars_1:
                self.data.bars_1min.extend(bars_1)
                self.logger.info(f"Loaded {len(bars_1)} bars (1min) from CSV")
        except Exception as e:
            self.logger.error(f"[DATA] CSV load failed for {self.symbol} 1min: {e} — starting empty")

        try:
            bars_5 = load_bars_from_csv(self.symbol, "5min")
            if bars_5:
                self.data.bars_5min.extend(bars_5)
                self.logger.info(f"Loaded {len(bars_5)} bars (5min) from CSV")
        except Exception as e:
            self.logger.error(f"[DATA] CSV load failed for {self.symbol} 5min: {e} — starting empty")

        try:
            bars_15 = load_bars_from_csv(self.symbol, "15min")
            if bars_15:
                self.data.bars_15min.extend(bars_15)
                self.logger.info(f"Loaded {len(bars_15)} bars (15min) from CSV")
        except Exception as e:
            self.logger.error(f"[DATA] CSV load failed for {self.symbol} 15min: {e} — starting empty")

        # 2) If missing data → fetch from TWS
        if len(self.data.bars_1min) < 200:
            self.logger.info("Fetching missing 1min bars from TWS...")
            self._fetch_tws_history("1 min", self.data.bars_1min, "1min")

        if len(self.data.bars_5min) < 200:
            self.logger.info("Fetching missing 5min bars from TWS...")
            self._fetch_tws_history("5 mins", self.data.bars_5min, "5min")

        if len(self.data.bars_15min) < 200:
            self.logger.info("Fetching missing 15min bars from TWS...")
            self._fetch_tws_history("15 mins", self.data.bars_15min, "15min")

        self.logger.info("Historical data loaded successfully.")
        return True

    # ---------------------------------------------------------
    # FETCH FROM TWS
    # ---------------------------------------------------------
    def _fetch_tws_history(self, duration, target_list, timeframe):
        bars = self.ib.reqHistoricalData(
            self.contract,
            endDateTime="",
            durationStr="2 D",
            barSizeSetting=duration,
            whatToShow="TRADES",
            useRTH=False,
            formatDate=1
        )

        for b in bars:
            bar = Bar(
                time=b.date,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume
            )
            target_list.append(bar)
            append_bar_to_csv(self.symbol, timeframe, bar)

    # ---------------------------------------------------------
    # LIVE 1MIN BARS (reqHistoricalData keepUpToDate)
    # ---------------------------------------------------------
    def start_live_1min_bars(self) -> bool:
        """
        Start live 1min bar stream. Uses reqHistoricalData with keepUpToDate.
        POLL MODE: No callback - we poll manually to avoid blocking issues.
        """
        try:
            self._live_bars_1min = self.ib.reqHistoricalData(
                self.contract,
                endDateTime="",
                durationStr="900 S",
                barSizeSetting="1 min",
                whatToShow="TRADES",
                useRTH=False,
                keepUpToDate=True,
                formatDate=1
            )
            self._last_processed_count = len(self._live_bars_1min) if self._live_bars_1min else 0
            
            # NO CALLBACK - we poll manually in poll_live_updates()
            # This prevents the loop from getting stuck in barUpdateEvent
            
            self.logger.info("[LIVE] 1min bar stream started (poll mode)")
            return True
        except Exception as e:
            self.logger.error(f"[LIVE] Failed to start 1min bars: {e}")
            return False

    def _append_live_1min_bar(self, bar_data: BarData) -> Optional[Bar]:
        """Append a completed 1min bar and aggregate to 5min."""
        new_bar = Bar(
            time=bar_data.date,
            open=bar_data.open,
            high=bar_data.high,
            low=bar_data.low,
            close=bar_data.close,
            volume=int(bar_data.volume)
        )
        existing = self.data.bars_1min
        if existing:
            if existing[-1].time == new_bar.time:
                existing[-1] = new_bar
            elif new_bar.time > existing[-1].time:
                existing.append(new_bar)
            else:
                self.logger.debug(
                    f"[DATA] Out-of-order bar ignored: {new_bar.time} <= {existing[-1].time}")
        else:
            existing.append(new_bar)
        if len(existing) > MAX_BARS_1MIN:
            self.data.bars_1min = existing[-MAX_BARS_1MIN:]
        self.data.current_price = new_bar.close
        try:
            append_bar_to_csv(self.symbol, "1min", new_bar)
        except Exception as e:
            self.logger.warning(f"Could not save bar to CSV: {e}")
        self._aggregate_to_5min()
        return new_bar

    def _aggregate_to_5min(self):
        """Aggregate last 5 x 1min bars into one 5min bar when aligned."""
        bars_1 = self.data.bars_1min
        if len(bars_1) < 5:
            return
        last_5 = bars_1[-5:]
        newest = self.data.bars_1min[-1]
        if newest.time.minute % 5 != 4:
            return
        agg = Bar(
            time=last_5[0].time,
            open=last_5[0].open,
            high=max(b.high for b in last_5),
            low=min(b.low for b in last_5),
            close=last_5[-1].close,
            volume=sum(b.volume for b in last_5)
        )
        existing_5 = self.data.bars_5min
        if existing_5 and existing_5[-1].time == agg.time:
            existing_5[-1] = agg
        else:
            existing_5.append(agg)
        if len(existing_5) > MAX_BARS_5MIN:
            self.data.bars_5min = existing_5[-MAX_BARS_5MIN:]

    def poll_live_updates(self) -> bool:
        """
        Poll for new bars (fallback if barUpdateEvent is unreliable).
        Call from main loop - processes any new bars since last poll.
        """
        if not hasattr(self, "_live_bars_1min") or not self._live_bars_1min:
            return False
        bars = self._live_bars_1min
        count = len(bars)
        if count <= self._last_processed_count:
            if count > 0:
                self.data.current_price = bars[-1].close
            return False
        for i in range(self._last_processed_count, count - 1):
            self._append_live_1min_bar(bars[i])
        self._last_processed_count = count - 1
        if count > 0:
            self.data.current_price = bars[-1].close
        return True

    # ---------------------------------------------------------
    # REAL-TIME PRICE (reqMktData - tick by tick)
    # ---------------------------------------------------------
    def start_tick_price(self) -> bool:
        """Start real-time tick price stream for fast exit checks."""
        try:
            self._ticker = self.ib.reqMktData(self.contract, '', False, False)
            self.logger.info("[TICK] Real-time tick price stream started")
            return True
        except Exception as e:
            self.logger.error(f"[TICK] Failed to start tick price: {e}")
            return False

    def get_live_price(self) -> Optional[float]:
        """Get latest tick price. Falls back to bar price if unavailable."""
        if hasattr(self, '_ticker') and self._ticker:
            # Try last trade price first
            if self._ticker.last and self._ticker.last > 0:
                self.data.current_price = self._ticker.last
                self._price_last_updated = datetime.now()
                return self._ticker.last
            # Try mid price
            if self._ticker.bid and self._ticker.ask and self._ticker.bid > 0:
                mid = (self._ticker.bid + self._ticker.ask) / 2
                self.data.current_price = mid
                self._price_last_updated = datetime.now()
                return mid
            # Try market price
            mp = self._ticker.marketPrice()
            if mp and mp > 0:
                self.data.current_price = mp
                self._price_last_updated = datetime.now()
                return mp
        if self._price_last_updated:
            age = (datetime.now() - self._price_last_updated).total_seconds()
            if age > 60:
                now = datetime.now()
                if (self._stale_price_warned_at is None or
                        (now - self._stale_price_warned_at).total_seconds() > 30):
                    self.logger.warning(
                        f"[DATA] Live price {self.data.current_price} is {age:.0f}s stale")
                    self._stale_price_warned_at = now
        return self.data.current_price

    def stop_tick_price(self):
        """Stop tick price stream."""
        if hasattr(self, '_ticker') and self._ticker:
            try:
                self.ib.cancelMktData(self.contract)
            except Exception:
                pass

    def stop_live_bars(self):
        """Stop live bar subscription."""
        # No callback to remove in poll mode
        self.stop_tick_price()
