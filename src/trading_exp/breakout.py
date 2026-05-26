from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import time
from math import floor

from trading_exp.bars import Bar


@dataclass(frozen=True)
class V1PositionPlan:
    entry_price: float
    initial_stop_price: float
    risk_per_share: float
    first_target_price: float
    first_target_fraction: float
    stop_after_first_target: float
    position_budget: float
    budget_limited_quantity: int
    risk_limited_quantity: int
    total_quantity: int
    target_leg_quantity: int
    runner_leg_quantity: int
    deployed_capital: float
    planned_initial_loss: float
    planned_initial_loss_pct: float
    max_loss_pct_of_position: float
    max_loss_amount: float
    quantity_constraint: str


@dataclass(frozen=True)
class BreakoutAlert:
    symbol: str
    timestamp: str
    current_price: float
    previous_high: float
    breakout_pct: float
    entry_price: float
    initial_stop_price: float
    risk_per_share: float
    first_target_price: float
    first_target_fraction: float
    stop_after_first_target: float
    position_budget: float
    budget_limited_quantity: int
    risk_limited_quantity: int
    total_quantity: int
    target_leg_quantity: int
    runner_leg_quantity: int
    deployed_capital: float
    planned_initial_loss: float
    planned_initial_loss_pct: float
    max_loss_pct_of_position: float
    max_loss_amount: float
    quantity_constraint: str
    volume: int
    average_volume: float | None
    relative_volume: float | None
    volume_lookback: int
    volume_multiplier: float
    volume_reference: str
    volume_confirmed: bool | None
    reason: str


@dataclass(frozen=True)
class BreakoutCheck:
    symbol: str
    ok: bool
    alert: BreakoutAlert | None = None
    message: str = ""


def build_v1_position_plan(
    entry_price: float,
    initial_stop_price: float,
    position_budget: float = 10_000.0,
    max_loss_pct_of_position: float = 2.0,
) -> V1PositionPlan:
    if entry_price <= 0:
        raise ValueError("entry_price must be positive")
    if initial_stop_price < 0:
        raise ValueError("initial_stop_price cannot be negative")
    if position_budget <= 0:
        raise ValueError("position_budget must be positive")
    if max_loss_pct_of_position <= 0:
        raise ValueError("max_loss_pct_of_position must be positive")

    risk_per_share = entry_price - initial_stop_price
    if risk_per_share <= 0:
        raise ValueError("breakout entry must be above stop price")

    max_loss_amount = position_budget * max_loss_pct_of_position / 100
    budget_limited_quantity = floor(position_budget / entry_price)
    risk_limited_quantity = floor(max_loss_amount / risk_per_share)
    total_quantity = min(budget_limited_quantity, risk_limited_quantity)
    if total_quantity < 2:
        raise ValueError(
            "position budget and loss cap must permit at least 2 shares "
            "for two planned legs"
        )

    target_leg_quantity = total_quantity // 2
    runner_leg_quantity = total_quantity - target_leg_quantity
    deployed_capital = total_quantity * entry_price
    planned_initial_loss = total_quantity * risk_per_share
    planned_initial_loss_pct = planned_initial_loss / position_budget * 100
    quantity_constraint = (
        "risk_cap" if risk_limited_quantity < budget_limited_quantity else "position_budget"
    )
    return V1PositionPlan(
        entry_price=entry_price,
        initial_stop_price=initial_stop_price,
        risk_per_share=risk_per_share,
        first_target_price=entry_price + risk_per_share,
        first_target_fraction=0.5,
        stop_after_first_target=entry_price,
        position_budget=position_budget,
        budget_limited_quantity=budget_limited_quantity,
        risk_limited_quantity=risk_limited_quantity,
        total_quantity=total_quantity,
        target_leg_quantity=target_leg_quantity,
        runner_leg_quantity=runner_leg_quantity,
        deployed_capital=deployed_capital,
        planned_initial_loss=planned_initial_loss,
        planned_initial_loss_pct=planned_initial_loss_pct,
        max_loss_pct_of_position=max_loss_pct_of_position,
        max_loss_amount=max_loss_amount,
        quantity_constraint=quantity_constraint,
    )


