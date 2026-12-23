"""The home page of the local website: the chat only. The question box, the answer above it, and the Internet and Index buttons
(the Internet one only when the Core is connected). Everything shown is escaped.
"""

from __future__ import annotations

from html import escape
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page


def _e(value: object) -> str:
    return escape(str(value), quote=True)


HOME_CSS = """
.content:has(.home){background:#0d0e12}
.home{background:transparent;color:#eceef4;min-height:100dvh}
.home h1,.home h2,.home strong,.home b{color:#f6f7fb}
.home p,.home small,.home span.muted{color:#aab0bf}
.home .hero{position:relative;padding:clamp(1.4rem,3.5vw,2.6rem) 0 1.2rem;overflow:hidden}
.home .hero>*:not(.hero-art){position:relative;z-index:1}
.home .hero::before{content:"";position:absolute;inset:-30% -10% auto 30%;height:620px;background:radial-gradient(closest-side,#4f5fe866,transparent 70%),radial-gradient(closest-side at 70% 60%,#2dd4bf33,transparent 70%);pointer-events:none;animation:drift 14s ease-in-out infinite alternate}
@keyframes drift{from{transform:translate3d(0,0,0) scale(1)}to{transform:translate3d(-4%,3%,0) scale(1.08)}}
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
.home .rise{animation:rise .7s cubic-bezier(.2,.8,.2,1) both}
.home .rise.d2{animation-delay:.12s}.home .rise.d3{animation-delay:.24s}.home .rise.d4{animation-delay:.36s}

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
@media (prefers-reduced-motion:reduce){.home *,.home *::before,.home *::after{animation:none!important;transition:none!important}.home .bento a:hover{transform:none}}
"""


def home_page(site: Any, notice: str = "", core_html: str | None = None, internet: bool | None = None, panel: str = "") -> bytes:
    """The home page is the chat: the conversation above, the question box at the bottom, and the Internet switch. `internet` is the
    public-research state from the Core (None when the Core is not connected)."""
    alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    index_button = (
        "<form method='post' action='/index/run'><button type='submit'>Index now</button></form>" if getattr(site, "core_link", None) is not None else ""
    )  # one indexing action for the whole app: only when the Core is connected
    if internet is None:
        switch = "<p class='lede'>Internet: the Core is not connected.</p>"
    elif internet:
        switch = "<form method='post' action='/internet/disconnect'><button type='submit'>Internet: on (disconnect)</button></form>"
    else:
        switch = "<form method='post' action='/internet/connect'><button type='submit'>Internet: off (connect)</button></form>"
    answer = f"<div class='chat-log'>{core_html}</div>" if core_html else ""
    page = (
        "<div class='home'><section class='hero'>"
        "<p class='eyebrow rise'><i></i>On this computer</p>"
        "<h1 class='rise d2'>Ask about <em>your files.</em></h1>"
        f"{alert}{answer}{panel}"
        "<form class='bar rise d4' method='post' action='/chat' role='form' aria-label='Chat'>"
        "<input type='text' name='q' aria-label='Ask a question' placeholder='Ask a question, for example: what did the boiler repair cost?'>"
        "<button type='submit'>Ask</button></form>"
        f"<div class='controls'>{switch}{index_button}</div>"
        "</section></div>"
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + HOME_CSS + "</style></head>"
        "<body>" + open_shell("home") + page + close_shell() + "</body></html>"
    )
    return html.encode()
