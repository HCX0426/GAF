"""gaf_test_utils.py — thin re-export of the shared test helper.

The one implementation lives in ``scripts/_test_utils.py`` (shared with
``scripts/tests/``). ``backend/`` is a separate pytest rootdir
(``pythonpath = ["backend"]`` in pyproject.toml) and does not import the
``scripts`` package, so this module loads the helper by file path and
re-exports it.

Keep it thin: no logic here, otherwise the helper forks. The load-by-path
shim is the part that is easy to get subtly wrong, so it exists exactly once.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_HELPER_PATH = Path(__file__).resolve().parent.parent / "scripts" / "_test_utils.py"


def _load():
    spec = importlib.util.spec_from_file_location("_gaf_test_utils", _HELPER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_module = _load()

force_rmtree = _module.force_rmtree
import_temp_dir = _module.import_temp_dir

__all__ = ["force_rmtree", "import_temp_dir"]
