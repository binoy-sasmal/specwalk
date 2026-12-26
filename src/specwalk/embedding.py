"""The embedding record: the model's resolved revision and file digests (pre-registration
section 10, ADR 0026), and the real embedder that loads the model from those digests (ADR 0051)."""

import hashlib
import importlib.metadata
import json
import math
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from specwalk import paths
from specwalk.attempts import Aborted, Command, Detail, Reason, Refused, attempt
from specwalk.clock import Clock, utc_now
from specwalk.corpus import check_corpus_commit, require_commit_id
from specwalk.github import GitHub, _unique_pairs
from specwalk.hub import FileMetadata, HubDownloader, git_blob_id
from specwalk.manifests import shared_fields, write_atomic
from specwalk.worktree import clean_head

MODEL = "BAAI/bge-base-en-v1.5"
REQUESTED_REVISION = "main"
WEIGHT_SUFFIXES = frozenset(
    {".safetensors", ".bin", ".onnx", ".onnx_data", ".pt", ".pth", ".h5", ".msgpack", ".gguf"}
)


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def file_digests(folder: Path) -> dict[str, dict]:
    """Each file's SHA-256 and weight mark, by POSIX path; skips huggingface_hub's `.cache/`."""
    files = {}
    for path in folder.rglob("*"):
        name = path.relative_to(folder)
        if path.is_file() and name.parts[0] != ".cache":
            files[name.as_posix()] = {
                "sha256": _sha256(path),
                "weights": path.suffix in WEIGHT_SUFFIXES,
            }
    return files


def _git_blob_id(path: Path) -> str:
    with path.open("rb") as f:
        return git_blob_id(f, path.stat().st_size)


def matches_hub(folder: Path, files: dict[str, dict], metadata: FileMetadata) -> bool:
    """The same file set as the Hub, each LFS file matching its SHA-256 and every other file
    its git blob ID."""
    if set(files) != set(metadata):
        return False
    for name, hub in metadata.items():
        if hub.lfs_sha256 is not None:
            expected, ours = hub.lfs_sha256, files[name]["sha256"]
        else:
            expected, ours = hub.blob_id, _git_blob_id(folder / name)
        if ours != expected:
            return False
    return True


def setup_embedding(
    gh: GitHub,
    downloader: HubDownloader,
    clock: Clock = utc_now,
    manifests_dir: Path | None = None,
    code_state: Callable[[], str] = clean_head,
) -> int:
    """`specwalk stage-a embedding`: writes embedding.json only once every check has passed."""
    manifests_dir = paths.MANIFESTS_DIR if manifests_dir is None else manifests_dir
    dest = paths.MODELS_DIR / MODEL  # read at call time: tests redirect it
    with attempt(manifests_dir / "attempts.jsonl", clock, Command.STAGE_A_EMBEDDING):
        specwalk_commit = code_state()
        if dest.exists() and any(dest.iterdir()):  # "on first download": no stale files hashed
            raise Refused(Reason.MODEL_DIR_NOT_EMPTY)
        corpus_sha = check_corpus_commit(gh)
        commit = require_commit_id(downloader.download(MODEL, REQUESTED_REVISION, dest))
        files = file_digests(dest)
        # The Hub inventory first: an incomplete download is bad data, not a rule (ADR 0039).
        if not matches_hub(dest, files, downloader.file_metadata(MODEL, commit)):
            raise Aborted(Reason.EMBEDDING_DIGEST_MISMATCH)  # bad data, not a rule (ADR 0020)
        if not any(f["weights"] for f in files.values()):  # section 10 records weight digests
            raise Refused(Reason.EMBEDDING_NO_WEIGHTS)
        manifest = shared_fields(clock, gh, specwalk_commit, corpus_sha) | {
            "model": MODEL,
            "requested_revision": REQUESTED_REVISION,
            "revision": commit,
            "files": files,
        }
        write_atomic(
            manifests_dir / "embedding.json",
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )
    return 0


# --- the real embedder (#122, ADR 0051)

