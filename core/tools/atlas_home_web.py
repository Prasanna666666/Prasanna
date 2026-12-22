"""The Home page of the local website (PRD-4-00, owner decision 21 Dec 2026): a dark hero with search, a bento grid of sections in
each section's colour, three facts, and a table of the newest documents. Spaces and Tasks have no website screen. Everything shown is escaped.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any

from atlas_shell import SECTIONS, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page
from atlas_style import SECTION_ACCENTS

RECENT = 8
ICON_SEARCH = "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm6.2 12.2L21 20"

DESCRIPTIONS = {
    "/": "Chat with your files, mail and photos",
    "/photos": "Browse, group and find pictures",
    "/health": "Your owner summary, from your local files",
    "/finance": "Your summary, from your local files",
    "/travel": "Compare trips and costs",
    "/mail": "Read, search and draft mail",
}


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def recent(docs: Path, files: list[str]) -> list[str]:
    def mtime(name: str) -> float:
        try:
            return (docs / name).stat().st_mtime
        except OSError:
            return 0.0

    return sorted(files, key=lambda n: (-mtime(n), n))[:RECENT]


def _section_css() -> str:
    """Each section's colour sets --c (text and edge) and --glow (a faint wash) on its card. Dark theme values are used on dark surfaces."""
    # The home page is always dark, so it always uses the bright (dark-theme) accents.
    return "".join(f".home [data-s={k}]{{--c:{dk};--glow:{dk}3a}}" for k, (_lt, dk) in SECTION_ACCENTS.items())


