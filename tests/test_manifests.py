import os

import pytest

from specwalk.manifests import write_atomic


def test_write_replaces_the_file_with_utf8_lf_text(tmp_path):
    path = tmp_path / "m.md"
    path.write_bytes(b"old\r\n")

    write_atomic(path, "line ✓\nnext\n")

    assert path.read_bytes() == "line ✓\nnext\n".encode()
    assert [p.name for p in tmp_path.iterdir()] == ["m.md"]


def test_a_failed_write_keeps_the_old_file_and_leaves_no_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / "m.md"
    path.write_bytes(b"old\n")

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        write_atomic(path, "new\n")

    assert path.read_bytes() == b"old\n"
    assert [p.name for p in tmp_path.iterdir()] == ["m.md"]
