from __future__ import annotations

from datetime import date, time, timedelta
from pathlib import Path

from trading_exp.bars import Bar
from trading_exp.trade_messages import TradeEvent


def render_trade_chart(
    bars: list[Bar],
    events: list[TradeEvent],
    trading_date: date,
    symbol: str,
    output_path: Path,
    market_open: time,
    market_close: time,
    prior_sessions: int = 0,
    assumed_prices: dict[int, float] | None = None,
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    available_dates = sorted({bar.timestamp.date() for bar in bars if bar.timestamp.date() <= trading_date})
    visible_dates = set(available_dates[-(prior_sessions + 1):])
    visible = [
        bar
        for bar in bars
        if bar.timestamp.date() in visible_dates
        and time(4, 0) <= bar.timestamp.time() <= time(20, 0)
    ]
    if not visible:
        raise ValueError(f"No bars found for {symbol} on {trading_date.isoformat()}")
    visible_low = min(bar.low for bar in visible)
    visible_high = max(bar.high for bar in visible)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    figure, (price_axis, volume_axis) = plt.subplots(
        2,
        1,
        figsize=(16, 9),
        sharex=True,
        gridspec_kw={"height_ratios": [3, 1]},
    )

    candle_width = 0.62
    for index, bar in enumerate(visible):
        color = "#18794e" if bar.close >= bar.open else "#c9372c"
        price_axis.vlines(index, bar.low, bar.high, color=color, linewidth=1)
        bottom = min(bar.open, bar.close)
        height = max(abs(bar.close - bar.open), max(bar.close * 0.0002, 0.01))
        price_axis.add_patch(
            Rectangle(
                (index - candle_width / 2, bottom),
                candle_width,
                height,
                facecolor=color,
                edgecolor=color,
            )
        )
        volume_axis.bar(index, bar.volume, color=color, width=0.72, alpha=0.75)

    open_indices = [
        index for index, bar in enumerate(visible) if bar.timestamp.time() == market_open
    ]
    close_indices = [
        index for index, bar in enumerate(visible) if bar.timestamp.time() == market_close
    ]
    for index in open_indices + close_indices:
        price_axis.axvline(index, color="#8c8f94", linestyle="--", linewidth=0.8)
        volume_axis.axvline(index, color="#8c8f94", linestyle="--", linewidth=0.8)

    for event in events:
        event_index = _containing_index(visible, event.timestamp.replace(tzinfo=None))
        if event_index is None:
            continue
        assumed_price = (assumed_prices or {}).get(event.local_id)
        if event.reported_price is None and assumed_price is None:
            price_axis.axvline(event_index, color="#c5221f", linestyle=":", linewidth=0.9)
            price_axis.annotate(
                _event_label(event, assumed_price),
                xy=(event_index, 0.96),
                xycoords=("data", "axes fraction"),
                xytext=(5, 0),
                textcoords="offset points",
                fontsize=8,
                color="#c5221f",
                va="top",
            )
            continue
        plotted_price = (
            event.reported_price
            if event.reported_price is not None
            else assumed_price
        )
        comparable_price = event.reported_price if event.reported_price is not None else assumed_price
        if comparable_price is not None and not (
            visible_low * 0.5 <= comparable_price <= visible_high * 1.5
        ):
            price_axis.text(
                0.01,
                0.03,
                "Reported trade prices omitted: different scale from IBKR bars (check corporate actions).",
                transform=price_axis.transAxes,
                color="#c5221f",
                fontsize=9,
            )
            continue
        marker = "^" if event.side == "BUY" else "v"
        color = "#0b57d0" if event.side == "BUY" else "#c5221f"
        price_axis.scatter(event_index, plotted_price, marker=marker, s=110, color=color, zorder=5)
        price_axis.annotate(
            _event_label(event, assumed_price),
            xy=(event_index, plotted_price),
            xytext=(5, 14 if event.side == "BUY" else -22),
            textcoords="offset points",
            fontsize=8,
            color=color,
        )

    ticks = list(range(0, len(visible), max(1, len(visible) // 10)))
    if len(visible) - 1 not in ticks:
        ticks.append(len(visible) - 1)
    volume_axis.set_xticks(ticks)
    label_format = "%m-%d %H:%M" if len(visible_dates) > 1 else "%H:%M"
    volume_axis.set_xticklabels([visible[index].timestamp.strftime(label_format) for index in ticks])

    context = f" ({prior_sessions} previous session context)" if prior_sessions else ""
    price_axis.set_title(
        f"{symbol} - 15 minute bars with posted trades - {trading_date.isoformat()}{context}"
    )
    price_axis.set_ylabel("Price")
    volume_axis.set_ylabel("Volume")
    volume_axis.set_xlabel("America/New_York time (extended hours shown)")
    price_axis.grid(True, axis="y", alpha=0.2)
    volume_axis.grid(True, axis="y", alpha=0.2)
    figure.tight_layout()
    figure.savefig(output_path, dpi=160)
    plt.close(figure)


def _containing_index(bars: list[Bar], timestamp) -> int | None:
    for index, bar in enumerate(bars):
        if bar.timestamp <= timestamp < bar.timestamp + timedelta(minutes=15):
            return index
    return None


def _event_label(event: TradeEvent, assumed_price: float | None = None) -> str:
    if event.reported_price is not None:
        price = f"{event.reported_price:.2f}"
    elif assumed_price is not None:
        price = f"{assumed_price:.2f} (cost)"
    else:
        price = "cost price unresolved"
    return f"{event.action_type} {price} {event.timestamp.strftime('%H:%M:%S')}"
