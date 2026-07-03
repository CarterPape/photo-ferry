"""
Smoke test for `cli` — the entrypoint module imports and exposes `main`.

`cli` is pure `# pragma: no cover` boundary wiring (real `Paths.default`, ejects, osascript), so its bodies are untested by design; importing it here executes the module-level wiring so the collaborator imports stay honest.
"""

from __future__ import annotations

from photo_ferry import cli


def test_cli_exposes_a_callable_main() -> None:
    assert callable(cli.main)
