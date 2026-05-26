from types import SimpleNamespace
from datetime import datetime
from pathlib import Path

import pytest

from trading_exp.bars import Bar
from trading_exp.breakout import build_v1_position_plan
from trading_exp.config import IBKRConfig, PaperExecutionConfig, load_breakout_config
from trading_exp.paper_trade import IBKRPaperV1Trader, build_order_instructions, format_order_preview
from trading_exp.paper_trade_cli import (
    ActivePaperPlan,
    _paper_scan_schedule,
    _selected_candidate,
    build_parser,
    main,
    run_scan_cycle,
    scan_candidate_plans,
)


def test_builds_two_protective_entry_groups_for_v1_plan() -> None:
    plan = build_v1_position_plan(100, 90)

    instructions = build_order_instructions(plan)

    assert [(order.label, order.order_type, order.quantity, order.price) for order in instructions] == [
        ("runner_entry", "STP", 10, 100),
        ("runner_stop", "STP", 10, 90),
        ("target_entry", "STP", 10, 100),
        ("target_profit", "LMT", 10, 110),
        ("target_stop", "STP", 10, 90),
    ]
    assert instructions[1].parent_label == "runner_entry"
    assert instructions[4].parent_label == "target_entry"
    assert instructions[1].transmit is True
    assert instructions[4].transmit is True


def test_preview_describes_target_runner_and_loss_cap() -> None:
    preview = format_order_preview("NVDL", build_v1_position_plan(100, 90))

    assert "PAPER V1 PREVIEW NVDL" in preview
    assert "max loss=200.00/200.00" in preview
    assert "runner: BUY STP 10 @ 100.00" in preview
    assert "target: BUY STP 10 @ 100.00" in preview
    assert "SELL LMT 10 @ 110.00" in preview


def test_dry_run_cli_previews_detected_candidate(monkeypatch, capsys) -> None:
    plan = build_v1_position_plan(100, 90)
    candidate = ("NVDL", SimpleNamespace(timestamp="2026-01-02T09:30"), plan)
    monkeypatch.setattr(
        "trading_exp.paper_trade_cli.scan_candidate_plans",
        lambda _config, _symbols: ([candidate], []),
    )
    config = load_breakout_config(Path("config/breakout_15m_watcher.toml"))

    active = run_scan_cycle(config, config.watcher.symbols_file, ["NVDL"], build_parser().parse_args([]), set())

    assert active == {}
    output = capsys.readouterr().out
    assert "Scanning" in output
    assert "PAPER V1 PREVIEW NVDL" in output
    assert "Dry run only" in output


def test_dry_run_cli_reads_configured_symbol_file(monkeypatch, tmp_path: Path, capsys) -> None:
    symbols_file = tmp_path / "symbols.txt"
    symbols_file.write_text("nvdl\n", encoding="utf-8")
    config_file = tmp_path / "config.toml"
    config_file.write_text(f'[watcher]\nsymbols_file = "{symbols_file.as_posix()}"\n', encoding="utf-8")
    captured = []
    monkeypatch.setattr(
        "trading_exp.paper_trade_cli.run_continuous_scanner",
        lambda _config, _path, symbols, _args, _trader: captured.extend(symbols),
    )

    code = main(["--config", str(config_file)])

    assert code == 0
    assert captured == ["NVDL"]


def test_scan_candidate_plans_derives_levels_from_historical_bars(monkeypatch) -> None:
    class FakeBarClient:
        def __init__(self, *_args) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def fetch(self, symbol: str):
            if symbol == "NVDL":
                return [
                    Bar("NVDL", datetime(2026, 1, 2, 9, 15), 95, 100, 90, 97, 1000),
                    Bar("NVDL", datetime(2026, 1, 2, 9, 30), 99, 101, 98, 100.5, 900),
                ]
            return [
                Bar("TSLL", datetime(2026, 1, 2, 9, 15), 10, 11, 9, 10.5, 1000),
                Bar("TSLL", datetime(2026, 1, 2, 9, 30), 10, 11, 9.5, 10, 900),
            ]

    monkeypatch.setattr("trading_exp.paper_trade_cli.IBKRBarClient", FakeBarClient)
    config = load_breakout_config(Path("config/breakout_15m_watcher.toml"))

    candidates, failures = scan_candidate_plans(config, ["NVDL", "TSLL"])

    assert failures == []
    assert [candidate[0] for candidate in candidates] == ["NVDL"]
    assert candidates[0][2].entry_price == 100
    assert candidates[0][2].initial_stop_price == 90


