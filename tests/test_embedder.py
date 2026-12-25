"""The real embedder (#122, ADR 0051): digest-bound local files, CLS pooling, L2, 512 tokens.

Synthetic model folder, a real tiny `tokenizers` tokenizer and a fake ONNX session only: no model
file, no network and no Hugging Face call. Sentinels mark text that must never reach output.
"""

import builtins
import hashlib
import importlib.metadata
import json
import pathlib
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import onnxruntime
import pytest
from conftest import assert_no_sentinel
from onnxruntime.capi import onnxruntime_inference_collection as wrapper
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import Whitespace
from tokenizers.processors import TemplateProcessing

from specwalk import cli, embedding, paths
from specwalk.attempts import Aborted, Detail, Reason
from specwalk.embedding import DIM, LOADED, MODEL, load_embedder
from specwalk.rag.retrieve import Embedder, _checked

SENTINEL = "sentinelxyz"
CLS, SEP, UNK, PAD = "[CLS]", "[SEP]", "[UNK]", "[PAD]"
VOCAB = {PAD: 0, UNK: 1, CLS: 2, SEP: 3} | {f"w{i}": 4 + i for i in range(1000)}
VOCAB[SENTINEL] = 2000
ONNX = "onnx/model.onnx"
ALL_INPUTS = ("input_ids", "attention_mask", "token_type_ids")
REVISION = "a" * 40
UNBOUND, UNEXPECTED, OUTPUT = (
    Reason.EMBEDDING_FILES_UNBOUND,
    Reason.EMBEDDING_CONFIG_UNEXPECTED,
    Reason.EMBEDDING_OUTPUT_INVALID,
)


def wid(word: str) -> int:
    return VOCAB[word]


def words(n: int) -> str:
    return " ".join(f"w{i % 1000}" for i in range(n))


def tokenizer_json(*, cls=True, truncation=None, padding=None) -> bytes:
    vocab = VOCAB if cls else {k: v for k, v in VOCAB.items() if k != CLS}
    tk = Tokenizer(WordLevel(vocab, unk_token=UNK))
    tk.pre_tokenizer = Whitespace()  # type: ignore[assignment]
    if cls:
        tk.post_processor = TemplateProcessing(  # type: ignore[assignment]
            single=f"{CLS} $A {SEP}", special_tokens=[(CLS, VOCAB[CLS]), (SEP, VOCAB[SEP])]
        )
    if truncation:
        tk.enable_truncation(truncation)
    if padding:
        tk.enable_padding(length=padding, pad_id=0, pad_token=PAD)
    return tk.to_str().encode()


def js(value) -> bytes:
    return json.dumps(value).encode()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


POOLING = {
    "word_embedding_dimension": 768,
    "pooling_mode_cls_token": True,
    "pooling_mode_mean_tokens": False,
    "pooling_mode_max_tokens": False,
    "pooling_mode_mean_sqrt_len_tokens": False,
    "pooling_mode_weightedmean_tokens": False,
    "pooling_mode_lasttoken": False,
}
MODULES = [
    {"idx": i, "path": "", "type": f"sentence_transformers.models.{kind}"}
    for i, kind in enumerate(("Transformer", "Pooling", "Normalize"))
]


class ModelFolder:
    """Synthetic files in the redirected models folder, and a record whose digests match them."""

    def __init__(self):
        self.dir = paths.MODELS_DIR / MODEL
        self.files: dict[str, bytes] = {
            ONNX: b"synthetic-onnx-bytes",
            "tokenizer.json": tokenizer_json(),
            "1_Pooling/config.json": js(POOLING),
            "sentence_bert_config.json": js({"max_seq_length": 512, "do_lower_case": True}),
            "config_sentence_transformers.json": js(
                {"prompts": {"query": "synthetic prefix"}, "default_prompt_name": None}
            ),
            "tokenizer_config.json": js({"model_max_length": 512}),
            "modules.json": js(MODULES),
            "README.md": b"synthetic model card",
            "model.safetensors": b"never opened",
            "pytorch_model.bin": b"never opened either",
        }
        self.record: dict = {
            "model": MODEL,
            "requested_revision": "main",
            "revision": REVISION,
            "files": {},
        }
        for name in self.files:
            self.write(name, self.files[name])

    def write(self, name: str, data: bytes, *, rehash=True):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.files[name] = data
        if rehash:
            weights = name in (ONNX, "model.safetensors", "pytorch_model.bin")
            self.record["files"][name] = {"sha256": sha(data), "weights": weights}

    def edit(self, name: str, change: Callable[[dict], object]):
        """Edit a JSON file and re-hash it into the record: the digest passes, the content bites."""
        doc = json.loads(self.files[name])
        change(doc)
        self.write(name, js(doc))

    def bytes(self) -> bytes:
        return js(self.record)

    def install_record(self):
        paths.MANIFESTS_DIR.mkdir(parents=True, exist_ok=True)
        (paths.MANIFESTS_DIR / "embedding.json").write_bytes(self.bytes())


@dataclass
class Arg:
    name: str
    shape: list