HOME_CSS = """
.content:has(.home){background:#0d0e12}
.home{background:transparent;color:#eceef4;min-height:100dvh}
.home h1,.home h2,.home strong,.home b{color:#f6f7fb}
.home p,.home small,.home span.muted{color:#aab0bf}
.home .hero{position:relative;padding:clamp(1.4rem,3.5vw,2.6rem) 0 1.2rem;overflow:hidden}
.home .hero-art{position:absolute;right:0;top:2%;width:min(30%,400px);height:auto;opacity:.5;pointer-events:none;z-index:0}
.home .hero>*:not(.hero-art){position:relative;z-index:1}
.home .hero::before{content:"";position:absolute;inset:-30% -10% auto 30%;height:620px;background:radial-gradient(closest-side,#4f5fe866,transparent 70%),radial-gradient(closest-side at 70% 60%,#2dd4bf33,transparent 70%);pointer-events:none;animation:drift 14s ease-in-out infinite alternate}
@keyframes drift{from{transform:translate3d(0,0,0) scale(1)}to{transform:translate3d(-4%,3%,0) scale(1.08)}}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
.home .rise{animation:rise .7s cubic-bezier(.2,.8,.2,1) both}
.home .rise.d2{animation-delay:.12s}.home .rise.d3{animation-delay:.24s}.home .rise.d4{animation-delay:.36s}
.home .bento a{animation:rise .6s cubic-bezier(.2,.8,.2,1) both}
.home .bento li:nth-child(2) a{animation-delay:.05s}.home .bento li:nth-child(3) a{animation-delay:.1s}.home .bento li:nth-child(4) a{animation-delay:.15s}.home .bento li:nth-child(5) a{animation-delay:.2s}.home .bento li:nth-child(6) a{animation-delay:.25s}
.home .bento a::after{content:"";position:absolute;left:0;right:0;top:0;height:3px;background:var(--c);opacity:.85}
.home .bento a:hover::after{opacity:1;height:4px}

.home .eyebrow{display:inline-flex;align-items:center;gap:.5rem;font:600 .78rem/1 var(--sans);letter-spacing:.14em;text-transform:uppercase;color:#a9b4ff;margin:0 0 1.3rem}
.home .eyebrow i{width:.45rem;height:.45rem;border-radius:50%;background:#5eead4;box-shadow:0 0 0 4px #5eead422}
.home h1{font-family:var(--serif);font-weight:500;font-size:clamp(3rem,8.4vw,6.6rem);line-height:.96;letter-spacing:-.04em;margin:0 0 1.2rem;max-width:13ch}
.home h1 em{font-style:italic;color:#a9b4ff}
.home .lede{font-size:1.12rem;max-width:38rem;margin:0 0 2rem}
.home .bar{display:flex;align-items:center;gap:.7rem;max-width:44rem;padding:.4rem .4rem .4rem 1.2rem;border-radius:18px;background:#15171e;border:1px solid #2a2e3a;box-shadow:0 30px 60px -30px #000}
.home .bar:focus-within{border-color:#8f9bff;box-shadow:0 0 0 4px #8f9bff33}
.home .bar svg{width:22px;height:22px;stroke:#8c94a6;fill:none;stroke-width:2;flex:none}
.home .bar input{flex:1;min-width:0;border:0;background:transparent;font:1.08rem/1.4 var(--sans);color:#f6f7fb;padding:.72rem 0;outline:none}
.home .bar input::placeholder{color:#8c94a6}
.home .bar button{border:0;border-radius:12px;background:#8f9bff;color:#0d0e12;font:700 .98rem/1 var(--sans);padding:.95rem 1.35rem;cursor:pointer}
.home .bar button:hover{filter:brightness(1.08)}
.home .facts{display:flex;flex-wrap:wrap;gap:2.2rem;margin:1.4rem 0 0;padding:0;list-style:none}
.home .facts b{display:block;font:500 2.2rem/1 var(--serif);letter-spacing:-.02em}
.home .facts span{display:block;margin-top:.35rem;font-size:.9rem}
.home .block{margin:1.8rem 0 0}
.home .head{display:flex;justify-content:space-between;align-items:center;gap:1rem;border-top:1px solid #23262f;padding-top:.8rem;margin-bottom:.8rem}
.home .head h2{font:500 2.1rem/1.05 var(--serif);margin:0;letter-spacing:-.01em}
.home .head span{font-size:.9rem}
.home .bento{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.7rem;list-style:none;margin:0;padding:0}
.home .bento li{display:contents}
.home .bento a{position:relative;display:flex;flex-direction:column;gap:.75rem;min-height:8.5rem;padding:1.1rem 1.2rem;border-radius:20px;background:linear-gradient(165deg,var(--glow) 0%,#15171e 62%);border:1px solid #23262f;color:#f6f7fb;text-decoration:none;overflow:hidden;transition:transform .25s cubic-bezier(.2,.8,.2,1),border-color .25s ease,background .25s ease}
.home .bento a::before{content:"";position:absolute;right:-40px;top:-40px;width:160px;height:160px;border-radius:50%;background:radial-gradient(closest-side,var(--glow),transparent);pointer-events:none}
.home .bento a:hover,.home .bento a:focus-visible{transform:translateY(-3px);border-color:var(--c);background:#191c25}
.home .bento .ico{width:42px;height:42px;border-radius:12px;display:grid;place-items:center;background:#0d0e12;border:1px solid #2a2e3a;color:var(--c);position:relative;z-index:1}
.home .bento .ico svg{width:22px;height:22px;stroke:currentColor;fill:none;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.home .bento strong{font:500 1.35rem/1.15 var(--serif);position:relative;z-index:1}
.home .bento small{font-size:.92rem;line-height:1.45;position:relative;z-index:1}
.home .bento .go{margin-top:auto;font-size:.86rem;font-weight:700;color:var(--c);position:relative;z-index:1}
.home .bento .wide{grid-column:span 2}
.home .bento .full{grid-column:1/-1}
.home .table{display:table;width:100%;max-width:none;border-collapse:collapse;font-size:.96rem;background:transparent}
.home .table th,.home .table td{background:transparent}
.home .table th:nth-child(1),.home .table td:nth-child(1){width:6rem}
.home .table th:nth-child(3),.home .table td:nth-child(3){width:14rem;text-align:right}
.home .table td:nth-child(3) a{white-space:nowrap}
.home .table td{vertical-align:middle}
.home .table th{text-align:left;font:600 .75rem/1 var(--sans);letter-spacing:.12em;text-transform:uppercase;color:#8c94a6;padding:.6rem .7rem;border-bottom:1px solid #23262f}
.home .table td{padding:.6rem .7rem;border-bottom:1px solid #1b1d25;color:#eceef4}
.home .table tr:hover td{background:#15171e}
.home .table .kind{font:700 .72rem/1 var(--sans);letter-spacing:.08em;text-transform:uppercase;color:#a9b4ff;background:#1c2033;border-radius:7px;padding:.38rem .5rem;display:inline-block}
.home .table a{color:#a9b4ff;font-weight:600}
@media (max-width:900px){.home .bento{grid-template-columns:repeat(2,minmax(0,1fr))}.home .hero-art{display:none}}
@media (max-width:700px){.home .table{display:block;overflow-x:auto}}
@media (max-width:560px){.home .bento{grid-template-columns:1fr}.home .bento .wide,.home .bento .full{grid-column:auto}.home .facts{gap:1.4rem}}
@media (prefers-reduced-motion:reduce){.home *,.home *::before,.home *::after{animation:none!important;transition:none!important}.home .bento a:hover{transform:none}}
"""


