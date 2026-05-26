from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from trading_exp.breakout import V1PositionPlan
from trading_exp.config import IBKRConfig, PaperExecutionConfig


@dataclass
class SubmittedPaperPlan:
    symbol: str
    reference: str
    target_profit_trade: object
    target_stop_trade: object
    runner_stop_trade: object


def _format_good_till_date(expires_at: datetime) -> str:
    if expires_at.tzinfo is None:
        raise ValueError("entry_expires_at must be timezone-aware")
    return expires_at.strftime("%Y%m%d %H:%M:%S ") + str(expires_at.tzinfo)


def format_order_preview(
    symbol: str,
    plan: V1PositionPlan,
    entry_expires_at: datetime | None = None,
) -> str:
    expiry = (
        entry_expires_at.strftime("%Y-%m-%d %H:%M %Z")
        if entry_expires_at is not None
        else "session close"
    )
    lines = [
        (
            f"PAPER V1 PREVIEW {symbol}: limit entry @ {plan.entry_price:.2f} on pullback, "
            f"initial stop={plan.initial_stop_price:.2f}, "
            f"max loss={plan.planned_initial_loss:.2f}/{plan.max_loss_amount:.2f}, "
            f"entry valid until {expiry}"
        ),
        (
            f"  runner: BUY LMT {plan.runner_leg_quantity} @ {plan.entry_price:.2f}; "
            f"SELL STP {plan.runner_leg_quantity} @ {plan.initial_stop_price:.2f}; "
            f"move stop to {plan.stop_after_first_target:.2f} after target fill"
        ),
        (
            f"  target: BUY LMT {plan.target_leg_quantity} @ {plan.entry_price:.2f}; "
            f"SELL LMT {plan.target_leg_quantity} @ {plan.first_target_price:.2f} (OCA); "
            f"SELL STP {plan.target_leg_quantity} @ {plan.initial_stop_price:.2f} (OCA)"
        ),
    ]
    return "\n".join(lines)