DIM = 768
MAX_TOKENS = 512
ONNX = "onnx/model.onnx"
TOKENIZER = "tokenizer.json"
POOLING_CONFIG = "1_Pooling/config.json"
SENTENCE_BERT = "sentence_bert_config.json"
SENTENCE_TRANSFORMERS = "config_sentence_transformers.json"
# The only files the embedder opens; model.safetensors and pytorch_model.bin are never read.
LOADED = (ONNX, TOKENIZER, POOLING_CONFIG, SENTENCE_BERT, SENTENCE_TRANSFORMERS)
CHECKED = (*LOADED, "tokenizer_config.json", "modules.json", "README.md")  # embedding-check
HIDDEN = "last_hidden_state"
_LOG_FATAL = 4  # onnxruntime's severity: fatal only, so a session or a run writes no error text
_INPUTS = frozenset({"input_ids", "attention_mask", "token_type_ids"})
_SHA64, _SHA40 = re.compile(r"[0-9a-f]{64}"), re.compile(r"[0-9a-f]{40}")
_VERSION = re.compile(r"[0-9][0-9A-Za-z.+-]*")
_NAME = re.compile(r"[A-Za-z0-9_.]{1,64}")
_POOLING_MODES = (
    ("cls", "cls_token"),
    ("mean", "mean_tokens"),
    ("max", "max_tokens"),
    ("mean_sqrt_len", "mean_sqrt_len_tokens"),
    ("weightedmean", "weightedmean_tokens"),
    ("lasttoken", "lasttoken"),
)
CHECK_TEXT = "specwalk embedding check"  # fixed synthetic text for embedding-check


def _unbound(detail: Detail) -> Aborted:
    return Aborted(Reason.EMBEDDING_FILES_UNBOUND, detail)


def _unexpected(detail: Detail) -> Aborted:
    return Aborted(Reason.EMBEDDING_CONFIG_UNEXPECTED, detail)


def _external_data(key: str) -> bool:
    """A listed file the ONNX runtime could pull in beyond the one verified model file."""
    k = key.lower()
    return k.endswith((".onnx_data", ".data")) or (k.startswith("onnx/") and k != ONNX)


def _parse_record(record: bytes, names: Sequence[str]) -> tuple[str, dict[str, str]]:
    """(revision, SHA-256 by file name) from the embedding record; every other shape aborts."""
    malformed = _unbound(Detail.EMBEDDING_RECORD_MALFORMED)
    doc, bad = None, False
    try:
        doc = json.loads(record, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):  # JSONDecodeError quotes the record
        bad = True
    if bad:  # raised outside the handler, so `__context__` can't keep the original
        raise malformed
    if not (isinstance(doc, dict) and isinstance(doc.get("model"), str)):
        raise malformed
    if doc["model"] != MODEL:
        raise _unbound(Detail.MODEL_NAME_DIFFERS)
    revision, files = doc.get("revision"), doc.get("files")
    if not (isinstance(revision, str) and _SHA40.fullmatch(revision) and isinstance(files, dict)):
        raise malformed
    if any(_external_data(key) for key in files):
        raise malformed
    digests: dict[str, str] = {}
    for name in names:
        entry = files.get(name)
        if not (
            isinstance(entry, dict)
            and isinstance(entry.get("sha256"), str)
            and _SHA64.fullmatch(entry["sha256"])
        ):
            raise malformed
        digests[name] = entry["sha256"]
    if files[ONNX].get("weights") is not True:
        raise malformed
    return revision, digests


def _read_verified(digests: dict[str, str]) -> dict[str, bytes]:
    """Each file read once and hashed; everything later uses these same bytes."""
    folder = paths.MODELS_DIR / MODEL  # read at call time: tests redirect it
    files = {}
    for name, digest in digests.items():
        data, missing = b"", False
        try:
            data = (folder / name).read_bytes()
        except OSError:  # the message names the path
            missing = True
        if missing:
            raise _unbound(Detail.MODEL_FILE_MISSING)
        if hashlib.sha256(data).hexdigest() != digest:
            raise _unbound(Detail.MODEL_FILE_DIFFERS)
        files[name] = data
    return files