class FakeSession:
    """Declares inputs and outputs like onnxruntime's, and answers with a known hidden state:
    row 0 is a basis vector chosen by the first word and scaled by 3, every other row is another."""

    def __init__(self, data, inputs, outputs, post, fail):
        self.data, self.inputs, self.outputs = data, inputs, outputs
        self.post, self.fail = post, fail
        self.calls: list[dict] = []
        self.severities: list[int] = []  # the log severity each run was given

    def get_inputs(self):
        return [Arg(name, [None, None]) for name in self.inputs]

    def get_outputs(self):
        return self.outputs

    def run(self, names, feeds, run_options=None):
        self.calls.append(feeds)
        if run_options is not None:
            self.severities.append(run_options.log_severity_level)
        if self.fail is not None:
            raise self.fail
        ids = feeds["input_ids"][0]
        out = np.zeros((1, len(ids), DIM), dtype=np.float32)
        out[0, 0, int(ids[1]) % 700] = 3.0
        out[0, 1:, 767] = 1.0
        return [self.post(out)]


class Sessions:
    """A session factory that remembers every session it made."""

    def __init__(self, *, inputs=ALL_INPUTS, outputs=None, post=lambda a: a, fail=None):
        shape = [None, None, DIM]
        self.args = (inputs, [Arg("last_hidden_state", shape)] if outputs is None else outputs)
        self.post, self.fail = post, fail
        self.made: list[FakeSession] = []

    def __call__(self, data):
        session = FakeSession(data, *self.args, self.post, self.fail)
        self.made.append(session)
        return session

    @property
    def feeds(self) -> list[dict]:
        return self.made[0].calls


@pytest.fixture
def folder():
    return ModelFolder()


def loaded(folder, **options):
    sessions = Sessions(**options)
    return load_embedder(folder.bytes(), sessions), sessions


def code(info) -> tuple:
    return info.value.reason, info.value.detail


def refused_load(folder, **options):
    with pytest.raises(Aborted) as info:
        loaded(folder, **options)
    return code(info)


def ids_of(sessions: Sessions, call=-1) -> list[int]:
    return sessions.feeds[call]["input_ids"][0].tolist()


def vector_ids(text: str) -> list[int]:
    return [wid(CLS)] + [wid(w) for w in text.split()] + [wid(SEP)]


# --- the loader binds the record to the files


def test_loads_and_embeds_from_the_checked_bytes(folder):
    embedder, sessions = loaded(folder)
    assert sessions.made[0].data == folder.files[ONNX]
    assert sha(sessions.made[0].data) == folder.record["files"][ONNX]["sha256"]
    [vector] = embedder.embed(["w1 w2"])
    assert len(vector) == DIM and all(type(x) is float for x in vector)


@pytest.mark.parametrize("name", LOADED)
def test_missing_file_aborts(folder, name):
    loaded(folder)  # the unplanted control loads
    (folder.dir / name).unlink()
    assert refused_load(folder) == (UNBOUND, Detail.MODEL_FILE_MISSING)


@pytest.mark.parametrize("name", LOADED)
def test_changed_file_aborts_before_it_is_parsed(folder, name):
    loaded(folder)
    data = folder.files[name]
    (folder.dir / name).write_bytes(data[:-1] + bytes([data[-1] ^ 1]))  # one bit, no re-hash
    assert refused_load(folder) == (UNBOUND, Detail.MODEL_FILE_DIFFERS)


def test_files_of_another_revision_abort(folder):
    loaded(folder)
    for name in LOADED:
        (folder.dir / name).write_bytes(folder.files[name] + b" ")
    assert refused_load(folder) == (UNBOUND, Detail.MODEL_FILE_DIFFERS)


def test_record_for_another_model_aborts(folder):
    loaded(folder)
    folder.record["model"] = "BAAI/bge-small-en-v1.5"
    assert refused_load(folder) == (UNBOUND, Detail.MODEL_NAME_DIFFERS)


def dropped(name):
    return lambda r: r["files"].pop(name)


def planted_entry(name, entry):
    return lambda r: r["files"].__setitem__(name, entry)


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r.__setitem__("revision", "main"),
        lambda r: r.__setitem__("revision", "a" * 39),
        lambda r: r.__setitem__("revision", "A" * 40),
        lambda r: r.__setitem__("revision", 7),
        lambda r: r.__delitem__("model"),
        lambda r: r.__setitem__("files", []),
        dropped("tokenizer.json"),
        planted_entry(ONNX, {"sha256": "b" * 64, "weights": False}),
        planted_entry("tokenizer.json", {"sha256": "B" * 64, "weights": False}),
        planted_entry("tokenizer.json", {"sha256": "b" * 63, "weights": False}),
        planted_entry("tokenizer.json", "b" * 64),
    ],
    ids=[
        "revision-main",
        "revision-39",
        "revision-upper",
        "revision-int",
        "no-model",
        "files-list",
        "no-tokenizer-entry",
        "onnx-not-weights",
        "sha-upper",
        "sha-63",
        "entry-not-dict",
    ],
)
def test_malformed_record_aborts(folder, change):
    loaded(folder)
    change(folder.record)
    assert refused_load(folder) == (UNBOUND, Detail.EMBEDDING_RECORD_MALFORMED)


