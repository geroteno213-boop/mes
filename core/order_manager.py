"""
MNQ Trading Bot - Order Manager
================================
Handles order execution with IB TWS
"""

import logging
import time
from typing import Optional, Tuple
from datetime import datetime
from dataclasses import dataclass

from ib_insync import IB, Contract, MarketOrder, LimitOrder, StopOrder, Trade

from config.settings import (
    CONTRACT_CONFIG, ACTIVE_SYMBOL, get_multiplier, validate_price
)


@dataclass
class OrderResult:
    """Result of order execution"""
    success: bool
    order_id: int
    fill_price: float
    filled_quantity: int
    status: str
    error_message: str = ""


class OrderManager:
    """
    Manages order execution with Interactive Brokers
    
    Features:
    - Market orders for fast execution
    - Order status monitoring
    - Fill price tracking
    - Error handling with retries
    
    IMPORTANT:
    - Use time.sleep() not ib.sleep() in this class!
    - Always validate prices before orders
    """
    
    def __init__(self, ib: IB, contract: Contract):
        self.ib = ib
        self.contract = contract
        self.logger = logging.getLogger('MNQ_BOT.orders')
        self.symbol = contract.symbol if contract else ACTIVE_SYMBOL
        
        # Track open orders
        self._open_trades: dict = {}
    
    def execute_market_order(self, action: str, quantity: int) -> OrderResult:
        """
        Execute market order
        
        Args:
            action: 'BUY' or 'SELL'
            quantity: Number of contracts
            
        Returns:
            OrderResult with execution details
        """
        self.logger.info(f"Executing {action} {quantity} {self.symbol}...")
        
        try:
            # Create market order — IOC forces immediate fill/cancel,
            # overriding any TWS preset that would change TIF to GTC.
            order = MarketOrder(action, quantity)
            order.tif = 'IOC'

            # Place order
            trade = self.ib.placeOrder(self.contract, order)
            
            # Wait for fill (use time.sleep, NOT ib.sleep!)
            fill_result = self._wait_for_fill(trade)
            
            if fill_result.success:
                self.logger.info(
                    f"✅ Order filled | {action} {quantity} @ {fill_result.fill_price:.2f}"
                )
            else:
                self.logger.error(f"❌ Order failed: {fill_result.error_message}")
            
            return fill_result
            
        except Exception as e:
            self.logger.error(f"Order execution error: {e}")
            return OrderResult(
                success=False,
                order_id=0,
                fill_price=0,
                filled_quantity=0,
                status="ERROR",
                error_message=str(e)
            )
    
    def _wait_for_fill(self, trade: Trade, timeout: int = 5) -> OrderResult:
        """
        Wait for order to be filled
        
        IMPORTANT: Uses time.sleep() not ib.sleep()!
        """
        start_time = time.time()
        
        while not trade.isDone() and (time.time() - start_time) < timeout:
            # Use time.sleep, NOT ib.sleep!
            time.sleep(0.5)
            
            # Update IB state (this is safe to call)
            self.ib.sleep(0)
            
            # Check for rejection
            if trade.orderStatus.status == 'Cancelled':
                return OrderResult(
                    success=False,
                    order_id=trade.order.orderId,
                    fill_price=0,
                    filled_quantity=0,
                    status='Cancelled',
                    error_message="Order was cancelled"
                )
        
        # Check final status
        if trade.orderStatus.status == 'Filled':
            # Get fill price
            fill_price = trade.orderStatus.avgFillPrice
            if fill_price == 0 and trade.fills:
                fill_price = trade.fills[-1].execution.price

            filled_qty = int(trade.orderStatus.filled)
            requested_qty = int(trade.order.totalQuantity)
            if filled_qty < requested_qty:
                self.logger.warning(
                    f"[OM] Partial fill: requested {requested_qty}, got {filled_qty} "
                    f"— position size will be {filled_qty}. Adjust exit qty accordingly.")

            return OrderResult(
                success=True,
                order_id=trade.order.orderId,
                fill_price=fill_price,
                filled_quantity=filled_qty,
                status='Filled'
            )
        
        elif trade.orderStatus.status == 'Submitted' or trade.orderStatus.status == 'PreSubmitted':
            # Still pending after timeout
            self.logger.warning(f"Order still pending after {timeout}s")
            return OrderResult(
                success=False,
                order_id=trade.order.orderId,
                fill_price=0,
                filled_quantity=0,
                status=trade.orderStatus.status,
                error_message=f"Order pending after {timeout}s timeout"
            )
        
        else:
            return OrderResult(
                success=False,
                order_id=trade.order.orderId,
                fill_price=0,
                filled_quantity=0,
                status=trade.orderStatus.status,
                error_message=f"Unexpected status: {trade.orderStatus.status}"
            )
    
    def close_position(self, side: str, quantity: int) -> OrderResult:
        """
        Close an open position
        
        Args:
            side: Current position side ('LONG' or 'SHORT')
            quantity: Number of contracts to close
            
        Returns:
            OrderResult with execution details
        """
        # To close: SELL for LONG, BUY for SHORT
        action = 'SELL' if side == 'LONG' else 'BUY'
        
        self.logger.info(f"Closing {side} position: {action} {quantity}")
        return self.execute_market_order(action, quantity)
    
    def get_position_from_tws(self) -> Optional[Tuple[int, float]]:
        """
        Get current position from TWS
        
        Returns:
            (quantity, avg_cost) or None if no position
            
        IMPORTANT: avgCost must be divided by multiplier!
        """
        try:
            positions = self.ib.positions()
            
            for pos in positions:
                if pos.contract.symbol == self.symbol:
                    quantity = int(pos.position)
                    
                    # IMPORTANT: Divide avgCost by multiplier!
                    multiplier = get_multiplier(self.symbol)
                    entry_price = pos.avgCost / multiplier
                    
                    # Validate entry price
                    if not validate_price(entry_price, self.symbol):
                        self.logger.warning(
                            f"[OM] Invalid avgCost for {self.symbol} orphan "
                            f"(raw={pos.avgCost}) — using market price as fallback")
                        try:
                            mkt = self.get_current_price()
                            entry_price = mkt if (mkt and mkt > 0) else 0.0
                        except Exception:
                            entry_price = 0.0
                    
                    self.logger.info(
                        f"Position found: {quantity} {self.symbol} @ {entry_price:.2f}"
                    )
                    return quantity, entry_price
            
            return None
            
        except Exception as e:
            self.logger.error(f"Error getting position: {e}")
            return None
    
    def cancel_all_orders(self):
        """Cancel all open orders"""
        try:
            open_orders = self.ib.openOrders()
            for order in open_orders:
                self.ib.cancelOrder(order)
                self.logger.info(f"Cancelled order: {order.orderId}")
        except Exception as e:
            self.logger.error(f"Error cancelling orders: {e}")
    
    def get_current_price(self) -> float:
        """Get current market price"""
        try:
            ticker = self.ib.reqMktData(self.contract, '', False, False)
            time.sleep(1)  # Wait for data
            
            price = ticker.marketPrice()
            if price and price > 0:
                return price
            
            # Fallback to last price
            if ticker.last and ticker.last > 0:
                return ticker.last
            
            return 0
            
        except Exception as e:
            self.logger.error(f"Error getting price: {e}")
            return 0

