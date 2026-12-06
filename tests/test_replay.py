import pytest
from src.transport.replay import ReplayWindow


def test_replay_window_blocks_duplicate():
    w = ReplayWindow()
    rid = b"\x01" * 16
    assert w.check_and_add(rid) is True
    assert w.check_and_add(rid) is False


def test_replay_window_different_ids():
    w = ReplayWindow()
    assert w.check_and_add(b"\x01" * 16) is True
    assert w.check_and_add(b"\x02" * 16) is True
    assert w.check_and_add(b"\x03" * 16) is True