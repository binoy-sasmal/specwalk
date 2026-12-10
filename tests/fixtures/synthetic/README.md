# Synthetic fixtures

Invented text about an invented tool, **Lanternfile**, a fictional job scheduler. The source gate (`specwalk.rag.sources`, ADR 0041) admits this folder as the only synthetic source for agent and RAG runs before the seal.

Rules for anything added here:
- Invent it. No Renovate docs text (ADR 0006), no paraphrase of any real discussion, and no `local>` preset topic.
- Every JSONL record carries `"synthetic": true` and an ID starting `syn-`; the gate refuses records without them.