def test_duplicate_key_and_non_json_records_abort(folder):
    text = folder.bytes().decode()
    for bad in (
        text[:-1] + ', "revision": "' + "b" * 40 + '"}',
        "not json",
        "[]",
        "",
    ):
        with pytest.raises(Aborted) as info:
            load_embedder(bad.encode(), Sessions())
        assert code(info) == (UNBOUND, Detail.EMBEDDING_RECORD_MALFORMED)
    load_embedder(text.encode(), Sessions())  # the unplanted control loads


@pytest.mark.parametrize(
    "name",
    [
        "onnx/model.onnx_data",
        "onnx/other.data",
        "ONNX/Model.ONNX_DATA",
        "w/x.DATA",
        "onnx/x",
        "ONNX/x",
    ],
)
def test_external_data_in_the_record_aborts(folder, name):
    loaded(folder)
    folder.record["files"][name] = {"sha256": "c" * 64, "weights": True}
    assert refused_load(folder) == (UNBOUND, Detail.EMBEDDING_RECORD_MALFORMED)


def test_opens_only_the_loaded_files(folder, monkeypatch):
    opened: list[str] = []
    real_open, real_path_open = builtins.open, pathlib.Path.open  # read_bytes opens via Path.open
    monkeypatch.setattr(
        pathlib.Path,
        "open",
        lambda self, *a, **k: opened.append(str(self)) or real_path_open(self, *a, **k),
    )
    monkeypatch.setattr(
        builtins, "open", lambda f, *a, **k: opened.append(str(f)) or real_open(f, *a, **k)
    )
    loaded(folder)
    mine = [
        pathlib.Path(p).relative_to(folder.dir).as_posix() for p in opened if str(folder.dir) in p
    ]
    assert sorted(mine) == sorted(LOADED)  # each once, never the safetensors or bin file


# --- the model's own config must say what the protocol assumes (O2 row, item 5)


def code_of_config(folder, name, change):
    folder.edit(name, change)
    return refused_load(folder)


def set_cls_and(**modes):
    def change(doc):
        doc.update({f"pooling_mode_{k}": v for k, v in modes.items()})

    return change


@pytest.mark.parametrize(
    "change",
    [
        set_cls_and(cls_token=False, mean_tokens=True),
        set_cls_and(mean_tokens=True),
        set_cls_and(foo=True),
        set_cls_and(cls_token=False),
    ],
    ids=["mean-only", "cls-and-mean", "cls-and-unknown", "nothing"],
)
def test_pooling_not_cls_aborts(folder, change):
    loaded(folder)
    assert code_of_config(folder, "1_Pooling/config.json", change) == (
        UNEXPECTED,
        Detail.POOLING_NOT_CLS,
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.pop("pooling_mode_cls_token"),
        set_cls_and(cls_token="true"),
        set_cls_and(mean_tokens="false"),
        lambda d: d.clear(),
    ],
    ids=["no-cls-key", "cls-string", "mean-string", "empty"],
)
def test_pooling_config_malformed_aborts(folder, change):
    loaded(folder)
    assert code_of_config(folder, "1_Pooling/config.json", change) == (
        UNEXPECTED,
        Detail.CONFIG_MALFORMED,
    )


@pytest.mark.parametrize("length", [511, 513, 8192])
def test_max_length_differs_aborts(folder, length):
    loaded(folder)
    got = code_of_config(
        folder, "sentence_bert_config.json", lambda d: d.update(max_seq_length=length)
    )
    assert got == (UNEXPECTED, Detail.MAX_LENGTH_DIFFERS)


@pytest.mark.parametrize("value", [True, 512.0, "512", None])
def test_max_length_of_the_wrong_type_aborts(folder, value):
    got = code_of_config(
        folder, "sentence_bert_config.json", lambda d: d.update(max_seq_length=value)
    )
    assert got == (UNEXPECTED, Detail.CONFIG_MALFORMED)


def test_default_prompt_aborts_but_named_prompts_pass(folder):
    loaded(folder)  # named prompts and a null default load: the code feeds raw text
    got = code_of_config(
        folder, "config_sentence_transformers.json", lambda d: d.update(default_prompt_name="query")
    )
    assert got == (UNEXPECTED, Detail.PROMPT_PRESENT)
    folder.edit("config_sentence_transformers.json", lambda d: d.pop("default_prompt_name"))
    loaded(folder)  # an absent default loads too
    got = code_of_config(
        folder, "config_sentence_transformers.json", lambda d: d.update(prompts=[])
    )
    assert got == (UNEXPECTED, Detail.CONFIG_MALFORMED)


def test_a_config_that_is_not_json_or_not_an_object_aborts(folder):
    loaded(folder)
    for bad in (b"not json", b"[]", b'{"a": 1, "a": 2}'):
        folder.write("sentence_bert_config.json", bad)
        assert refused_load(folder) == (UNEXPECTED, Detail.CONFIG_MALFORMED)