def test_paper_scan_schedule_uses_configurable_execution_period() -> None:
    config = load_breakout_config(Path("config/breakout_15m_watcher.toml"))
    schedule = _paper_scan_schedule(config)

    assert schedule.interval.total_seconds() == 300
    assert not schedule.is_market_time(datetime(2026, 5, 20, 9, 29, tzinfo=schedule.timezone))
    assert schedule.is_market_time(datetime(2026, 5, 20, 9, 30, tzinfo=schedule.timezone))


def test_submission_requires_selection_when_multiple_symbols_trigger() -> None:
    plan = build_v1_position_plan(100, 90)
    candidates = [("NVDL", SimpleNamespace(), plan), ("TSLL", SimpleNamespace(), plan)]

    assert _selected_candidate(candidates, None) is None
    assert _selected_candidate(candidates, "tsll")[0] == "TSLL"


def test_submit_paper_refuses_multiple_unselected_candidates(monkeypatch, capsys) -> None:
    plan = build_v1_position_plan(100, 90)
    monkeypatch.setattr(
        "trading_exp.paper_trade_cli.scan_candidate_plans",
        lambda _config, _symbols: (
            [
                ("NVDL", SimpleNamespace(timestamp="2026-01-02T09:30"), plan),
                ("TSLL", SimpleNamespace(timestamp="2026-01-02T09:30"), plan),
            ],
            [],
        ),
    )

    config = load_breakout_config(Path("config/breakout_15m_watcher.toml"))
    active = run_scan_cycle(
        config,
        config.watcher.symbols_file,
        ["NVDL", "TSLL"],
        build_parser().parse_args(["--submit-paper"]),
        set(),
    )

    assert active == {}
    assert "Cannot submit multiple detected candidates" in capsys.readouterr().out


def test_submit_paper_refuses_stale_detected_candidate(monkeypatch, capsys) -> None:
    plan = build_v1_position_plan(100, 90)
    monkeypatch.setattr(
        "trading_exp.paper_trade_cli.scan_candidate_plans",
        lambda _config, _symbols: (
            [("NVDL", SimpleNamespace(timestamp="2000-01-02T09:30"), plan)],
            [],
        ),
    )

    config = load_breakout_config(Path("config/breakout_15m_watcher.toml"))
    active = run_scan_cycle(
        config,
        config.watcher.symbols_file,
        ["NVDL"],
        build_parser().parse_args(["--submit-paper"]),
        set(),
    )

    assert active == {}
    assert "Cannot submit stale detected candidate" in capsys.readouterr().out


def test_active_paper_plan_previews_distinct_symbol_without_new_submission(
    monkeypatch, capsys
) -> None:
    plan = build_v1_position_plan(100, 90)
    config = load_breakout_config(Path("config/breakout_15m_watcher.toml"))
    today = _today_in_configured_market(config)
    monkeypatch.setattr(
        "trading_exp.paper_trade_cli.scan_candidate_plans",
        lambda _config, _symbols: (
            [("TSLL", SimpleNamespace(timestamp=f"{today}T09:30"), plan)],
            [],
        ),
    )

    class FakeTrader:
        def submit(self, *_args):
            raise AssertionError("concurrent position policy has not been selected")

    trader = FakeTrader()
    existing = {"NVDL": ActivePaperPlan(SimpleNamespace(reference="v1:NVDL:100.0000:90.0000"), plan)}
    result = run_scan_cycle(
        config,
        config.watcher.symbols_file,
        ["TSLL"],
        build_parser().parse_args(["--submit-paper"]),
        set(),
        trader,
        existing,
    )

    assert result is existing
    output = capsys.readouterr().out
    assert "PAPER V1 PREVIEW TSLL" in output
    assert "new candidate previews are not submitted" in output


def test_dry_run_cli_prints_preview(monkeypatch, capsys) -> None:
    plan = build_v1_position_plan(100, 90)
    monkeypatch.setattr(
        "trading_exp.paper_trade_cli.scan_candidate_plans",
        lambda _config, _symbols: (
            [("NVDL", SimpleNamespace(timestamp="2026-01-02T09:30"), plan)],
            [],
        ),
    )

    config = load_breakout_config(Path("config/breakout_15m_watcher.toml"))

    assert run_scan_cycle(config, config.watcher.symbols_file, ["NVDL"], build_parser().parse_args([]), set()) == {}
    output = capsys.readouterr().out
    assert "Detected NVDL from 15-minute bar 2026-01-02T09:30" in output
    assert "PAPER V1 PREVIEW NVDL" in output
    assert "Dry run only" in output