def _config(data: bytes) -> dict:
    doc, bad = None, False
    try:
        doc = json.loads(data, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):  # JSONDecodeError quotes the file
        bad = True
    if bad:
        raise _unexpected(Detail.CONFIG_MALFORMED)
    if not isinstance(doc, dict):
        raise _unexpected(Detail.CONFIG_MALFORMED)
    return doc


def _check_configs(files: dict[str, bytes]) -> tuple[Any, int]:
    """Item (5) of the 2026-12-11 section 16 row, as the model's own digest-verified files say
    it: CLS pooling, 512 tokens, no default prompt. Returns the tokenizer and the [CLS] ID."""
    modes = {
        k: v for k, v in _config(files[POOLING_CONFIG]).items() if k.startswith("pooling_mode_")
    }
    if any(type(v) is not bool for v in modes.values()) or "pooling_mode_cls_token" not in modes:
        raise _unexpected(Detail.CONFIG_MALFORMED)
    if not modes["pooling_mode_cls_token"] or any(
        v for k, v in modes.items() if k != "pooling_mode_cls_token"
    ):
        raise _unexpected(Detail.POOLING_NOT_CLS)
    length = _config(files[SENTENCE_BERT]).get("max_seq_length")
    if type(length) is not int:
        raise _unexpected(Detail.CONFIG_MALFORMED)
    if length != MAX_TOKENS:
        raise _unexpected(Detail.MAX_LENGTH_DIFFERS)
    prompts = _config(files[SENTENCE_TRANSFORMERS])
    if not isinstance(prompts.get("prompts", {}), dict):
        raise _unexpected(Detail.CONFIG_MALFORMED)
    if prompts.get("default_prompt_name") is not None:  # named prompts are never applied
        raise _unexpected(Detail.PROMPT_PRESENT)
    from tokenizers import Tokenizer  # lazy: other commands don't pay the import

    tokenizer: Any = None
    bad = False
    try:
        tokenizer = Tokenizer.from_str(files[TOKENIZER].decode("utf-8"))
    except Exception:  # the message may quote the file
        bad = True
    if bad:
        raise _unexpected(Detail.CONFIG_MALFORMED)
    # explicit, not whatever tokenizer.json carries
    tokenizer.enable_truncation(max_length=MAX_TOKENS, direction="right")
    tokenizer.no_padding()
    cls_id = tokenizer.token_to_id("[CLS]")
    if cls_id is None:
        raise _unexpected(Detail.CLS_TOKEN_MISSING)
    return tokenizer, cls_id


def _check_session(session: Any) -> frozenset[str]:
    names = frozenset(arg.name for arg in session.get_inputs())
    if "input_ids" not in names or not names <= _INPUTS:
        raise _unexpected(Detail.INPUTS_UNEXPECTED)
    shapes = [arg.shape for arg in session.get_outputs() if arg.name == HIDDEN]
    if not (len(shapes) == 1 and isinstance(shapes[0], list | tuple) and len(shapes[0]) == 3):
        raise _unexpected(Detail.OUTPUT_UNEXPECTED)
    return names


def _onnx_session(data: bytes) -> Any:
    """The CPU session over the verified bytes: one thread, sequential, deterministic."""
    import onnxruntime as ort  # lazy: other commands don't pay the import

    ort.disable_telemetry_events()  # section 9.6; Windows builds emit ETW events otherwise
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.use_deterministic_compute = True  # the exact onnxruntime pin guarantees it exists
    options.log_severity_level = _LOG_FATAL
    session, failed = None, False
    try:
        # fallback off: the wrapper would print the native error to stdout and retry
        session = ort.InferenceSession(
            data, sess_options=options, providers=["CPUExecutionProvider"], enable_fallback=0
        )
    except Exception:  # the message may quote the model
        failed = True
    if failed:  # raised outside the handler (ADR 0057)
        raise Aborted(Reason.EMBEDDING_RUNTIME_FAILED, Detail.SESSION_LOAD_FAILED)
    return session


