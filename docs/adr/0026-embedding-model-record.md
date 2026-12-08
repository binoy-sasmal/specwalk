# 0026. The embedding model record

**Status:** Accepted (2026-12-08, Binoy)

## Context

Pre-registration section 10 fixes the embedding model, `BAAI/bge-base-en-v1.5`, run locally. Stage A setup must record the Hugging Face commit revision and the SHA-256 of the weight files on first download, committed before any tuning; any later change is a deviation. ADR 0021 requires `manifests/embedding.json` to be frozen before any discussion text fetch. Ticket #10 adds the command that writes it.

`huggingface_hub`'s `snapshot_download(local_dir=…)` keeps its own lock and metadata files under `.cache/huggingface/` inside the download folder.

## Decision

Binoy decided on 2026-12-08 (ticket #10).

- **Command.** `specwalk stage-a embedding`, separate from the other setup commands so no frozen output is rewritten. In order, it:
  - logs its attempt;
  - refuses a dirty worktree;
  - refuses with `model_dir_not_empty` if `models/BAAI/bge-base-en-v1.5/` exists and is not empty. It deletes nothing; the author removes the folder to retry. This keeps "on first download" literal: no file from an earlier run is hashed;
  - checks the corpus commit, so a mismatch stops before any download;
  - resolves `main` to a commit and downloads the **whole** repository at that commit into the gitignored `models/` folder;
  - aborts with `commit_id_malformed` unless the resolved revision is a full 40-character lowercase hex commit ID;
  - hashes every downloaded file;
  - verifies the files against the Hub (below);
  - writes `manifests/embedding.json` only once every check has passed.
- **Files.** Every file under the model folder except the top-level `.cache/`, keyed by POSIX path relative to the folder.
- **Weight files.** A file is marked as weights when its suffix is one of `.safetensors`, `.bin`, `.onnx`, `.onnx_data`, `.pt`, `.pth`, `.h5`, `.msgpack`, `.gguf`. Setup refuses with `embedding_no_weights` if no file is marked, since section 10's record is about weight digests.
- **Verification against the Hub.** After hashing, one call reads the repository's file metadata at the resolved commit (`model_info(..., files_metadata=True)`). Setup aborts with `embedding_digest_mismatch` if any of the following holds. It is an abort, not a refusal: a mismatched download is bad data, and no protocol rule fired (ADR 0020).
  - the file sets differ (a file on one side only);
  - an LFS file's SHA-256 differs from the Hub's `lfs.sha256`;
  - a non-LFS file's git blob SHA-1 differs from the Hub's `blob_id`.
- **The manifest.** `embedding.json` holds the shared fields, `model`, `requested_revision` (`main`), `revision` (the resolved commit) and `files`: per path, `sha256` and `weights` (true or false).
- **Re-runs.** A re-run rewrites `embedding.json`, as `stage-a platforms` rewrites `platforms.json`. Its `extracted_at` changes, so once frozen, the change shows in the protocol timestamps and the freeze gate, and is a deviation under section 10.

## Consequences

- Every recorded digest is checked against the Hub's own hashes at the recorded commit, so the record describes the published model, not just what landed on disk.
- The check trusts the same Hub the files came from. It catches corruption in transit or on disk, not a compromised Hub; pinning the commit is the protection.
- The commit is resolved inside the download, so a malformed commit ID aborts only after files have landed. The next run then refuses with `model_dir_not_empty` until the author deletes the folder.
- The whole repository is downloaded, including the weights in every format it carries. That is larger than one format, but no file-selection policy has to be defended.
- Code that later loads the model (duplicate tuning, retrieval) should verify the files against `embedding.json` before use. That belongs to those tickets.
- The real run calls GitHub (the corpus check) and Hugging Face. It is made deliberately by the author, and its output is committed separately, as for #9.
- The two `huggingface_hub` calls are the only code paths not covered by tests against the real service; tests use `FakeDownloader`, and both calls are blocked in every test.
