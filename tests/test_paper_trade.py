from types import SimpleNamespace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from trading_exp.bars import Bar
from trading_exp.breakout import build_v1_position_plan
from trading_exp.config import IBKRConfig, PaperExecutionConfig, load_breakout_config
from trading_exp.paper_trade import IBKRPaperV1Trader, SubmittedPaperPlan, format_order_preview
from trading_exp.paper_trade_cli import (
    ActivePaperPlan,
    _paper_scan_schedule,
    _persist_active,
    _reattach_persisted,
    _selected_candidate,
    build_parser,
    main,
    run_scan_cycle,
    scan_candidate_plans,
)
from trading_exp.paper_trade_state import PersistedPlan, load_state, save_state


_NY = ZoneInfo("America/New_York")
_ENTRY_EXPIRY = datetime(2026, 1, 2, 11, 30, tzinfo=_NY)


def test_preview_describes_target_runner_and_loss_cap() -> None:
    preview = format_order_preview("NVDL", build_v1_position_plan(100, 90), _ENTRY_EXPIRY)

    assert "PAPER V1 PREVIEW NVDL" in preview
    assert "max loss=200.00/200.00" in preview
    assert "runner: BUY LMT 10 @ 100.00" in preview
    assert "target: BUY LMT 10 @ 100.00" in preview
    assert "SELL LMT 10 @ 110.00 (OCA)" in preview
    assert "SELL STP 10 @ 90.00 (OCA)" in preview
    assert "entry valid until 2026-01-02 11:30" in preview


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


def _build_fake_ib():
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
            self.cancelled = []

        def openTrades(self):
            return []

        def reqAllOpenOrders(self):
            return []

        def positions(self):
            return []

        def qualifyContracts(self, _contract):
            return []

        def bracketOrder(self, action, quantity, limitPrice, takeProfitPrice, stopLossPrice):
            reverse = "SELL" if action == "BUY" else "BUY"
            parent = SimpleNamespace(
                orderId=self.client.getReqId(),
                action=action,
                orderType="LMT",
                totalQuantity=quantity,
                lmtPrice=limitPrice,
                transmit=False,
            )
            take_profit = SimpleNamespace(
                orderId=self.client.getReqId(),
                action=reverse,
                orderType="LMT",
                totalQuantity=quantity,
                lmtPrice=takeProfitPrice,
                parentId=parent.orderId,
                transmit=False,
            )
            stop_loss = SimpleNamespace(
                orderId=self.client.getReqId(),
                action=reverse,
                orderType="STP",
                totalQuantity=quantity,
                auxPrice=stopLossPrice,
                parentId=parent.orderId,
                transmit=True,
            )
            return [parent, take_profit, stop_loss]

        def placeOrder(self, contract, order):
            trade = SimpleNamespace(contract=contract, order=order)
            self.placed.append(trade)
            return trade

        def cancelOrder(self, order):
            self.cancelled.append(order)

    return FakeIB()


def test_submit_builds_target_bracket_with_oca_and_separate_runner() -> None:
    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = _build_fake_ib()

    submitted = trader.submit(
        "NVDL", build_v1_position_plan(100, 90), 10_000, _ENTRY_EXPIRY
    )
    orders = {trade.order.orderRef.rsplit(":", 1)[-1]: trade.order for trade in trader._ib.placed}

    assert submitted.reference == "v1:NVDL:100.0000:90.0000"

    assert orders["target_entry"].orderType == "LMT"
    assert orders["target_entry"].lmtPrice == 100
    assert orders["target_entry"].tif == "GTD"
    assert orders["target_entry"].goodTillDate.startswith("20260102 11:30:00 America/New_York")
    assert orders["target_entry"].transmit is False

    assert orders["target_profit"].lmtPrice == 110
    assert orders["target_profit"].parentId == orders["target_entry"].orderId
    assert orders["target_stop"].auxPrice == 90
    assert orders["target_stop"].parentId == orders["target_entry"].orderId
    assert orders["target_profit"].ocaGroup
    assert orders["target_profit"].ocaGroup == orders["target_stop"].ocaGroup
    assert orders["target_profit"].ocaType == 1
    assert orders["target_stop"].ocaType == 1

    assert orders["runner_entry"].orderType == "LMT"
    assert orders["runner_entry"].lmtPrice == 100
    assert orders["runner_entry"].tif == "GTD"
    assert orders["runner_entry"].transmit is False
    assert orders["runner_stop"].parentId == orders["runner_entry"].orderId
    assert orders["runner_stop"].auxPrice == 90
    assert orders["runner_stop"].transmit is True