def _version(package: str) -> str:
    version = importlib.metadata.version(package)
    if not _VERSION.fullmatch(version):
        raise ValueError("unexpected package version")
    return version


class OnnxEmbedder:
    """bge-base-en-v1.5 over ONNX: [CLS] hidden state, L2-normalised, at most 512 tokens, no
    prefix. One text per run with no padding, so no batch or thread effect can move a vector."""

    def __init__(
        self, session: Any, tokenizer: Any, cls_id: int, inputs: frozenset[str], identity: str
    ):
        import onnxruntime as ort  # lazy: other commands don't pay the import

        self.session, self.tokenizer, self.cls_id = session, tokenizer, cls_id
        self.inputs, self.identity = inputs, identity
        self.run_options = ort.RunOptions()
        self.run_options.log_severity_level = _LOG_FATAL

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        ids = self.tokenizer.encode(text).ids
        if not (0 < len(ids) <= MAX_TOKENS and ids[0] == self.cls_id):
            raise _unexpected(Detail.TOKEN_IDS_UNEXPECTED)
        n = len(ids)
        feeds = {"input_ids": np.array([ids], dtype=np.int64)}
        if "attention_mask" in self.inputs:
            feeds["attention_mask"] = np.ones((1, n), dtype=np.int64)
        if "token_type_ids" in self.inputs:
            feeds["token_type_ids"] = np.zeros((1, n), dtype=np.int64)
        outputs, failed = None, False
        try:
            outputs = self.session.run([HIDDEN], feeds, self.run_options)
        except Exception:  # the message may quote the input
            failed = True
        if failed:
            raise Aborted(Reason.EMBEDDING_RUNTIME_FAILED, Detail.INFERENCE_FAILED)
        out = outputs[0] if isinstance(outputs, list) and len(outputs) == 1 else None
        if not (isinstance(out, np.ndarray) and out.dtype.kind == "f" and out.shape == (1, n, DIM)):
            raise Aborted(Reason.EMBEDDING_OUTPUT_INVALID, Detail.HIDDEN_STATE_INVALID)
        cls = out[0, 0, :].tolist()
        norm = math.sqrt(sum(x * x for x in cls)) if all(map(math.isfinite, cls)) else 0.0
        if not (math.isfinite(norm) and norm > 0):
            raise Aborted(Reason.EMBEDDING_OUTPUT_INVALID, Detail.CLS_VECTOR_INVALID)
        return [x / norm for x in cls]


def _build(
    revision: str,
    digests: dict[str, str],
    files: dict[str, bytes],
    session_factory: Callable[[bytes], Any],
) -> OnnxEmbedder:
    tokenizer, cls_id = _check_configs(files)
    session = session_factory(files[ONNX])
    inputs = _check_session(session)
    identity = (
        f"bge-onnx-cls-v1:model={MODEL};revision={revision};onnx={digests[ONNX]};"
        f"tokenizer={digests[TOKENIZER]};pooling=cls;normalise=l2;max_tokens={MAX_TOKENS};"
        f"prefix=none;batch=1;threads=1;onnxruntime={_version('onnxruntime')};"
        f"tokenizers={_version('tokenizers')}"
    )
    return OnnxEmbedder(session, tokenizer, cls_id, inputs, identity)


def load_embedder(
    record: bytes, session_factory: Callable[[bytes], Any] | None = None
) -> OnnxEmbedder:
    """The embedder for the local model files, which must match the embedding record's digests.
    `record` is the gate-verified embedding.json; no file is used before its digest is checked."""
    revision, digests = _parse_record(record, LOADED)
    return _build(revision, digests, _read_verified(digests), session_factory or _onnx_session)


# --- `specwalk stage-a embedding-check`: offline, read-only, fixed output lines only


class _Missing:
    pass


MISSING = _Missing()


