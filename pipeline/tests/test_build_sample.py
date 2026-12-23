import socket
import time

import pytest
from axis_pipeline.cli import main
from pytest_socket import SocketBlockedError


def test_build_sample_runs_offline_fast(lake, capsys):
    with pytest.raises(SocketBlockedError):  # networking really is blocked in this test
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    started = time.perf_counter()
    assert main(["build", "--sample", "--lake", str(lake)]) == 0
    assert time.perf_counter() - started < 30
    out = capsys.readouterr().out
    for table in ("dim_country", "dim_commodity", "fact_trade", "fact_export_supply",
                  "fact_trade_version", "fact_trade_reported_total", "gold_exposure"):
        assert table in out
    assert "190 rows" in out
    # Two rejects remain once Comtrade World rows go to fact_trade_reported_total.
    assert "rejects: 2 (value" in out
