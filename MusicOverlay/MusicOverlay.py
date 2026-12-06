#!/usr/bin/env python
"""Точка входа MusicOverlay.

Запуск из исходников:  python MusicOverlay.py
Демо без музыки:       python MusicOverlay.py --demo
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from app.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