def _fact(value: object, kind: type) -> str:
    """A bool, an int or a plain name as is; a missing key as `absent`; anything else (a float, a
    string with spaces) as `unexpected`, so no model-file text is ever printed."""
    if value is MISSING:
        return "absent"
    if kind is str:
        return value if isinstance(value, str) and _NAME.fullmatch(value) else "unexpected"
    return str(value) if type(value) is kind else "unexpected"


def _facts(revision: str, files: dict[str, bytes], session: Any) -> list[str]:
    def doc(name: str) -> object:
        try:
            return json.loads(files[name], object_pairs_hook=_unique_pairs)
        except (ValueError, RecursionError):
            return None

    def get(d: object, key: str) -> object:
        return d.get(key, MISSING) if isinstance(d, dict) else None

    pooling, prompts = doc(POOLING_CONFIG), doc(SENTENCE_TRANSFORMERS)
    known = {f"pooling_mode_{key}" for _, key in _POOLING_MODES}
    other = sum(
        v is True
        for k, v in (pooling.items() if isinstance(pooling, dict) else ())
        if k.startswith("pooling_mode_") and k not in known
    )
    named = get(prompts, "prompts")
    default = get(prompts, "default_prompt_name")
    modules = doc("modules.json")
    types = [get(m, "type") for m in modules] if isinstance(modules, list) else None
    shapes = [arg.shape for arg in session.get_outputs() if arg.name == HIDDEN]
    rank = len(shapes[0]) if shapes and isinstance(shapes[0], list | tuple) else None
    return [
        f"files: {len(files)} match manifests/embedding.json at revision {revision}",
        "pooling: "
        + " ".join(
            f"{label}={_fact(get(pooling, 'pooling_mode_' + key), bool)}"
            for label, key in _POOLING_MODES
        )
        + f" other_true={other}",
        f"sentence_bert max_seq_length: {_fact(get(doc(SENTENCE_BERT), 'max_seq_length'), int)}",
        "tokenizer_config model_max_length: "
        + _fact(get(doc("tokenizer_config.json"), "model_max_length"), int),
        "prompts: "
        + (
            str(len(named))
            if isinstance(named, dict)
            else "absent"
            if named is MISSING
            else "unexpected"
        )
        + " default_prompt_name: "
        + (
            "unexpected"
            if not isinstance(prompts, dict)
            else "none"
            if default is None or default is MISSING
            else "set"
        ),
        "modules: "
        + ("unexpected" if types is None else ",".join(_fact(t, str) for t in types))
        + "  normalize_module: "
        + str(any(isinstance(t, str) and t.endswith(".Normalize") for t in types or [])),
        "onnx inputs: "
        + ",".join(sorted(_fact(arg.name, str) for arg in session.get_inputs()))
        + f"  output {HIDDEN} rank: "
        + ("absent" if not shapes else str(rank) if rank is not None else "unexpected"),
    ]


def check_embedding(session_factory: Callable[[bytes], Any] | None = None) -> int:
    """`specwalk stage-a embedding-check`: digest-checks the model files against the working-tree
    manifests/embedding.json (not gate-verified bytes), prints the model's own pooling and
    truncation facts, then loads the embedder, so every assertion runs, and embeds a fixed string.
    Writes nothing and makes no network call; the owner runs it, never an agent."""
    record, missing = b"", False
    try:
        record = (paths.MANIFESTS_DIR / "embedding.json").read_bytes()
    except OSError:
        missing = True
    if missing:
        raise _unbound(Detail.EMBEDDING_RECORD_MALFORMED)
    revision, digests = _parse_record(record, CHECKED)
    files = _read_verified(digests)
    session = (session_factory or _onnx_session)(files[ONNX])
    for line in _facts(revision, files, session):
        print(line)
    embedder = _build(revision, digests, files, lambda _data: session)
    [vector] = embedder.embed([CHECK_TEXT])
    print(f"dimension: {len(vector)}  norm: {math.sqrt(sum(x * x for x in vector)):.6f}")
    print(f"identity: {embedder.identity}")
    return 0