def _card(key: str, label: str, path: str, icon: str, wide: bool) -> str:
    label = "Documents" if path == "/" else label
    cls = " class='full'" if key == "travel" else (" class='wide'" if wide else "")
    return (
        f"<li><a href='{path}' data-s='{key}'{cls}>"
        f"<span class='ico'><svg viewBox='0 0 24 24' aria-hidden='true' focusable='false'><path d='{icon}'/></svg></span>"
        f"<strong>{_e(label)}</strong><small>{_e(DESCRIPTIONS.get(path, ''))}</small>"
        "<span class='go'>Open &rarr;</span></a></li>"
    )


def _row(name: str) -> str:
    kind = name.rsplit(".", 1)[-1][:4].upper() if "." in name else "FILE"
    return f"<tr><td><span class='kind'>{_e(kind)}</span></td><td>{_e(name)}</td><td><a href='/'>Find in Documents</a></td></tr>"


def home_page(site: Any, notice: str = "") -> bytes:
    docs, files = site.docs, site.files()
    cards = "".join(
        _card(key, label, path, icon, wide=(key in ("search", "travel"))) for key, label, path, icon in SECTIONS if key not in ("home", "search")
    )  # the chat box above is the one way in; no separate search section
    recent_items = recent(docs, files)
    rows = "".join(_row(name) for name in recent_items)
    alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    index_button = (
        "<form method='post' action='/index/run'><button type='submit'>Index now</button></form>" if getattr(site, "core_link", None) is not None else ""
    )  # one indexing action for the whole app: only when the Core is connected
    page = (
        "<div class='home'><section class='hero'>"
        "<svg class='hero-art' viewBox='0 0 480 420' aria-hidden='true' focusable='false'>"
        "<defs><linearGradient id='g1' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#8f9bff'/><stop offset='1' stop-color='#3f4fd6'/></linearGradient>"
        "<linearGradient id='g2' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#5eead4'/><stop offset='1' stop-color='#0f766e'/></linearGradient>"
        "<linearGradient id='g3' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='#f9a8d4'/><stop offset='1' stop-color='#be185d'/></linearGradient></defs>"
        "<rect x='40' y='70' width='300' height='210' rx='28' fill='url(#g1)' opacity='.92' transform='rotate(-8 190 175)'/>"
        "<rect x='150' y='120' width='290' height='200' rx='28' fill='url(#g2)' opacity='.85' transform='rotate(6 295 220)'/>"
        "<rect x='100' y='230' width='270' height='150' rx='26' fill='url(#g3)' opacity='.8' transform='rotate(-3 235 305)'/>"
        "<circle cx='400' cy='60' r='34' fill='#fde68a' opacity='.75'/><circle cx='70' cy='360' r='18' fill='#c4b5fd' opacity='.9'/>"
        "<path d='M60 150 Q 160 90 260 150 T 460 150' stroke='#f6f7fb' stroke-opacity='.35' stroke-width='2' fill='none'/></svg>"
        "<p class='eyebrow rise'><i></i>On this computer</p>"
        "<h1 class='rise d2'>Everything you keep, <em>in one place.</em></h1>"
        "<p class='lede rise d3'>Ask a question about your documents, mail, photos, health, money and trips. Nothing leaves this computer. <a href='/apple' style='color:inherit;text-decoration:underline'>Add a reminder or a note</a>.</p>"
        "<form class='bar rise d4' method='post' action='/chat' role='form' aria-label='Chat'>"
        f"<svg viewBox='0 0 24 24' aria-hidden='true' focusable='false'><path d='{ICON_SEARCH}'/></svg>"
        "<input type='text' name='q' aria-label='Ask a question' placeholder='Ask a question, for example: what did the boiler repair cost?'>"
        "<button type='submit'>Ask</button></form>"
        f"{alert}{index_button}"
        f"<ul class='facts'><li><b>{len(files)}</b><span>documents in your folder</span></li>"
        f"<li><b>{len(recent_items)}</b><span>recently added</span></li>"
        "<li><b>Local</b><span>no outside model, no cloud</span></li></ul></section>"
        "<section class='block'><div class='head'><h2>Sections</h2><span>Pick where to go</span></div>"
        f"<ul class='bento'>{cards}</ul></section>"
        "<section class='block'><div class='head'><h2>Recently added</h2><span>Your newest documents</span></div>"
        + (
            f"<table class='table'><thead><tr><th>Type</th><th>Name</th><th></th></tr></thead><tbody>{rows}</tbody></table>"
            if rows
            else empty_state("Nothing added yet", "Add a document from Documents and it will show here.", "/", "Go to Documents")
        )
        + "</section></div>"
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + _section_css() + HOME_CSS + "</style></head>"
        "<body>" + open_shell("home") + page + close_shell() + "</body></html>"
    )
    return html.encode()