@pytest.mark.parametrize(
    "inputs", [(*ALL_INPUTS, "pixel_values"), ("attention_mask", "token_type_ids"), ()]
)
def test_unexpected_session_inputs_abort(folder, inputs):
    loaded(folder)
    assert refused_load(folder, inputs=inputs) == (UNEXPECTED, Detail.INPUTS_UNEXPECTED)
    loaded(folder, inputs=("input_ids",))  # a subset that names input_ids is fine


@pytest.mark.parametrize(
    "outputs",
    [
        [Arg("pooler_output", [None, DIM])],
        [Arg("last_hidden_state", [None, DIM])],
        [Arg("last_hidden_state", [None, None, None, DIM])],
        [],
    ],
    ids=["no-hidden-state", "rank-2", "rank-4", "no-outputs"],
)
def test_missing_hidden_output_aborts(folder, outputs):
    loaded(folder)
    assert refused_load(folder, outputs=outputs) == (UNEXPECTED, Detail.OUTPUT_UNEXPECTED)


def test_tokenizer_without_cls_aborts(folder):
    loaded(folder)
    folder.write("tokenizer.json", tokenizer_json(cls=False))
    assert refused_load(folder) == (UNEXPECTED, Detail.CLS_TOKEN_MISSING)


def test_tokenizer_that_is_not_a_tokenizer_aborts(folder):
    folder.write("tokenizer.json", b"{}")
    assert refused_load(folder) == (UNEXPECTED, Detail.CONFIG_MALFORMED)


# --- what the embedder does (O2 row, item 5)


def test_pooling_takes_token_zero(folder):
    embedder, _ = loaded(folder)
    [vector] = embedder.embed(["w5 w6 w7"])
    first = wid("w5") % 700
    assert vector[first] == pytest.approx(1.0)  # the normalised row 0 basis vector
    assert vector[767] == 0.0 and sum(abs(x) for x in vector) == pytest.approx(1.0)
    # a mean over tokens would put weight on the other rows' vector
    assert not any(vector[i] for i in range(DIM) if i != first)


def test_output_is_l2_normalised(folder):
    embedder, _ = loaded(folder)
    for text in ("w1", "w1 w2 w3", "", words(300)):
        [vector] = embedder.embed([text])
        assert abs(sum(x * x for x in vector) - 1) < 1e-12


@pytest.mark.parametrize(
    ("count", "length", "last"),
    [(509, 511, "[SEP]"), (510, 512, "[SEP]"), (511, 512, "[SEP]"), (2000, 512, "[SEP]")],
)
def test_truncation_at_the_512_boundary(folder, count, length, last):
    embedder, sessions = loaded(folder)
    text = " ".join(f"w{i}" for i in range(count)) if count < 1000 else words(count)
    embedder.embed([text])
    ids = ids_of(sessions)
    assert len(ids) == length and ids[0] == wid(CLS) and ids[-1] == wid(last)
    kept = min(count, 510)  # the two special tokens count: 510 words, a 511th is dropped
    if count < 1000:
        assert ids[1:-1] == [wid(f"w{i}") for i in range(kept)]


def test_no_prefix_and_raw_feeds(folder):
    embedder, sessions = loaded(folder)
    embedder.embed(["w1 w2"])
    feeds = sessions.feeds[0]
    assert ids_of(sessions) == vector_ids("w1 w2")
    assert feeds["attention_mask"].tolist() == [[1, 1, 1, 1]]
    assert feeds["token_type_ids"].tolist() == [[0, 0, 0, 0]]
    assert all(a.dtype == np.int64 and a.shape == (1, 4) for a in feeds.values())


def test_only_declared_inputs_are_fed(folder):
    embedder, sessions = loaded(folder, inputs=("input_ids", "attention_mask"))
    embedder.embed(["w1"])
    assert set(sessions.feeds[0]) == {"input_ids", "attention_mask"}


def test_one_text_per_run_without_padding(folder):
    embedder, sessions = loaded(folder)
    assert len(embedder.embed(["w1", "w1 w2 w3"])) == 2
    assert [len(c["input_ids"][0]) for c in sessions.feeds] == [3, 5]


def test_embedding_is_deterministic(folder):
    embedder, _ = loaded(folder)
    assert embedder.embed(["w1 w2", "w3"]) == embedder.embed(["w1 w2", "w3"])


def test_tokenizer_overrides_bite(folder):
    # a tokenizer file that carries its own truncation (128) and padding (600) is overridden
    baked = tokenizer_json(truncation=128, padding=600)
    text = " ".join(f"w{i}" for i in range(300))
    own = Tokenizer.from_str(baked.decode()).encode(text)
    assert len(own.ids) == 600 and sum(own.attention_mask) == 128  # the control: file's own
    folder.write("tokenizer.json", baked)
    embedder, sessions = loaded(folder)
    embedder.embed([text])
    ids = ids_of(sessions)
    assert len(ids) == 302 and wid(PAD) not in ids
    assert sessions.feeds[0]["attention_mask"].tolist() == [[1] * 302]


