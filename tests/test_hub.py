import hashlib

from specwalk.hub import FakeDownloader, HubFile


def test_fake_writes_synthetic_files_with_known_digests(tmp_path):
    fake = FakeDownloader({"config.json": b"{}", "onnx/model.onnx": b""}, commit="c" * 40)

    commit = fake.download("org/model", "main", tmp_path / "models")

    assert commit == "c" * 40
    digests = {
        p.relative_to(tmp_path / "models").as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (tmp_path / "models").rglob("*")
        if p.is_file()
    }
    assert digests == {
        "config.json": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
        "onnx/model.onnx": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    }


def test_fake_metadata_gives_lfs_sha256_or_the_git_blob_id():
    fake = FakeDownloader(
        {"config.json": b"{}", "model.bin": b"w"},
        lfs={"model.bin"},
        served={"config.json": b"{}", "model.bin": b"", "extra.txt": b"{}"},  # what the Hub has
    )

    blob_id = "9e26dfeeb6e641a33dae4961196235bdb965b21b"  # `git hash-object` of b"{}"
    assert fake.file_metadata("org/model", "c" * 40) == {
        "config.json": HubFile(lfs_sha256=None, blob_id=blob_id),
        "model.bin": HubFile(
            lfs_sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            blob_id=None,
        ),
        "extra.txt": HubFile(lfs_sha256=None, blob_id=blob_id),
    }