def check_15m_breakout(
    bars: list[Bar],
    breakout_buffer_pct: float = 0.0,
    volume_lookback: int = 20,
    volume_multiplier: float = 2.0,
    min_volume: int = 1,
    market_open: str = "09:30",
    require_volume_confirmation: bool = False,
    position_budget: float = 10_000.0,
    max_loss_pct_of_position: float = 2.0,
) -> BreakoutCheck:
    """Build a V1 trade plan when price breaks the preceding 15-minute high."""
    if not bars:
        return BreakoutCheck(symbol="", ok=False, message="no bars returned")

    symbol = bars[-1].symbol
    if breakout_buffer_pct < 0:
        return BreakoutCheck(symbol=symbol, ok=False, message="breakout_buffer_pct cannot be negative")
    if volume_lookback <= 0:
        return BreakoutCheck(symbol=symbol, ok=False, message="volume_lookback must be positive")
    if volume_multiplier <= 0:
        return BreakoutCheck(symbol=symbol, ok=False, message="volume_multiplier must be positive")
    ordered = sorted(bars, key=lambda bar: bar.timestamp)
    if len(ordered) < 2:
        return BreakoutCheck(symbol=symbol, ok=False, message=f"need at least 2 bars, got {len(ordered)}")

    latest = ordered[-1]
    previous = ordered[-2]
    if (
        previous.high <= 0
        or previous.low < 0
        or previous.high < previous.low
        or latest.high <= 0
        or latest.low < 0
        or latest.high < latest.low
    ):
        return BreakoutCheck(
            symbol=symbol,
            ok=False,
            message="invalid non-positive or inverted IBKR bar values",
        )
    opening_time = _parse_hhmm(market_open)
    volume_reference, reference_volume = _volume_reference(
        ordered,
        latest,
        opening_time,
        volume_lookback,
    )
    if reference_volume is None and require_volume_confirmation:
        return BreakoutCheck(
            symbol=symbol,
            ok=False,
            message=(
                f"need prior {market_open} opening candle volume for "
                f"{latest.timestamp.date().isoformat()}"
            ),
        )

    current_price = latest.close
    entry_price = previous.high * (1 + breakout_buffer_pct / 100)
    breakout_pct = (latest.high - previous.high) / previous.high * 100
    relative_volume = (
        latest.volume / reference_volume
        if reference_volume is not None and reference_volume > 0
        else None
    )

    price_broke_out = latest.high > entry_price
    volume_confirmed = (
        latest.volume >= min_volume and relative_volume >= volume_multiplier
        if relative_volume is not None
        else None
    )

    if price_broke_out and (not require_volume_confirmation or volume_confirmed is True):
        try:
            plan = build_v1_position_plan(
                entry_price,
                previous.low,
                position_budget,
                max_loss_pct_of_position,
            )
        except ValueError as exc:
            return BreakoutCheck(symbol=symbol, ok=False, message=str(exc))
        return BreakoutCheck(
            symbol=symbol,
            ok=True,
            alert=BreakoutAlert(
                symbol=symbol,
                timestamp=latest.timestamp.isoformat(timespec="minutes"),
                current_price=current_price,
                previous_high=previous.high,
                breakout_pct=breakout_pct,
                entry_price=plan.entry_price,
                initial_stop_price=plan.initial_stop_price,
                risk_per_share=plan.risk_per_share,
                first_target_price=plan.first_target_price,
                first_target_fraction=plan.first_target_fraction,
                stop_after_first_target=plan.stop_after_first_target,
                position_budget=plan.position_budget,
                budget_limited_quantity=plan.budget_limited_quantity,
                risk_limited_quantity=plan.risk_limited_quantity,
                total_quantity=plan.total_quantity,
                target_leg_quantity=plan.target_leg_quantity,
                runner_leg_quantity=plan.runner_leg_quantity,
                deployed_capital=plan.deployed_capital,
                planned_initial_loss=plan.planned_initial_loss,
                planned_initial_loss_pct=plan.planned_initial_loss_pct,
                max_loss_pct_of_position=plan.max_loss_pct_of_position,
                max_loss_amount=plan.max_loss_amount,
                quantity_constraint=plan.quantity_constraint,
                volume=latest.volume,
                average_volume=reference_volume,
                relative_volume=relative_volume,
                volume_lookback=volume_lookback,
                volume_multiplier=volume_multiplier,
                volume_reference=volume_reference,
                volume_confirmed=volume_confirmed,
                reason=(
                    "price broke previous 15-minute high; V1 creates a 1R target leg "
                    "and an open-ended runner leg sharing the same initial stop"
                ),
            ),
        )

    volume_text = (
        f"{relative_volume:.2f}x vs {volume_reference}"
        if relative_volume is not None
        else f"unavailable vs {volume_reference}"
    )
    return BreakoutCheck(
        symbol=symbol,
        ok=True,
        message=(
            f"no alert: price={current_price:.2f}, prior_high={previous.high:.2f}, "
            f"trigger_high={latest.high:.2f}, breakout={breakout_pct:+.2f}%, "
            f"rel_volume={volume_text}"
        ),
    )