class StubTokenizer:
    def __init__(self, ids):
        self.ids = ids

    def encode(self, text):
        return self


def test_tokenizer_overflow_aborts(folder):
    embedder, _ = loaded(folder)
    ok = [wid(CLS)] + [wid("w1")] * 510 + [wid(SEP)]
    embedder.tokenizer = StubTokenizer(ok)
    assert len(embedder.embed(["x"])[0]) == DIM  # 512 ids embed
    embedder.tokenizer = StubTokenizer([wid(CLS)] + [wid("w1")] * 511 + [wid(SEP)])
    with pytest.raises(Aborted) as info:
        embedder.embed(["x"])
    assert code(info) == (UNEXPECTED, Detail.TOKEN_IDS_UNEXPECTED)


@pytest.mark.parametrize("ids", [[], [wid("w1"), wid("w2"), wid(SEP)]], ids=["empty", "no-cls"])
def test_ids_not_starting_with_cls_abort(folder, ids):
    embedder, _ = loaded(folder)
    embedder.tokenizer = StubTokenizer([wid(CLS), wid("w1"), wid("w2"), wid(SEP)])
    embedder.embed(["x"])  # the control embeds
    embedder.tokenizer = StubTokenizer(ids)
    with pytest.raises(Aborted) as info:
        embedder.embed(["x"])
    assert code(info) == (UNEXPECTED, Detail.TOKEN_IDS_UNEXPECTED)


def with_nan(a):
    a = a.copy()
    a[0, 0, 3] = np.nan
    return a


def with_inf(a):
    a = a.copy()
    a[0, 0, 3] = np.inf
    return a


def with_zero_row(a):
    a = a.copy()
    a[0, 0, :] = 0
    return a


@pytest.mark.parametrize(
    "post",
    [
        lambda a: a[..., :767],
        lambda a: a[0],
        lambda a: np.concatenate([a, a[:, :1]], axis=1),
        lambda a: np.concatenate([a, a]),
        lambda a: a.astype(np.int32),
        lambda a: a.tolist(),
        lambda a: None,
    ],
    ids=["767", "rank-2", "longer", "batch-2", "int", "list", "none"],
)
def test_wrong_output_shape_or_type_aborts(folder, post):
    embedder, _ = loaded(folder)
    embedder.embed(["w1 w2"])  # the unplanted control
    bad, _ = loaded(folder, post=post)
    with pytest.raises(Aborted) as info:
        bad.embed(["w1 w2"])
    assert code(info) == (OUTPUT, Detail.HIDDEN_STATE_INVALID)


@pytest.mark.parametrize("post", [with_nan, with_inf, with_zero_row], ids=["nan", "inf", "zero"])
def test_non_finite_or_zero_cls_vector_aborts(folder, post):
    bad, _ = loaded(folder, post=post)
    with pytest.raises(Aborted) as info:
        bad.embed(["w1 w2"])
    assert code(info) == (OUTPUT, Detail.CLS_VECTOR_INVALID)


def test_a_session_that_returns_nothing_aborts(folder):
    class Empty(Sessions):
        def __call__(self, data):
            session = super().__call__(data)
            session.run = lambda names, feeds, run_options=None: []
            return session

    bad = load_embedder(folder.bytes(), Empty())
    with pytest.raises(Aborted) as info:
        bad.embed(["w1"])
    assert code(info) == (OUTPUT, Detail.HIDDEN_STATE_INVALID)


# --- the runtime options, identity and protocol


def test_session_options_and_telemetry(monkeypatch):
    import onnxruntime

    events: list[str] = []
    seen: dict = {}

    def stub(data, **kwargs):
        events.append("session")
        seen.update(kwargs, data=data)
        return object()

    monkeypatch.setattr(onnxruntime, "disable_telemetry_events", lambda: events.append("telemetry"))
    monkeypatch.setattr(onnxruntime, "InferenceSession", stub)
    embedding._onnx_session(b"model-bytes")
    assert events == ["telemetry", "session"] and seen["data"] == b"model-bytes"
    options = seen["sess_options"]
    assert (options.intra_op_num_threads, options.inter_op_num_threads) == (1, 1)
    assert options.execution_mode == onnxruntime.ExecutionMode.ORT_SEQUENTIAL
    assert options.use_deterministic_compute is True
    assert seen["providers"] == ["CPUExecutionProvider"]
    # the runtime writes its own text: fallback off (it prints the error) and fatal-only logging
    assert seen["enable_fallback"] == 0 and options.log_severity_level == 4


def test_identity_is_fixed_text_hashes_and_versions(folder):
    embedder, _ = loaded(folder)
    ort, tokenizers = (importlib.metadata.version(n) for n in ("onnxruntime", "tokenizers"))
    assert embedder.identity == (
        f"bge-onnx-cls-v1:model={MODEL};revision={REVISION};onnx={sha(folder.files[ONNX])};"
        f"tokenizer={sha(folder.files['tokenizer.json'])};pooling=cls;normalise=l2;"
        f"max_tokens=512;prefix=none;batch=1;threads=1;onnxruntime={ort};tokenizers={tokenizers}"
    )
    assert re.fullmatch(r"bge-onnx-cls-v1:[A-Za-z0-9_.=;/+-]+", embedder.identity)


