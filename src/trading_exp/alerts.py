from __future__ import annotations

import json
from dataclasses import asdict

from trading_exp.signals import MovingAverageAlert, SymbolCheck


def format_alert(alert: MovingAverageAlert, output_format: str = "text") -> str:
    if output_format == "json":
        return json.dumps(asdict(alert), sort_keys=True)

    return (
        f"ALERT {alert.symbol} {alert.timestamp}: close={alert.close:.2f}, "
        f"low={alert.low:.2f}, SMA{alert.period}={alert.moving_average:.2f}, "
        f"distance={alert.distance_pct:+.2f}% ({alert.reason})"
    )


def format_check(check: SymbolCheck) -> str:
    symbol = check.symbol or "UNKNOWN"
    status = "OK" if check.ok else "SKIP"
    return f"{status} {symbol}: {check.message}"