def format_breakout_alert(alert: BreakoutAlert, output_format: str = "text") -> str:
    if output_format == "json":
        return json.dumps(asdict(alert), sort_keys=True)

    volume_text = (
        f"{alert.relative_volume:.2f}x {alert.volume_reference} {alert.average_volume:.0f}"
        if alert.relative_volume is not None and alert.average_volume is not None
        else f"n/a ({alert.volume_reference})"
    )
    return (
        f"TRADE PLAN {alert.symbol} {alert.timestamp}: entry={alert.entry_price:.2f}, "
        f"stop={alert.initial_stop_price:.2f}, risk/share={alert.risk_per_share:.2f}, "
        f"qty={alert.total_quantity} "
        f"[target_leg={alert.target_leg_quantity}@{alert.first_target_price:.2f}, "
        f"runner_leg={alert.runner_leg_quantity}@no_fixed_target], "
        f"stop_after_target1={alert.stop_after_first_target:.2f}, "
        f"deployed={alert.deployed_capital:.2f}/{alert.position_budget:.2f} "
        f"({alert.quantity_constraint}), "
        f"initial_loss={alert.planned_initial_loss:.2f} "
        f"({alert.planned_initial_loss_pct:.2f}% of budget; "
        f"limit={alert.max_loss_amount:.2f}); "
        f"trigger_bar_high={alert.previous_high:.2f}, current={alert.current_price:.2f}, "
        f"volume={alert.volume} ({volume_text})"
    )


def _volume_reference(
    ordered: list[Bar],
    latest: Bar,
    market_open: time,
    volume_lookback: int,
) -> tuple[str, float | None]:
    if latest.timestamp.time().replace(second=0, microsecond=0) == market_open:
        prior_opening_bars = [
            bar
            for bar in ordered[:-1]
            if bar.timestamp.date() < latest.timestamp.date()
            and bar.timestamp.time().replace(second=0, microsecond=0) == market_open
        ]
        if not prior_opening_bars:
            return "previous trading day opening volume", None
        return "previous trading day opening volume", float(prior_opening_bars[-1].volume)

    if len(ordered) < volume_lookback + 1:
        return f"average prior {volume_lookback} candle volume", None

    volume_sample = ordered[-(volume_lookback + 1):-1]
    average_volume = sum(bar.volume for bar in volume_sample) / len(volume_sample)
    return f"average prior {volume_lookback} candle volume", average_volume


def _parse_hhmm(value: str) -> time:
    hour, minute = value.split(":", 1)
    return time(hour=int(hour), minute=int(minute))
