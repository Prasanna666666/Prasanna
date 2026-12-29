"""library serve [--host H] [--port P]"""

from __future__ import annotations

import sys

from . import web


def _serve(rest: list[str]) -> int:
    host = rest[rest.index("--host") + 1] if "--host" in rest else "127.0.0.1"
    port = int(rest[rest.index("--port") + 1]) if "--port" in rest else 8502
    return web.serve(host, port)


COMMANDS = {"serve": _serve}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in COMMANDS:
        print(__doc__)
        return 2
    return COMMANDS[args[0]](args[1:])


if __name__ == "__main__":
    raise SystemExit(main())
