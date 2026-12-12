"""Vercel entrypoint for the remote desk hub.

The package lives in a ``src/`` layout, so the package directory has to be on
``sys.path`` before it can be imported. Vercel loads the ``app`` variable from
this file automatically (``app.py`` is one of its supported entrypoints).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from wtp_operator.remote.hub import app  # noqa: E402  (path set up above)

__all__ = ["app"]
