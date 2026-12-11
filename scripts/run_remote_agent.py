"""Entry point the installed Windows task runs.

The scheduled task starts this with ``pythonw`` (no console window), so the
agent's output is appended to a log file instead of a terminal. Everything
after ``--log <path>`` is handed to the normal agent command line.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

DEFAULT_LOG = Path.home() / ".wtp-remote" / "agent.log"


def _stamp(text: str) -> str:
    return f"--- {datetime.now().isoformat(timespec='seconds')} {text}\n"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    log_path = DEFAULT_LOG
    if "--log" in args:
        index = args.index("--log")
        if index + 1 >= len(args):
            print("--log needs a path", file=sys.stderr)
            return 2
        log_path = Path(args[index + 1]).expanduser()
        del args[index : index + 2]

    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", buffering=1) as log:
        sys.stdout = log
        sys.stderr = log
        log.write(_stamp("agent starting"))
        try:
            from wtp_operator.remote.agent import main as agent_main

            return agent_main(args)
        except SystemExit as exc:  # argparse and "pair it again" both land here
            if exc.code not in (0, None):
                log.write(_stamp(f"agent exited: {exc.code}"))
                return exc.code if isinstance(exc.code, int) else 1
            return 0
        finally:
            log.write(_stamp("agent stopped"))
            sys.stdout = sys.__stdout__
            sys.stderr = sys.__stderr__


if __name__ == "__main__":
    raise SystemExit(main())