class IBKRPaperV1Trader:
    """Submit one explicitly approved V1 plan to the configured paper account."""

    def __init__(self, ibkr_config: IBKRConfig, execution_config: PaperExecutionConfig) -> None:
        if ibkr_config.port != 7497:
            raise ValueError("paper trader requires configured IBKR paper port 7497")
        self._ibkr_config = ibkr_config
        self._execution_config = execution_config
        self._ib = None

    def __enter__(self) -> "IBKRPaperV1Trader":
        from ib_insync import IB

        self._ib = IB()
        self._ib.connect(
            self._ibkr_config.host,
            self._ibkr_config.port,
            clientId=self._execution_config.client_id,
        )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._ib is not None:
            self._ib.disconnect()
            self._ib = None

    def submit(
        self,
        symbol: str,
        plan: V1PositionPlan,
        max_position_value: float,
        entry_expires_at: datetime,
    ) -> SubmittedPaperPlan:
        if self._ib is None:
            raise RuntimeError("IBKRPaperV1Trader must be used as a context manager")

        from ib_insync import Order, Stock

        symbol = symbol.upper()
        self._validate_new_entry(symbol, plan, max_position_value)
        reference = _plan_reference(symbol, plan)
        contract = Stock(
            symbol,
            self._ibkr_config.exchange,
            self._ibkr_config.currency,
        )
        self._ib.qualifyContracts(contract)
        good_till = _format_good_till_date(entry_expires_at)

        target_orders = list(
            self._ib.bracketOrder(
                action="BUY",
                quantity=plan.target_leg_quantity,
                limitPrice=plan.entry_price,
                takeProfitPrice=plan.first_target_price,
                stopLossPrice=plan.initial_stop_price,
            )
        )
        target_parent, target_profit, target_stop = target_orders
        target_oca_group = f"{reference}:target_exits"
        target_parent.tif = "GTD"
        target_parent.goodTillDate = good_till
        target_parent.outsideRth = self._execution_config.outside_rth
        target_parent.orderRef = f"{reference}:target_entry"
        for child, label in (
            (target_profit, "target_profit"),
            (target_stop, "target_stop"),
        ):
            child.tif = "DAY"
            child.outsideRth = self._execution_config.outside_rth
            child.orderRef = f"{reference}:{label}"
            child.ocaGroup = target_oca_group
            child.ocaType = 1

        placed = self._place_group(contract, target_orders)

        runner_parent_id = self._ib.client.getReqId()
        runner_parent = Order(
            orderId=runner_parent_id,
            action="BUY",
            orderType="LMT",
            totalQuantity=plan.runner_leg_quantity,
            lmtPrice=plan.entry_price,
            tif="GTD",
            goodTillDate=good_till,
            transmit=False,
            outsideRth=self._execution_config.outside_rth,
            orderRef=f"{reference}:runner_entry",
        )
        runner_stop = Order(
            orderId=self._ib.client.getReqId(),
            action="SELL",
            orderType="STP",
            totalQuantity=plan.runner_leg_quantity,
            auxPrice=plan.initial_stop_price,
            parentId=runner_parent_id,
            tif="DAY",
            transmit=True,
            outsideRth=self._execution_config.outside_rth,
            orderRef=f"{reference}:runner_stop",
        )
        runner_placed = self._place_group(contract, [runner_parent, runner_stop])

        return SubmittedPaperPlan(
            symbol=symbol,
            reference=reference,
            target_profit_trade=placed[1],
            target_stop_trade=placed[2],
            runner_stop_trade=runner_placed[1],
        )

    def _place_group(self, contract, orders) -> list:
        placed: list = []
        try:
            for order in orders:
                placed.append(self._ib.placeOrder(contract, order))
        except Exception:
            for trade in placed:
                try:
                    self._ib.cancelOrder(trade.order)
                except Exception:
                    pass
            raise
        return placed

    def _validate_new_entry(
        self,
        symbol: str,
        plan: V1PositionPlan,
        max_position_value: float,
    ) -> None:
        if plan.deployed_capital > max_position_value:
            raise RuntimeError(
                f"planned {symbol} allocation {plan.deployed_capital:.2f} exceeds "
                f"configured position limit {max_position_value:.2f}"
            )

        held_symbols = {
            str(position.contract.symbol).upper()
            for position in self._ib.positions()
            if float(position.position) != 0
        }
        if symbol in held_symbols:
            raise RuntimeError(f"existing IBKR paper position already held for {symbol}")

        pending_symbols = {
            str(trade.contract.symbol).upper()
            for trade in self._ib.reqAllOpenOrders()
            if getattr(trade, "contract", None) is not None
        }
        if symbol in pending_symbols:
            raise RuntimeError(f"existing IBKR paper order already open for {symbol}")

    def poll_target_resolution(
        self,
        submitted: SubmittedPaperPlan,
        plan: V1PositionPlan,
    ) -> str | None:
        if self._ib is None:
            raise RuntimeError("IBKRPaperV1Trader must be used as a context manager")

        target_profit = submitted.target_profit_trade
        target_stop = submitted.target_stop_trade
        runner_stop = submitted.runner_stop_trade

        target_filled = (
            target_profit is not None
            and target_profit.filled() >= plan.target_leg_quantity
        )
        if (
            not target_filled
            and target_profit is None
            and target_stop is None
            and runner_stop.order.auxPrice == plan.stop_after_first_target
        ):
            target_filled = True

        if target_filled:
            if runner_stop.order.auxPrice != plan.stop_after_first_target:
                runner_stop.order.auxPrice = plan.stop_after_first_target
                self._ib.placeOrder(runner_stop.contract, runner_stop.order)
            return (
                f"Target leg filled; runner stop moved to "
                f"{plan.stop_after_first_target:.2f}."
            )
        if (
            target_stop is not None
            and target_stop.filled() >= plan.target_leg_quantity
        ):
            return "Target leg stopped out at the initial stop."
        return None

    def reattach(self, reference: str, symbol: str) -> SubmittedPaperPlan | None:
        if self._ib is None:
            raise RuntimeError("IBKRPaperV1Trader must be used as a context manager")

        found = self._find_trades_by_reference(reference)
        runner_stop = found.get("runner_stop")
        if runner_stop is None or runner_stop.isDone():
            return None
        return SubmittedPaperPlan(
            symbol=symbol.upper(),
            reference=reference,
            target_profit_trade=found.get("target_profit"),
            target_stop_trade=found.get("target_stop"),
            runner_stop_trade=runner_stop,
        )

    def _find_trades_by_reference(self, reference: str) -> dict[str, object]:
        prefix = reference + ":"
        found: dict[str, object] = {}
        for trade in self._ib.trades():
            ref = getattr(trade.order, "orderRef", "") or ""
            if not ref.startswith(prefix):
                continue
            label = ref[len(prefix):]
            if label not in found:
                found[label] = trade
        return found


def _plan_reference(symbol: str, plan: V1PositionPlan) -> str:
    return f"v1:{symbol.upper()}:{plan.entry_price:.4f}:{plan.initial_stop_price:.4f}"