def test_paper_trader_refuses_live_port() -> None:
    try:
        IBKRPaperV1Trader(IBKRConfig(port=7496), PaperExecutionConfig())
    except ValueError as exc:
        assert "paper port 7497" in str(exc)
    else:
        raise AssertionError("live port should not be accepted by the paper trader")


def test_submit_builds_two_attached_day_order_groups_without_connecting() -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.next_id = 100

        def getReqId(self) -> int:
            result = self.next_id
            self.next_id += 1
            return result

    class FakeIB:
        def __init__(self) -> None:
            self.client = FakeClient()
            self.placed = []

        def openTrades(self):
            return []

        def reqAllOpenOrders(self):
            return []

        def positions(self):
            return []

        def qualifyContracts(self, _contract):
            return []

        def placeOrder(self, contract, order):
            trade = SimpleNamespace(contract=contract, order=order)
            self.placed.append(trade)
            return trade

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    submitted = trader.submit("NVDL", build_v1_position_plan(100, 90), 10_000)
    orders = {trade.order.orderRef.rsplit(":", 1)[-1]: trade.order for trade in trader._ib.placed}

    assert submitted.reference == "v1:NVDL:100.0000:90.0000"
    assert orders["runner_entry"].orderType == "STP"
    assert orders["runner_entry"].auxPrice == 100
    assert orders["runner_entry"].transmit is False
    assert orders["runner_stop"].parentId == orders["runner_entry"].orderId
    assert orders["runner_stop"].auxPrice == 90
    assert orders["runner_stop"].transmit is True
    assert orders["target_profit"].parentId == orders["target_entry"].orderId
    assert orders["target_profit"].lmtPrice == 110
    assert orders["target_stop"].parentId == orders["target_entry"].orderId
    assert all(order.tif == "DAY" for order in orders.values())


def test_submit_refuses_existing_ibkr_position_for_symbol() -> None:
    class FakeIB:
        def positions(self):
            return [SimpleNamespace(contract=SimpleNamespace(symbol="NVDL"), position=10)]

        def reqAllOpenOrders(self):
            return []

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    with pytest.raises(RuntimeError, match="existing IBKR paper position"):
        trader.submit("NVDL", build_v1_position_plan(100, 90), 10_000)


def test_submit_refuses_existing_open_order_for_symbol() -> None:
    class FakeIB:
        def positions(self):
            return []

        def reqAllOpenOrders(self):
            return [SimpleNamespace(contract=SimpleNamespace(symbol="NVDL"))]

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    with pytest.raises(RuntimeError, match="existing IBKR paper order"):
        trader.submit("NVDL", build_v1_position_plan(100, 90), 10_000)


def test_submit_refuses_plan_above_configured_position_limit() -> None:
    class FakeIB:
        def positions(self):
            return []

        def reqAllOpenOrders(self):
            return []

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    with pytest.raises(RuntimeError, match="exceeds configured position limit"):
        trader.submit("NVDL", build_v1_position_plan(100, 90), 1_000)


def test_monitor_moves_runner_stop_to_entry_after_target_fill() -> None:
    plan = build_v1_position_plan(100, 90)

    class FilledTrade:
        def __init__(self, quantity: int, stop_price: float | None = None) -> None:
            self._quantity = quantity
            self.order = SimpleNamespace(auxPrice=stop_price)
            self.contract = object()

        def filled(self) -> int:
            return self._quantity

    class FakeIB:
        def __init__(self) -> None:
            self.modified = []

        def sleep(self, _seconds) -> None:
            return None

        def placeOrder(self, contract, order) -> None:
            self.modified.append((contract, order.auxPrice))

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()
    submitted = SimpleNamespace(
        target_profit_trade=FilledTrade(plan.target_leg_quantity),
        target_stop_trade=FilledTrade(0),
        runner_stop_trade=FilledTrade(0, stop_price=plan.initial_stop_price),
    )

    result = trader.monitor_until_target_resolution(submitted, plan)

    assert "runner stop moved to 100.00" in result
    assert trader._ib.modified == [(submitted.runner_stop_trade.contract, 100)]


def _today_in_configured_market(config) -> str:
    return _paper_scan_schedule(config).now().date().isoformat()
