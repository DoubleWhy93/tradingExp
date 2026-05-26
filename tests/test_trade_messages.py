import json
from pathlib import Path

from trading_exp.trade_messages import extract_explicit_trade_events


def test_extracts_only_explicit_execution_messages(tmp_path: Path) -> None:
    path = tmp_path / "messages.json"
    path.write_text(
        json.dumps(
            {
                "messages": [
                    {"localId": 1, "formattedTime": "2025-05-29 09:33:55", "content": "58.57买入了nvdl"},
                    {
                        "localId": 2,
                        "formattedTime": "2025-05-29 09:37:59",
                        "content": "58.81清仓了nvdl[引用 招财进宝：58.57买入了nvdl]",
                    },
                    {
                        "localId": 3,
                        "formattedTime": "2025-05-29 10:36:04",
                        "content": "57.04卖掉一半日内仓位,nvdl[引用 招财进宝：55.98买入了nvdl]",
                    },
                    {
                        "localId": 4,
                        "formattedTime": "2025-05-29 10:54:49",
                        "content": "57.59再卖一半日内仓位,nvdl[引用 招财进宝：55.98买入了nvdl]",
                    },
                    {"localId": 5, "formattedTime": "2025-05-29 13:43:29", "content": "Nvdl平出了"},
                    {"localId": 6, "formattedTime": "2025-05-29 10:00:00", "content": "NVDL明天看涨"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    events = extract_explicit_trade_events(path, "America/New_York")

    assert len(events) == 5
    assert events[0].symbol == "NVDL"
    assert events[0].side == "BUY"
    assert events[0].action_type == "BUY"
    assert events[1].side == "SELL"
    assert events[1].action_type == "FULL_EXIT"
    assert events[1].reported_price == 58.81
    assert events[2].symbol == "NVDL"
    assert events[3].reported_price == 57.59
    assert events[4].action_type == "BREAKEVEN_EXIT"
    assert events[4].reported_price is None


def test_extracts_each_symbol_from_multi_symbol_break_even_exit(tmp_path: Path) -> None:
    path = tmp_path / "messages.json"
    path.write_text(
        json.dumps(
            {
                "messages": [
                    {"localId": 1, "formattedTime": "2025-06-27 09:51:49", "content": "Corz crcl 平出了"},
                    {"localId": 2, "formattedTime": "2025-06-27 14:37:17", "content": "Mstx,qs平出了"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    events = extract_explicit_trade_events(path, "America/New_York")

    assert [event.symbol for event in events] == ["CORZ", "CRCL", "MSTX", "QS"]
    assert all(event.action_type == "BREAKEVEN_EXIT" for event in events)


def test_extracts_partial_exit_from_holding_wording_and_punctuation(tmp_path: Path) -> None:
    path = tmp_path / "messages.json"
    path.write_text(
        json.dumps(
            {
                "messages": [
                    {"localId": 1, "formattedTime": "2025-06-27 16:00:36", "content": "70.32卖掉一半持仓,nvdl"},
                    {"localId": 2, "formattedTime": "2025-06-27 16:01:06", "content": "46.67卖掉一半持仓,smcx。"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    events = extract_explicit_trade_events(path, "America/New_York")

    assert [event.symbol for event in events] == ["NVDL", "SMCX"]
    assert all(event.action_type == "PARTIAL_EXIT" for event in events)
    assert [event.reported_price for event in events] == [70.32, 46.67]
