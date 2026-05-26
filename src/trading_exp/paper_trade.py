from __future__ import annotations

from dataclasses import dataclass

from trading_exp.breakout import V1PositionPlan
from trading_exp.config import IBKRConfig, PaperExecutionConfig


@dataclass(frozen=True)
class OrderInstruction:
    label: str
    action: str
    order_type: str
    quantity: int
    price: float
    parent_label: str | None
    transmit: bool


@dataclass
class SubmittedPaperPlan:
    symbol: str
    reference: str
    target_profit_trade: object
    target_stop_trade: object
    runner_stop_trade: object


def build_order_instructions(plan: V1PositionPlan) -> list[OrderInstruction]:
    return [
        OrderInstruction(
            "runner_entry",
            "BUY",
            "STP",
            plan.runner_leg_quantity,
            plan.entry_price,
            None,
            False,
        ),
        OrderInstruction(
            "runner_stop",
            "SELL",
            "STP",
            plan.runner_leg_quantity,
            plan.initial_stop_price,
            "runner_entry",
            True,
        ),
        OrderInstruction(
            "target_entry",
            "BUY",
            "STP",
            plan.target_leg_quantity,
            plan.entry_price,
            None,
            False,
        ),
        OrderInstruction(
            "target_profit",
            "SELL",
            "LMT",
            plan.target_leg_quantity,
            plan.first_target_price,
            "target_entry",
            False,
        ),
        OrderInstruction(
            "target_stop",
            "SELL",
            "STP",
            plan.target_leg_quantity,
            plan.initial_stop_price,
            "target_entry",
            True,
        ),
    ]


def format_order_preview(symbol: str, plan: V1PositionPlan) -> str:
    lines = [
        (
            f"PAPER V1 PREVIEW {symbol}: entry stop={plan.entry_price:.2f}, "
            f"initial stop={plan.initial_stop_price:.2f}, "
            f"max loss={plan.planned_initial_loss:.2f}/{plan.max_loss_amount:.2f}"
        ),
        (
            f"  runner: BUY STP {plan.runner_leg_quantity} @ {plan.entry_price:.2f}; "
            f"SELL STP {plan.runner_leg_quantity} @ {plan.initial_stop_price:.2f}; "
            f"move stop to {plan.stop_after_first_target:.2f} after target fill"
        ),
        (
            f"  target: BUY STP {plan.target_leg_quantity} @ {plan.entry_price:.2f}; "
            f"SELL LMT {plan.target_leg_quantity} @ {plan.first_target_price:.2f}; "
            f"SELL STP {plan.target_leg_quantity} @ {plan.initial_stop_price:.2f}"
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
        instructions = build_order_instructions(plan)
        order_ids = {
            instruction.label: self._ib.client.getReqId()
            for instruction in instructions
        }
        trades: dict[str, object] = {}
        for instruction in instructions:
            order_fields = dict(
                orderId=order_ids[instruction.label],
                action=instruction.action,
                orderType=instruction.order_type,
                totalQuantity=instruction.quantity,
                tif="DAY",
                parentId=order_ids[instruction.parent_label] if instruction.parent_label else 0,
                transmit=instruction.transmit,
                outsideRth=self._execution_config.outside_rth,
                orderRef=f"{reference}:{instruction.label}",
            )
            if instruction.order_type == "STP":
                order_fields["auxPrice"] = instruction.price
            else:
                order_fields["lmtPrice"] = instruction.price
            order = Order(**order_fields)
            trades[instruction.label] = self._ib.placeOrder(contract, order)

        return SubmittedPaperPlan(
            symbol=symbol,
            reference=reference,
            target_profit_trade=trades["target_profit"],
            target_stop_trade=trades["target_stop"],
            runner_stop_trade=trades["runner_stop"],
        )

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

    def monitor_until_target_resolution(
        self,
        submitted: SubmittedPaperPlan,
        plan: V1PositionPlan,
    ) -> str:
        if self._ib is None:
            raise RuntimeError("IBKRPaperV1Trader must be used as a context manager")

        while True:
            self._ib.sleep(1)
            resolution = self.poll_target_resolution(submitted, plan)
            if resolution is not None:
                return resolution

    def poll_target_resolution(
        self,
        submitted: SubmittedPaperPlan,
        plan: V1PositionPlan,
    ) -> str | None:
        if self._ib is None:
            raise RuntimeError("IBKRPaperV1Trader must be used as a context manager")

        if submitted.target_profit_trade.filled() >= plan.target_leg_quantity:
            runner_stop = submitted.runner_stop_trade.order
            runner_stop.auxPrice = plan.stop_after_first_target
            self._ib.placeOrder(submitted.runner_stop_trade.contract, runner_stop)
            return (
                f"Target leg filled; runner stop moved to "
                f"{plan.stop_after_first_target:.2f}."
            )
        if submitted.target_stop_trade.filled() >= plan.target_leg_quantity:
            return "Target leg stopped out; runner stop remains at the initial stop."
        return None


def _plan_reference(symbol: str, plan: V1PositionPlan) -> str:
    return f"v1:{symbol.upper()}:{plan.entry_price:.4f}:{plan.initial_stop_price:.4f}"