def test_submit_rolls_back_target_orders_when_runner_placement_fails() -> None:
    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    fake_ib = _build_fake_ib()
    trader._ib = fake_ib

    real_place = fake_ib.placeOrder

    def fail_on_runner(contract, order):
        if getattr(order, "orderRef", "").endswith(":runner_stop"):
            raise RuntimeError("simulated runner placement failure")
        return real_place(contract, order)

    fake_ib.placeOrder = fail_on_runner

    with pytest.raises(RuntimeError, match="simulated runner placement failure"):
        trader.submit("NVDL", build_v1_position_plan(100, 90), 10_000, _ENTRY_EXPIRY)

    cancelled_refs = {order.orderRef for order in fake_ib.cancelled}
    assert any(ref.endswith(":runner_entry") for ref in cancelled_refs)


def test_submit_refuses_existing_ibkr_position_for_symbol() -> None:
    class FakeIB:
        def positions(self):
            return [SimpleNamespace(contract=SimpleNamespace(symbol="NVDL"), position=10)]

        def reqAllOpenOrders(self):
            return []

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    with pytest.raises(RuntimeError, match="existing IBKR paper position"):
        trader.submit("NVDL", build_v1_position_plan(100, 90), 10_000, _ENTRY_EXPIRY)


def test_submit_refuses_existing_open_order_for_symbol() -> None:
    class FakeIB:
        def positions(self):
            return []

        def reqAllOpenOrders(self):
            return [SimpleNamespace(contract=SimpleNamespace(symbol="NVDL"))]

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    with pytest.raises(RuntimeError, match="existing IBKR paper order"):
        trader.submit("NVDL", build_v1_position_plan(100, 90), 10_000, _ENTRY_EXPIRY)


def test_submit_refuses_plan_above_configured_position_limit() -> None:
    class FakeIB:
        def positions(self):
            return []

        def reqAllOpenOrders(self):
            return []

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    with pytest.raises(RuntimeError, match="exceeds configured position limit"):
        trader.submit("NVDL", build_v1_position_plan(100, 90), 1_000, _ENTRY_EXPIRY)


def test_poll_moves_runner_stop_to_entry_after_target_fill_only_once() -> None:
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

        def placeOrder(self, contract, order) -> None:
            self.modified.append((contract, order.auxPrice))

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()
    submitted = SimpleNamespace(
        target_profit_trade=FilledTrade(plan.target_leg_quantity),
        target_stop_trade=FilledTrade(0),
        runner_stop_trade=FilledTrade(0, stop_price=plan.initial_stop_price),
    )

    first = trader.poll_target_resolution(submitted, plan)
    second = trader.poll_target_resolution(submitted, plan)

    assert "runner stop moved to 100.00" in first
    assert "runner stop moved to 100.00" in second
    assert trader._ib.modified == [(submitted.runner_stop_trade.contract, 100)]


def _today_in_configured_market(config) -> str:
    return _paper_scan_schedule(config).now().date().isoformat()


def test_state_round_trip_preserves_plan(tmp_path: Path) -> None:
    plan = build_v1_position_plan(100, 90)
    persisted = PersistedPlan(
        symbol="NVDL",
        reference="v1:NVDL:100.0000:90.0000",
        entry_expires_at="2026-01-02T11:30:00-05:00",
        target_resolution_reported=False,
        plan=plan,
    )
    path = tmp_path / "state.json"

    save_state(path, [persisted])
    loaded = load_state(path)

    assert loaded == [persisted]


