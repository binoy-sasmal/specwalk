"""The embedding record (pre-registration section 10, ADR 0026). Synthetic model files only."""

import json

import pytest
from test_stage_a import GOOD_HISTORY, HEAD, OTHER, SHARED, clean, clock, entries, history_fake

from specwalk import cli, paths
from specwalk.attempts import Aborted, Reason, Refused
from specwalk.embedding import setup_embedding
from specwalk.hub import FakeDownloader

COMMIT = "c" * 40
SHA_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"  # b""
SHA_BRACES = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"  # b"{}"
SHA_W = "50e721e49c013f00c62cf59f2163542a9d8df02464efeb615d31051b0fddc326"  # b"w"
FILES = {
    "config.json": b"{}",
    "model.safetensors": b"w",
    "onnx/model.onnx": b"",
}
LFS = {"model.safetensors", "onnx/model.onnx"}
# huggingface_hub's own lock and metadata files in the download folder, never in the record.
CACHE = {".cache/huggingface/download/model.safetensors.metadata": b"x"}


MODEL_DIR = ("BAAI", "bge-base-en-v1.5")


def run(downloader, manifests, gh=None):
    gh = history_fake(HEAD, GOOD_HISTORY) if gh is None else gh
    return setup_embedding(gh, downloader, clock, manifests, code_state=clean)


def test_setup_records_the_revision_and_every_file_digest_with_weights_marked(tmp_path):
    manifests = tmp_path / "manifests"
    downloader = FakeDownloader(FILES | CACHE, commit=COMMIT, lfs=LFS, served=FILES)

    assert run(downloader, manifests) == 0

    manifest = json.loads((manifests / "embedding.json").read_text(encoding="utf-8"))
    assert manifest == SHARED | {
        "model": "BAAI/bge-base-en-v1.5",
        "requested_revision": "main",
        "revision": COMMIT,
        "files": {
            "config.json": {"sha256": SHA_BRACES, "weights": False},
            "model.safetensors": {"sha256": SHA_W, "weights": True},
            "onnx/model.onnx": {"sha256": SHA_EMPTY, "weights": True},
        },
    }
    model_dir = paths.MODELS_DIR.joinpath(*MODEL_DIR)  # the gitignored models folder (test_harness)
    assert (model_dir / "model.safetensors").read_bytes() == b"w"
    assert sorted(p.name for p in manifests.iterdir()) == ["attempts.jsonl", "embedding.json"]
    assert entries(manifests)[-1]["outcome"] == "completed"


def assert_stopped(manifests, outcome, code):
    assert [p.name for p in manifests.iterdir()] == ["attempts.jsonl"]  # no embedding.json
    assert (entries(manifests)[-1]["outcome"], entries(manifests)[-1]["reason"]) == (outcome, code)


def test_a_corpus_commit_mismatch_stops_before_any_download(tmp_path):
    manifests = tmp_path / "manifests"
    downloader = FakeDownloader(FILES, commit=COMMIT, lfs=LFS)
    moved = history_fake(
        HEAD, {HEAD: ("2026-06-02T00:00:00Z", [OTHER]), OTHER: ("2026-05-31T00:00:00Z", [])}
    )

    with pytest.raises(Refused) as info:
        run(downloader, manifests, gh=moved)

    assert info.value.reason == Reason.CORPUS_NOT_PINNED
    assert downloader.calls == 0
    assert not paths.MODELS_DIR.exists()
    assert_stopped(manifests, "refused", "corpus_not_pinned")


def test_setup_refuses_a_model_folder_that_is_not_empty(tmp_path):
    manifests = tmp_path / "manifests"
    model_dir = paths.MODELS_DIR.joinpath(*MODEL_DIR)
    model_dir.mkdir(parents=True)
    (model_dir / "stale.bin").write_bytes(b"old")
    downloader = FakeDownloader(FILES, commit=COMMIT, lfs=LFS)

    with pytest.raises(Refused) as info:
        run(downloader, manifests)

    assert info.value.reason == Reason.MODEL_DIR_NOT_EMPTY
    assert downloader.calls == 0
    assert [p.name for p in model_dir.iterdir()] == ["stale.bin"]  # nothing deleted
    assert_stopped(manifests, "refused", "model_dir_not_empty")


