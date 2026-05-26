from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import datetime
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class TradeEvent:
    local_id: int
    timestamp: datetime
    symbol: str
    side: str
    action: str
    action_type: str
    reported_price: float | None
    message: str

    def as_record(self) -> dict[str, object]:
        result = asdict(self)
        result["timestamp"] = self.timestamp.isoformat()
        return result


_PRICE = r"(?P<price>\d+(?:\.\d+)?)"
_SYMBOL = r"(?P<symbol>[A-Za-z][A-Za-z0-9.]*)"
_BUY_PATTERNS = [
    re.compile(rf"{_PRICE}\s*(?P<action>买入了|买入|买回来|加仓了|加仓)\s*{_SYMBOL}", re.IGNORECASE),
]
_SELL_PATTERNS = [
    re.compile(rf"{_PRICE}\s*(?P<action>清仓了|止损了)\s*{_SYMBOL}\s*$", re.IGNORECASE),
    re.compile(
        rf"{_PRICE}\s*(?P<action>(?:(?:再)?卖掉|再卖)(?:了)?(?:一半|一般)?"
        rf"(?:(?:日内|短线)?仓位|(?:日内|短线)?持仓)?)\s*[,，]?\s*{_SYMBOL}\s*[。.!！]?\s*$",
        re.IGNORECASE,
    ),
    re.compile(rf"(?P<symbol>[A-Za-z][A-Za-z0-9.]*)\s*{_PRICE}\s*(?P<action>盘后清仓了)", re.IGNORECASE),
    re.compile(rf"(?P<symbol>[A-Za-z][A-Za-z0-9.]*)\s*(?P<action>平出了)", re.IGNORECASE),
    re.compile(rf"(?P<action>平出了)\s*{_SYMBOL}", re.IGNORECASE),
]
_MULTI_SYMBOL_FLAT_PATTERN = re.compile(
    rf"(?P<symbols>{_SYMBOL.replace('(?P<symbol>', '(?:')}"
    rf"(?:(?:\s*[,，、]\s*|\s+){_SYMBOL.replace('(?P<symbol>', '(?:')})+)"
    r"\s*(?P<action>平出了)",
    re.IGNORECASE,
)


def extract_explicit_trade_events(path: Path, timezone_name: str) -> list[TradeEvent]:
    """Return only messages that explicitly state a trade action."""
    data = json.loads(path.read_text(encoding="utf-8"))
    timezone = ZoneInfo(timezone_name)
    events: list[TradeEvent] = []

    for message in data.get("messages", []):
        content = message.get("content")
        if not isinstance(content, str):
            continue
        primary_text = content.split("[引用", 1)[0].strip()
        parsed_events = _parse_primary_trade_texts(primary_text)
        if not parsed_events:
            continue

        timestamp = datetime.strptime(message["formattedTime"], "%Y-%m-%d %H:%M:%S")
        for parsed in parsed_events:
            events.append(
                TradeEvent(
                    local_id=int(message["localId"]),
                    timestamp=timestamp.replace(tzinfo=timezone),
                    symbol=parsed["symbol"].upper(),
                    side=parsed["side"],
                    action=parsed["action"],
                    action_type=_action_type(parsed["action"]),
                    reported_price=parsed["reported_price"],
                    message=primary_text,
                )
            )

    return events


def write_events_csv(events: list[TradeEvent], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "local_id",
        "timestamp",
        "symbol",
        "side",
        "action",
        "action_type",
        "reported_price",
        "message",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for event in events:
            writer.writerow(event.as_record())


def _parse_primary_trade_texts(text: str) -> list[dict[str, object]]:
    multi_flat = _MULTI_SYMBOL_FLAT_PATTERN.search(text)
    if multi_flat is not None:
        return [
            {
                "symbol": symbol,
                "side": "SELL",
                "action": multi_flat.group("action"),
                "reported_price": None,
            }
            for symbol in re.findall(r"[A-Za-z][A-Za-z0-9.]*", multi_flat.group("symbols"))
        ]

    for pattern in _BUY_PATTERNS:
        match = pattern.search(text)
        if match is not None:
            return [{
                "symbol": match.group("symbol"),
                "side": "BUY",
                "action": match.group("action"),
                "reported_price": float(match.group("price")),
            }]

    for pattern in _SELL_PATTERNS:
        match = pattern.search(text)
        if match is not None:
            raw_price = match.groupdict().get("price")
            return [{
                "symbol": match.group("symbol"),
                "side": "SELL",
                "action": match.group("action"),
                "reported_price": float(raw_price) if raw_price is not None else None,
            }]

    return []


def _action_type(action: str) -> str:
    if "加仓" in action:
        return "ADD"
    if "买回来" in action:
        return "BUY_BACK"
    if "买入" in action:
        return "BUY"
    if "止损" in action:
        return "STOP_OUT"
    if "平出" in action:
        return "BREAKEVEN_EXIT"
    if "清仓" in action:
        return "FULL_EXIT"
    if "卖" in action:
        return "PARTIAL_EXIT"
    return "UNCLASSIFIED"
