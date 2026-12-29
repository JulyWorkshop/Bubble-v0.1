"""``python -m bubble.stage4`` 入口：转交 :func:`bubble.stage4.cli.main` 并以退出码退出。

用法::

    python -m bubble.stage4 validate <STAGE_PATH> [--json]
    python -m bubble.stage4 stock-backtest --stage PATH --start ... --end ... --capital ... --out DIR [...]
    python -m bubble.stage4 etf-backtest --codes ... --start ... --end ... --capital ... --out DIR [...]
"""

from __future__ import annotations

from .cli import main

raise SystemExit(main())
