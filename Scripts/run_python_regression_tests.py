"""Run the release verifier's required Python regression modules."""

from __future__ import annotations

import json

from Scripts.release_verification import (
    PYTHON_REGRESSION_TEST_MODULES,
    run_python_test_modules,
)


def main() -> int:
    """Run the canonical inventory and print a machine-readable summary."""
    print("Modules: " + ", ".join(PYTHON_REGRESSION_TEST_MODULES))
    exit_code, summary = run_python_test_modules(PYTHON_REGRESSION_TEST_MODULES)
    print("Python regression summary: " + json.dumps(summary, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
