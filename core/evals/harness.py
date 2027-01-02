"""Developer entry point for the packaged frozen synthetic evaluation harness."""

from atlas_core.frozen_evals import SET_FILE, ScriptedModel, main, run, set_sha256

__all__ = ["SET_FILE", "ScriptedModel", "main", "run", "set_sha256"]

if __name__ == "__main__":
    raise SystemExit(main())