def test_state_load_rejects_unknown_version(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text('{"version": 999, "active_plans": []}', encoding="utf-8")

    with pytest.raises(ValueError, match="unsupported paper trade state version"):
        load_state(path)


def test_state_load_returns_empty_when_file_missing(tmp_path: Path) -> None:
    assert load_state(tmp_path / "missing.json") == []


def test_reattach_recovers_open_trades_by_orderref_prefix() -> None:
    reference = "v1:NVDL:100.0000:90.0000"

    def trade(label: str, *, done: bool = False, aux_price: float | None = None) -> SimpleNamespace:
        order = SimpleNamespace(orderRef=f"{reference}:{label}", auxPrice=aux_price)
        return SimpleNamespace(
            order=order,
            contract=SimpleNamespace(symbol="NVDL"),
            _done=done,
            isDone=lambda: done,
        )

    class FakeIB:
        def __init__(self) -> None:
            self._trades = [
                trade("target_profit"),
                trade("target_stop"),
                trade("runner_stop", aux_price=90),
                trade("unrelated_order_for_other_symbol"),
            ]
            self._trades[3].order.orderRef = "v1:OTHER:50.0000:40.0000:runner_stop"

        def trades(self):
            return self._trades

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    submitted = trader.reattach(reference, "nvdl")

    assert submitted is not None
    assert submitted.symbol == "NVDL"
    assert submitted.reference == reference
    assert submitted.runner_stop_trade.order.auxPrice == 90
    assert submitted.target_profit_trade.order.orderRef.endswith(":target_profit")
    assert submitted.target_stop_trade.order.orderRef.endswith(":target_stop")


def test_reattach_returns_none_when_runner_stop_is_done() -> None:
    reference = "v1:NVDL:100.0000:90.0000"

    class DoneTrade:
        def __init__(self) -> None:
            self.order = SimpleNamespace(orderRef=f"{reference}:runner_stop", auxPrice=90)
            self.contract = SimpleNamespace(symbol="NVDL")

        def isDone(self) -> bool:
            return True

    class FakeIB:
        def trades(self):
            return [DoneTrade()]

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    assert trader.reattach(reference, "NVDL") is None


def test_poll_infers_target_fill_from_runner_stop_when_target_trades_missing() -> None:
    plan = build_v1_position_plan(100, 90)

    runner_stop = SimpleNamespace(
        order=SimpleNamespace(auxPrice=plan.stop_after_first_target),
        contract=object(),
    )
    submitted = SimpleNamespace(
        target_profit_trade=None,
        target_stop_trade=None,
        runner_stop_trade=runner_stop,
    )

    class FakeIB:
        def __init__(self) -> None:
            self.modified = []

        def placeOrder(self, contract, order) -> None:
            self.modified.append((contract, order.auxPrice))

    trader = IBKRPaperV1Trader(IBKRConfig(), PaperExecutionConfig())
    trader._ib = FakeIB()

    result = trader.poll_target_resolution(submitted, plan)

    assert "runner stop moved to 100.00" in result
    assert trader._ib.modified == []


def test_persist_round_trip_through_cli_helpers(tmp_path: Path) -> None:
    plan = build_v1_position_plan(100, 90)
    submitted = SubmittedPaperPlan(
        symbol="NVDL",
        reference="v1:NVDL:100.0000:90.0000",
        target_profit_trade=None,
        target_stop_trade=None,
        runner_stop_trade=None,
    )
    active = {
        "NVDL": ActivePaperPlan(
            submitted=submitted,
            plan=plan,
            entry_expires_at=_ENTRY_EXPIRY,
            target_resolution_reported=True,
        )
    }
    state_path = tmp_path / "state.json"

    _persist_active(active, state_path)
    loaded = load_state(state_path)

    assert len(loaded) == 1
    assert loaded[0].symbol == "NVDL"
    assert loaded[0].reference == "v1:NVDL:100.0000:90.0000"
    assert loaded[0].target_resolution_reported is True
    assert loaded[0].plan == plan
    assert loaded[0].entry_expires_at == _ENTRY_EXPIRY.isoformat()


def test_reattach_persisted_drops_plans_with_no_live_orders(tmp_path: Path, capsys) -> None:
    plan = build_v1_position_plan(100, 90)
    state_path = tmp_path / "state.json"
    save_state(state_path, [
        PersistedPlan(
            symbol="NVDL",
            reference="v1:NVDL:100.0000:90.0000",
            entry_expires_at=_ENTRY_EXPIRY.isoformat(),
            target_resolution_reported=False,
            plan=plan,
        )
    ])

    class FakeTrader:
        def reattach(self, _reference, _symbol):
            return None

    active = _reattach_persisted(FakeTrader(), state_path)

    assert active == {}
    assert load_state(state_path) == []
    assert "no live orders" in capsys.readouterr().out


def test_reattach_persisted_rebuilds_active_dict(tmp_path: Path, capsys) -> None:
    plan = build_v1_position_plan(100, 90)
    state_path = tmp_path / "state.json"
    save_state(state_path, [
        PersistedPlan(
            symbol="NVDL",
            reference="v1:NVDL:100.0000:90.0000",
            entry_expires_at=_ENTRY_EXPIRY.isoformat(),
            target_resolution_reported=True,
            plan=plan,
        )
    ])
    rebuilt = SubmittedPaperPlan(
        symbol="NVDL",
        reference="v1:NVDL:100.0000:90.0000",
        target_profit_trade=None,
        target_stop_trade=None,
        runner_stop_trade=SimpleNamespace(),
    )

    class FakeTrader:
        def __init__(self) -> None:
            self.calls = []

        def reattach(self, reference, symbol):
            self.calls.append((reference, symbol))
            return rebuilt

    trader = FakeTrader()
    active = _reattach_persisted(trader, state_path)

    assert list(active) == ["NVDL"]
    assert active["NVDL"].submitted is rebuilt
    assert active["NVDL"].target_resolution_reported is True
    assert active["NVDL"].entry_expires_at == _ENTRY_EXPIRY
    assert trader.calls == [("v1:NVDL:100.0000:90.0000", "NVDL")]
    assert "reattached existing paper plan" in capsys.readouterr().out
