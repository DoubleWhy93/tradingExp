from pathlib import Path

from trading_exp.config import load_breakout_config, load_config, load_symbols


def test_load_symbols_ignores_comments_blanks_and_duplicates(tmp_path: Path) -> None:
    symbols_file = tmp_path / "symbols.txt"
    symbols_file.write_text("aapl\n\n# nope\nNVDA # comment\naapl\n", encoding="utf-8")

    assert load_symbols(symbols_file) == ["AAPL", "NVDA"]


def test_load_config_defaults_and_overrides(tmp_path: Path) -> None:
    config_file = tmp_path / "watcher.toml"
    config_file.write_text(
        """
[ibkr]
port = 7496

[watcher]
symbols_file = "trend_following_trade.txt"
tolerance_pct = 1.25

[schedule]
interval_minutes = 30
""",
        encoding="utf-8",
    )

    config = load_config(config_file)

    assert config.ibkr.host == "127.0.0.1"
    assert config.ibkr.port == 7496
    assert config.watcher.symbols_file == tmp_path / "trend_following_trade.txt"
    assert config.watcher.ma_period == 7
    assert config.watcher.tolerance_pct == 1.25
    assert config.schedule.loop is True
    assert config.schedule.interval_minutes == 30


def test_load_breakout_config(tmp_path: Path) -> None:
    config_file = tmp_path / "breakout.toml"
    config_file.write_text(
        """
[watcher]
symbols_file = "breakout_trade.txt"
volume_multiplier = 3.0

[schedule]
interval_minutes = 5
""",
        encoding="utf-8",
    )

    config = load_breakout_config(config_file)

    assert config.watcher.symbols_file == tmp_path / "breakout_trade.txt"
    assert config.watcher.bar_size == "15 mins"
    assert config.watcher.volume_multiplier == 3.0
    assert config.watcher.require_volume_confirmation is False
    assert config.watcher.position_budget == 10_000
    assert config.watcher.max_loss_pct_of_position == 2.0
    assert config.schedule.interval_minutes == 5
    assert config.execution.client_id == 34
    assert config.execution.outside_rth is False
    assert config.execution.interval_minutes == 5
    assert config.execution.scan_start == "09:30"
    assert config.execution.scan_end == "16:00"
    assert config.execution.run_immediately is True