def test_embedder_satisfies_the_protocol(folder):
    embedder: Embedder = loaded(folder)[0]
    vectors = embedder.embed(["w1", "w2 w3"])
    assert len(_checked(vectors, 2, DIM)) == 2 and isinstance(embedder.identity, str)


def test_no_network_during_load_and_embed(folder, monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("the embedder opened a socket")

    monkeypatch.setattr(socket, "socket", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    embedder, _ = loaded(folder)
    assert len(embedder.embed(["w1"])) == 1


# --- hygiene: no text in an error, the identity or the check's output


def test_no_sentinel_in_errors_or_identity(folder):
    text = f"w7 {SENTINEL}"
    embedder, sessions = loaded(folder)
    [vector] = embedder.embed([text])
    assert wid(SENTINEL) in ids_of(sessions) and len(vector) == DIM  # it reached the session
    assert SENTINEL not in embedder.identity
    for post in (with_nan, lambda a: a[..., :767]):
        bad, _ = loaded(folder, post=post)
        with pytest.raises(Aborted) as info:
            bad.embed([text])
        assert_no_sentinel(SENTINEL, exc=info.value)
        assert SENTINEL not in "".join(cli._error_lines(info.value))
    planted = RuntimeError(f"the runtime echoed {text}")
    failing, _ = loaded(folder, fail=planted)
    with pytest.raises(Aborted) as info:
        failing.embed([text])
    assert SENTINEL in str(planted)  # the control: the runtime's message does carry it
    assert_no_sentinel(SENTINEL, exc=info.value)
    assert SENTINEL not in "".join(cli._error_lines(info.value))


B = r"(?:True|False|absent|unexpected)"
N = r"(?:\d+|absent|unexpected)"
FIXED = [
    r"files: 8 match manifests/embedding\.json at revision [0-9a-f]{40}",
    rf"pooling: cls={B} mean={B} max={B} mean_sqrt_len={B} weightedmean={B} lasttoken={B}"
    r" other_true=\d+",
    rf"sentence_bert max_seq_length: {N}",
    rf"tokenizer_config model_max_length: {N}",
    rf"prompts: {N} default_prompt_name: (?:set|none|unexpected)",
    r"modules: [A-Za-z0-9_.,]*  normalize_module: (?:True|False)",
    rf"onnx inputs: [a-z_,]*  output last_hidden_state rank: {N}",
    r"dimension: 768  norm: 1\.000000",
    r"identity: bge-onnx-cls-v1:[A-Za-z0-9_.=;/+-]+",
]


@pytest.fixture
def checked(folder, monkeypatch):
    sessions = Sessions()
    monkeypatch.setattr(embedding, "_onnx_session", sessions)  # resolved at call time
    folder.install_record()
    return sessions


def test_embedding_check_prints_only_fixed_lines(folder, checked, capsys):
    folder.edit("1_Pooling/config.json", lambda d: d.update(note=SENTINEL))
    folder.edit("sentence_bert_config.json", lambda d: d.update(do_lower_case=SENTINEL))
    folder.write("README.md", f"# {SENTINEL}".encode())
    folder.install_record()
    assert cli.main(["stage-a", "embedding-check"]) == 0
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert len(lines) == len(FIXED) and captured.err == ""
    for line, pattern in zip(lines, FIXED, strict=True):
        assert re.fullmatch(pattern, line), pattern
    assert "pooling: cls=True mean=False" in captured.out
    assert "onnx inputs: attention_mask,input_ids,token_type_ids" in captured.out
    assert SENTINEL not in captured.out + captured.err


def test_embedding_check_filter_bites(folder, checked, capsys):
    folder.write("modules.json", js([{"type": "sentinel text"}]))
    folder.install_record()
    assert cli.main(["stage-a", "embedding-check"]) == 0
    out = capsys.readouterr()
    assert "modules: unexpected  normalize_module: False" in out.out
    assert "sentinel text" not in out.out + out.err
    folder.write("modules.json", js(MODULES))  # the control: valid names print
    folder.install_record()
    assert cli.main(["stage-a", "embedding-check"]) == 0
    assert "sentence_transformers.models.Pooling" in capsys.readouterr().out


def test_embedding_check_prints_absent_prompts_when_the_key_is_absent(folder, checked, capsys):
    name = "config_sentence_transformers.json"

    def check() -> tuple[int, str]:
        folder.install_record()
        return cli.main(["stage-a", "embedding-check"]), capsys.readouterr().out

    status, out = check()  # the control: a present dict prints its count
    assert status == 0 and "prompts: 1 default_prompt_name: none" in out
    folder.edit(name, lambda d: d.pop("prompts"))
    status, out = check()
    assert status == 0 and "prompts: absent default_prompt_name: none" in out
    folder.edit(name, lambda d: d.update(prompts=[]))  # any other type stays `unexpected`
    status, out = check()
    assert status == 1 and "prompts: unexpected default_prompt_name: none" in out


def test_embedding_check_opens_no_socket(folder, checked, monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("embedding-check opened a socket")

    monkeypatch.setattr(socket, "socket", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    with pytest.raises(AssertionError, match="opened a socket"):  # the control: the block is on
        socket.create_connection(("127.0.0.1", 9))
    assert cli.main(["stage-a", "embedding-check"]) == 0  # `main` turns an error into non-zero


def test_embedding_check_disagreement_prints_facts_then_aborts(folder, checked, capsys):
    folder.edit("1_Pooling/config.json", set_cls_and(cls_token=False, mean_tokens=True))
    folder.install_record()
    assert cli.main(["stage-a", "embedding-check"]) == 1
    captured = capsys.readouterr()
    assert "pooling: cls=False mean=True" in captured.out
    assert "dimension" not in captured.out
    assert re.fullmatch(
        r"aborted: embedding_config_unexpected \(error record: [0-9a-f]{32}\.txt\)\n",
        captured.err,
    )


def test_embedding_check_aborts_on_a_changed_file_before_any_fact(folder, checked, capsys):
    (folder.dir / "README.md").write_bytes(b"changed")  # one of the 8, not one the embedder loads
    assert cli.main(["stage-a", "embedding-check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("aborted: embedding_files_unbound (error record: ")


def test_embedding_check_writes_nothing_and_makes_no_attempt_entry(folder, checked, capsys):
    before = sorted(p.name for p in paths.MANIFESTS_DIR.iterdir())
    assert cli.main(["stage-a", "embedding-check"]) == 0
    assert sorted(p.name for p in paths.MANIFESTS_DIR.iterdir()) == before == ["embedding.json"]
    assert capsys.readouterr().out


# --- audit A06 (#156, ADR 0060): a loader abort leaves no context holding the input ---

A06 = "SENTINEL-a06e"


def _plant_record(folder: ModelFolder) -> bytes:
    return b'{"model": "' + A06.encode()  # JSONDecodeError.doc would hold all of it


def _plant_missing_file(folder: ModelFolder) -> bytes:
    (folder.dir / "tokenizer.json").unlink()  # FileNotFoundError names the path, which has A06
    return folder.bytes()


def _plant_config(folder: ModelFolder) -> bytes:
    folder.write("1_Pooling/config.json", b'{"' + A06.encode() + b'": ')
    return folder.bytes()


def _plant_tokenizer(folder: ModelFolder) -> bytes:
    folder.write("tokenizer.json", b'{"' + A06.encode() + b'": 1}')
    return folder.bytes()


def _plant_deep_record(folder: ModelFolder) -> bytes:
    return b"[" * 100_000  # a RecursionError, which is not a ValueError


def _plant_deep_config(folder: ModelFolder) -> bytes:
    folder.write("sentence_bert_config.json", b"[" * 100_000)
    return folder.bytes()


A06_PLANTS = {
    "record": (_plant_record, (UNBOUND, Detail.EMBEDDING_RECORD_MALFORMED)),
    "missing file": (_plant_missing_file, (UNBOUND, Detail.MODEL_FILE_MISSING)),
    "config": (_plant_config, (UNEXPECTED, Detail.CONFIG_MALFORMED)),
    "tokenizer": (_plant_tokenizer, (UNEXPECTED, Detail.CONFIG_MALFORMED)),
    "deep record": (_plant_deep_record, (UNBOUND, Detail.EMBEDDING_RECORD_MALFORMED)),
    "deep config": (_plant_deep_config, (UNEXPECTED, Detail.CONFIG_MALFORMED)),
}


@pytest.mark.parametrize("name", A06_PLANTS)
def test_load_embedder_aborts_leave_no_context(name, tmp_path, monkeypatch):
    # the sentinel is in the folder's own path, so the missing-file error would carry it
    monkeypatch.setattr(paths, "MODELS_DIR", tmp_path / A06 / "models")
    folder = ModelFolder()
    load_embedder(folder.bytes(), Sessions())  # the control: the unplanted folder loads
    plant, expected = A06_PLANTS[name]
    record = plant(folder)
    with pytest.raises(Aborted) as info:
        load_embedder(record, Sessions())
    error = info.value
    assert code(info) == expected
    # `__context__ is None` is the check that bites: the handler's exception must not survive
    assert error.__context__ is None and error.__cause__ is None
    assert_no_sentinel(A06, exc=error)


def test_a_missing_embedding_check_record_leaves_no_context(folder, checked):
    (paths.MANIFESTS_DIR / "embedding.json").unlink()  # the control: `checked` installed it
    with pytest.raises(Aborted) as info:
        embedding.check_embedding()
    assert code(info) == (UNBOUND, Detail.EMBEDDING_RECORD_MALFORMED)
    assert info.value.__context__ is None and info.value.__cause__ is None


# --- the ONNX runtime's own failures (audit A13, #150) -------------------------------------------

RUNTIME = Reason.EMBEDDING_RUNTIME_FAILED


class Native(Exception):
    """Stands in for the runtime's own types, which derive from `Exception` only."""


NATIVE_ERRORS = [RuntimeError, ValueError, Native]


def creation_returns(monkeypatch, sessions: Sessions) -> None:
    """Replaces the native class below `_onnx_session`, so the real factory runs."""
    monkeypatch.setattr(onnxruntime, "InferenceSession", lambda data, **kwargs: sessions(data))


def creation_raises(monkeypatch, error: BaseException) -> None:
    def create(data, **kwargs):
        raise error

    monkeypatch.setattr(onnxruntime, "InferenceSession", create)


def aborts_with(call, detail: Detail) -> Aborted:
    with pytest.raises(Aborted) as info:
        call()
    error = info.value
    assert code(info) == (RUNTIME, detail)
    assert error.__context__ is None and error.__cause__ is None
    assert_no_sentinel(SENTINEL, exc=error)
    return error


@pytest.mark.parametrize("path", ["load", "check"])
@pytest.mark.parametrize("kind", NATIVE_ERRORS)
def test_a_native_session_failure_aborts_session_load_failed(folder, monkeypatch, kind, path):
    folder.install_record()
    calls = {"load": lambda: load_embedder(folder.bytes()), "check": embedding.check_embedding}
    creation_returns(monkeypatch, Sessions())
    calls[path]()  # the control: the plain factory loads
    creation_raises(monkeypatch, kind(f"the runtime echoed {SENTINEL}"))
    aborts_with(calls[path], Detail.SESSION_LOAD_FAILED)


@pytest.mark.parametrize("kind", NATIVE_ERRORS)
def test_a_native_inference_failure_aborts_inference_failed(folder, kind):
    embedder, sessions = loaded(folder)
    embedder.embed(["w1"])  # the control embeds through the same session
    sessions.made[0].fail = kind(f"the runtime echoed {SENTINEL}")
    aborts_with(lambda: embedder.embed(["w1"]), Detail.INFERENCE_FAILED)


def test_each_run_logs_fatal_only(folder):
    embedder, sessions = loaded(folder)
    embedder.embed(["w1", "w2"])
    assert sessions.made[0].severities == [4, 4]


@pytest.mark.parametrize("stage", ["load", "run"])
def test_ctrl_c_in_the_runtime_is_not_translated(folder, monkeypatch, stage):
    if stage == "load":
        creation_raises(monkeypatch, KeyboardInterrupt())
        with pytest.raises(KeyboardInterrupt):
            load_embedder(folder.bytes())
    else:
        embedder, _ = loaded(folder, fail=KeyboardInterrupt())
        with pytest.raises(KeyboardInterrupt):
            embedder.embed(["w1"])


def test_the_real_wrapper_prints_nothing_when_creation_fails(folder, monkeypatch, capsys):
    # the installed wrapper prints the native error to stdout and retries unless fallback is off
    def fail(self, providers, provider_options, disabled_optimizers=None):
        self._fallback_providers = ["CPUExecutionProvider"]
        raise RuntimeError(SENTINEL)

    monkeypatch.setattr(wrapper.InferenceSession, "_create_inference_session", fail)
    monkeypatch.setattr(onnxruntime, "InferenceSession", wrapper.InferenceSession)
    aborts_with(lambda: load_embedder(folder.bytes()), Detail.SESSION_LOAD_FAILED)
    assert capsys.readouterr() == ("", "")
    # the control: the same class with default options prints it
    with pytest.raises(RuntimeError):
        wrapper.InferenceSession(b"not a model", providers=["CPUExecutionProvider"])
    assert SENTINEL in capsys.readouterr().out


@pytest.mark.parametrize("stage", ["load", "run"])
def test_embedding_check_prints_the_runtime_code(folder, monkeypatch, capsys, stage):
    folder.install_record()
    planted = RuntimeError(SENTINEL)
    if stage == "load":
        creation_raises(monkeypatch, planted)
    else:
        creation_returns(monkeypatch, Sessions(fail=planted))
    assert cli.main(["stage-a", "embedding-check"]) == 1
    captured = capsys.readouterr()
    assert re.fullmatch(
        r"aborted: embedding_runtime_failed \(error record: [0-9a-f]{32}\.txt\)\n", captured.err
    )
    if stage == "load":
        assert captured.out == ""
    else:  # the facts print before the first inference
        assert "pooling: " in captured.out and "dimension" not in captured.out
    assert SENTINEL not in captured.out + captured.err
    assert_no_sentinel(SENTINEL, folder=paths.ERRORS_DIR)


def test_a_deeply_nested_modules_file_prints_unexpected(folder, checked, capsys):
    folder.write("modules.json", b"[" * 100_000)
    folder.install_record()
    assert cli.main(["stage-a", "embedding-check"]) == 0
    assert "modules: unexpected  normalize_module: False" in capsys.readouterr().out
