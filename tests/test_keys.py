import io
import os
import select

from netwatch.keys import KeyReader, _needs_more_bytes, parse_keys


def test_parse_keys_navigation_and_actions():
    assert parse_keys(b"\x1b[A") == ["up"]
    assert parse_keys(b"\x1b[B") == ["down"]
    assert parse_keys(b"\x1bOA") == ["up"]
    assert parse_keys(b"\x1bOB") == ["down"]
    assert parse_keys(b"\t") == ["tab"]
    assert parse_keys(b"\x1b[Z") == ["shift_tab"]
    assert parse_keys(b"jKpPrRtTeEqQ") == [
        "down", "up", "pause", "pause", "reset", "reset",
        "trace", "trace", "export", "export", "quit", "quit",
    ]


def test_parse_keys_multiple_and_ignores_unknown_csi():
    assert parse_keys(b"\x1b[A\x1b[B") == ["up", "down"]
    assert parse_keys(b"\x1b[C\x1b[1;5A\x1b[15~p") == ["pause"]
    assert parse_keys(b"\x1b") == []
    assert parse_keys(b"xyz") == []


def test_needs_more_bytes():
    assert _needs_more_bytes(b"\x1b") is True
    assert _needs_more_bytes(b"\x1b[") is True
    assert _needs_more_bytes(b"\x1b[1;") is True
    assert _needs_more_bytes(b"\x1bO") is True
    assert _needs_more_bytes(b"\x1b[A") is False
    assert _needs_more_bytes(b"\x1b[15~") is False
    assert _needs_more_bytes(b"p") is False


def test_key_reader_non_tty_safe():
    with KeyReader(stream=io.StringIO()) as reader:
        assert reader.active is False
        assert reader.read_key(0.0) is None


def test_key_reader_split_escape_and_buffering(monkeypatch):
    chunks = iter([b"\x1b", b"[A", b"pr"])
    ready_seq = iter([True, True, True, False])

    def fake_select(rlist, _w, _x, _timeout):
        return (rlist, [], []) if next(ready_seq, False) else ([], [], [])

    def fake_read(_fd, _size):
        return next(chunks, b"")

    monkeypatch.setattr(select, "select", fake_select)
    monkeypatch.setattr(os, "read", fake_read)

    reader = KeyReader(stream=io.StringIO())
    reader._fd = 0
    reader.active = True

    assert reader.read_key(0.0) == "up"
    assert reader.read_key(0.0) == "pause"
    assert reader.read_key(0.0) == "reset"
    assert reader.read_key(0.0) is None
