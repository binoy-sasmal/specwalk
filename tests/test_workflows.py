from specwalk.paths import REPO_ROOT


def test_protocol_timestamps_are_recorded_only_on_main():
    # Push is already limited to main; the job guard also covers manual dispatch (ADR-0018).
    workflow = (REPO_ROOT / ".github" / "workflows" / "protocol-timestamp.yml").read_text(
        encoding="utf-8"
    )
    assert "  record:\n    if: github.ref == 'refs/heads/main'  #" in workflow