def test_setup_refuses_a_download_with_no_weight_file(tmp_path):
    manifests = tmp_path / "manifests"
    files = {"config.json": b"{}", "model.safetensors.txt": b"w"}  # a suffix that isn't a weight

    with pytest.raises(Refused) as info:
        run(FakeDownloader(files, commit=COMMIT), manifests)

    assert info.value.reason == Reason.EMBEDDING_NO_WEIGHTS
    assert_stopped(manifests, "refused", "embedding_no_weights")


@pytest.mark.parametrize("commit", ["C" * 40, "c" * 39, "c" * 41, None], ids=str)
def test_setup_aborts_on_a_revision_that_is_not_a_full_commit_id(tmp_path, commit):
    manifests = tmp_path / "manifests"

    with pytest.raises(Aborted) as info:
        run(FakeDownloader(FILES, commit=commit, lfs=LFS), manifests)

    assert info.value.reason == Reason.COMMIT_ID_MALFORMED
    assert_stopped(manifests, "aborted", "commit_id_malformed")


@pytest.mark.parametrize(
    "served",
    [
        FILES | {"model.safetensors": b"v"},  # a weight whose bytes differ from the Hub's LFS hash
        FILES | {"config.json": b"[]"},  # a non-LFS file whose bytes differ from its blob ID
        {k: v for k, v in FILES.items() if k != "config.json"},  # a file only on disk
        FILES | {"tokenizer.json": b"{}"},  # a file only on the Hub
    ],
    ids=["tampered-weight", "tampered-config", "only-on-disk", "only-on-hub"],
)
def test_setup_aborts_on_files_that_differ_from_the_hub_metadata(tmp_path, served):
    manifests = tmp_path / "manifests"

    with pytest.raises(Aborted) as info:  # bad data, not a protocol rule (ADR 0020)
        run(FakeDownloader(FILES, commit=COMMIT, lfs=LFS, served=served), manifests)

    assert info.value.reason == Reason.EMBEDDING_DIGEST_MISMATCH
    assert_stopped(manifests, "aborted", "embedding_digest_mismatch")


def test_an_empty_model_folder_is_fine(tmp_path):
    paths.MODELS_DIR.joinpath(*MODEL_DIR).mkdir(parents=True)

    assert run(FakeDownloader(FILES, commit=COMMIT, lfs=LFS), tmp_path / "manifests") == 0


def test_cli_runs_the_embedding_command_and_reports_a_refusal_by_its_code(monkeypatch, capsys):
    called = []

    def refuse(gh, downloader):
        called.append(type(downloader).__name__)
        raise Refused(Reason.EMBEDDING_NO_WEIGHTS)

    monkeypatch.setattr(cli, "GhTransport", lambda **options: None)
    monkeypatch.setattr(cli, "setup", lambda gh: called.append("setup"))
    monkeypatch.setattr(cli, "setup_platforms", lambda gh: called.append("platforms"))
    monkeypatch.setattr(cli, "setup_embedding", refuse)

    assert cli.main(["stage-a", "embedding"]) == 1
    assert called == ["HubDownloader"]
    assert capsys.readouterr().err.strip() == "refused: embedding_no_weights"


def test_an_incomplete_download_missing_every_weight_aborts_rather_than_refusing(tmp_path):
    """The Hub inventory is compared before weights are judged missing (#56, ADR 0039)."""
    manifests = tmp_path / "manifests"
    on_disk = {"config.json": b"{}"}  # the Hub serves FILES, weights included

    with pytest.raises(Aborted) as info:
        run(FakeDownloader(on_disk, commit=COMMIT, lfs=LFS, served=FILES), manifests)

    assert info.value.reason == Reason.EMBEDDING_DIGEST_MISMATCH
    assert_stopped(manifests, "aborted", "embedding_digest_mismatch")
