"""Atlas's own public lookups against the real services: search, one page, weather and one news feed. Only made-up public questions; no owner data.

Run on a test machine with Internet: `python scripts/live_checks.py`. Each line says what was asked for and what came back; exit 0 only when all hold.
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for part in ("core/src", "kit/src"):
    sys.path.insert(0, str(ROOT / part))

from atlas_core import app, egress, public_parser  # noqa: E402
from atlas_core.fetch_worker import IsolatedTransport  # noqa: E402
from atlas_core.weather import OpenMeteoProvider  # noqa: E402

SEARCH = "https://en.wikipedia.org/w/index.php?search={query}"  # the address scripts/setup_mac.sh saves
FEEDS = ("https://feeds.bbci.co.uk/news/technology/rss.xml", "https://www.nasa.gov/feed/", "https://hnrss.org/frontpage", "https://blog.python.org/rss.xml")


def search() -> str:
    found = egress.EgressGateway(IsolatedTransport(), search_url=SEARCH, lock_search_host=True).search("Eiffel Tower height", egress.TaintSet())
    assert "Eiffel" in found.text
    return f"{len(found.text)} characters from {found.url}"


def private_search_refused() -> str:
    taint = egress.TaintSet()
    taint.add("The boiler service at Fernhill costs 148.50 euro")
    sent: list[object] = []
    try:
        egress.EgressGateway(IsolatedTransport(), search_url=SEARCH, lock_search_host=True).search("boiler service at Fernhill", taint, on_send=sent.append)
    except egress.Denied as error:
        assert not sent
        return f"refused before sending: {error.code}"
    raise AssertionError("private words were sent")


def weather() -> str:
    with tempfile.TemporaryDirectory() as folder:
        now, days = OpenMeteoProvider(app._open_meteo_fetch, Path(folder) / "place").forecast("Lisbon")
    assert days and -40 < now.temperature_c < 55  # noqa: PLR2004 - any believable temperature
    return f"{now.temperature_c} C, {now.condition}, {len(days)} days"


def news() -> str:
    said = []
    for feed in FEEDS:  # one site may be down or refuse a test machine
        host = feed.split("/")[2]
        try:
            address = egress.resolve_public_addresses(host, egress._resolve, egress.monotonic() + 5)[0]
            text = egress.EgressGateway(IsolatedTransport()).fetch_feed_on_allowed_host(feed, host, address, lambda: None)
            found = public_parser.parse_feed(text, datetime.now(UTC))
        except (egress.Denied, ValueError, public_parser.ParserUnavailable) as error:
            print(f"        {host}: {type(error).__name__} {error}", flush=True)
            continue
        if found["headlines"]:
            said.append(f"{host}: {found['accepted']} of {found['entry_count']} stories")
    assert said
    return "; ".join(said)


CHECKS: dict[str, Callable[[], str]] = {"web search": search, "private words stay here": private_search_refused, "weather": weather, "news feed": news}


def main() -> int:
    failed = 0
    for name, check in CHECKS.items():
        try:
            print(f"OK      {name}: {check()}", flush=True)
        except Exception as error:  # noqa: BLE001 - every check is reported
            failed += 1
            print(f"FAILED  {name}: {type(error).__name__}: {str(error)[:300]} {getattr(error, 'code', '')}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
