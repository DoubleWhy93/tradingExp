from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from trading_exp.breakout import V1PositionPlan


_STATE_VERSION = 1


@dataclass(frozen=True)
class PersistedPlan:
    symbol: str
    reference: str
    entry_expires_at: str
    target_resolution_reported: bool
    plan: V1PositionPlan


def load_state(path: Path) -> list[PersistedPlan]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    version = raw.get("version")
    if version != _STATE_VERSION:
        raise ValueError(
            f"unsupported paper trade state version {version!r}; expected {_STATE_VERSION}"
        )
    return [
        PersistedPlan(
            symbol=entry["symbol"],
            reference=entry["reference"],
            entry_expires_at=entry["entry_expires_at"],
            target_resolution_reported=bool(entry["target_resolution_reported"]),
            plan=V1PositionPlan(**entry["plan"]),
        )
        for entry in raw.get("active_plans", [])
    ]


def save_state(path: Path, plans: list[PersistedPlan]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": _STATE_VERSION,
        "active_plans": [
            {
                "symbol": p.symbol,
                "reference": p.reference,
                "entry_expires_at": p.entry_expires_at,
                "target_resolution_reported": p.target_resolution_reported,
                "plan": asdict(p.plan),
            }
            for p in plans
        ],
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
