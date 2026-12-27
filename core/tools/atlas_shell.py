"""The shared frame of every Atlas website page: a sidebar on wide screens, a bottom bar on phones, a command palette (Ctrl/Cmd+K or /),
and a theme switch. It loads nothing from outside the page: icons are inline SVG and the one script is inline (the page's policy allows it).
"""

from __future__ import annotations

from html import escape

# (key, label, path, icon path data). Icons are Lucide-style strokes on a 24x24 grid. TOP leads, MY_LIFE is the named group,
# QUIET sits at the bottom. OTHERS have no rail entry: quick find and in-page links reach them.
TOP = (
    ("home", "Home", "/home", "M3 10.5 12 3l9 7.5V21h-6v-6H9v6H3z"),
    ("today", "Today", "/today", "M12 4v2m0 12v2M4 12h2m12 0h2M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z"),
)
MY_LIFE = (
    ("photos", "Photos", "/pages/photos", "M4 5h16v14H4zM4 16l4.5-4.5L12 15l2.5-2.5L20 17M9 9.5a1.2 1.2 0 1 0 0-.01"),
    ("search", "Documents", "/documents", "M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6"),
    ("health", "Health", "/pages/health", "M12 21s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 11c0 5.6-7 10-7 10z"),
    ("travel", "Travel", "/travel", "M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18"),
    ("finance", "Finance", "/pages/money", "M4 19V9m6 10V5m6 14v-7m4 7H2"),
    ("house", "Home & Energy", "/house", "M13 3 5 14h6l-1 7 8-11h-6z"),
)
QUIET = (
    ("actions", "Activity", "/actions", "M4 7h11M11 4l4 3-4 3M20 17H9M13 14l-4 3 4 3"),
    ("settings", "Settings", "/settings", "M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7zM12 2v3m0 14v3M2 12h3m14 0h3"),
)
# SCR-01 (owner direction, 21 Dec 2026): the rail holds only the domain workspaces, Activity and Settings. Radar, Practice, Mail, Dates and
# Calendar have no rail entry; they are reached from Quick find and in-page links.
OTHERS = (
    ("radar", "Radar", "/radar", "M12 3a9 9 0 1 0 9 9M12 7a5 5 0 1 0 5 5M12 12l7-7"),
    ("practice", "Practice", "/practice", "M4 5h16v11H9l-5 4zM8 9h8M8 12h5"),
    ("mail", "Mail", "/mail", "M4 6h16v12H4zM4 7l8 6 8-6"),
    ("occasions", "Dates", "/occasions", "M7 3v3m10-3v3M4 8h16v12H4zM8 12h3m2 0h3M8 16h3"),
    ("calendar", "Calendar", "/calendar", "M4 5h16v15H4zM4 10h16M8 3v4m8-4v4M8 14h3m2 0h3M8 17h3"),
)
# LEGACY_ROUTES (website screen set, DECISIONS.md, 21 Dec 2026): the /do page is still served for existing users and tests, but it has no rail entry and no quick-find
# entry. Only its page heading (eyebrow) is kept here.
LEGACY_ROUTES = (("do", "Web and app tasks", "/do", "M4 6h16v10H4zM2 20h20M10 9l4 2-4 2z"),)
SECTIONS = (*TOP, *MY_LIFE, *QUIET, *OTHERS, *LEGACY_ROUTES)
PALETTE_ITEMS = (
    *((label, path) for _key, label, path, _icon in (*MY_LIFE, *TOP, *QUIET, *OTHERS)),
    ("Search", "/"),
    ("Goals", "/goals"),
    ("Past chats", "/history"),
    ("Meals and activity", "/week"),
    ("Household", "/household"),
    ("Signed-in sites", "/sites"),
    ("Connections", "/connections"),
)


def _palette_groups() -> str:
    """Quick find grouped (PRD-Q06, SCR-01 owner direction): My life first, then Today and Home, Activity and settings, and the rest."""
    named = (("My life", MY_LIFE), ("Today and Home", TOP), ("Activity and settings", QUIET))
    placed = {path for _key, _label, path, _icon in (*MY_LIFE, *TOP, *QUIET)}
    rest = tuple((label, path) for label, path in PALETTE_ITEMS if path not in placed)
    sections = []
    for number, (title, rows) in enumerate(named):
        links = "".join(f"<li><a href='{path}'>{escape(label)}</a></li>" for _key, label, path, _icon in rows)
        sections.append(_group(number, title, links))
    if rest:
        links = "".join(f"<li><a href='{path}'>{escape(label)}</a></li>" for label, path in rest)
        sections.append(_group(len(named), "More", links))
    return "".join(sections)


def _group(number: int, title: str, links: str) -> str:
    return f"<section class='pal-group' aria-labelledby='pal-group-{number}'><h3 id='pal-group-{number}'>{escape(title)}</h3><ul>{links}</ul></section>"


def _icon(d: str) -> str:
    return f'<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="{d}"/></svg>'


# Atlas Wayfinder: two folded paths forming an A. The geometry is the chosen mark, unchanged; it takes the colour of the text around it.
WAYFINDER = '<path d="M12 82 43 16H56L27 82Z"/><path d="M59 24 88 82H73L64 64H39L46 52H58L51 37Z"/>'
MARK = f"<span class='mark' aria-hidden='true'><svg viewBox='0 0 100 100' focusable='false'>{WAYFINDER}</svg></span>"
FAVICON_PATH = "/favicon.svg"
FAVICON = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><style>rect{fill:#F5F6F0}path{fill:#14675C}"
    "@media (prefers-color-scheme:dark){rect{fill:#172725}path{fill:#A2D8C8}}</style>"
    f"<rect width='100' height='100' rx='18'/>{WAYFINDER}</svg>"
).encode()
FAVICON_LINK = f"<link rel='icon' type='image/svg+xml' href='{FAVICON_PATH}'>".encode()
INBOX = "M4 13l2.5-7h11L20 13v6H4zM4 13h4.5l1.2 2h4.6l1.2-2H20"
GRID = "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"
PLUG = "M9 2v5M15 2v5M7 7h10v4a5 5 0 0 1-10 0zM12 16v6"


def empty_state(title: str, text: str, href: str = "", label: str = "", icon: str = INBOX) -> str:
    """A designed empty state: an icon, what is missing, and the one next step. Plain text is escaped; no script."""
    action = f"<a class='btn' href='{escape(href, quote=True)}'>{escape(label)}</a>" if href and label else ""
    return f"<div class='empty'><span class='ic'>{_icon(icon)}</span><strong>{escape(title)}</strong><p>{escape(text)}</p>{action}</div>"


def _link(active: str, key: str, label: str, path: str, icon: str) -> str:
    current = " aria-current='page'" if key == active else ""
    return f"<a class='navlink' href='{path}'{current}>{_icon(icon)}<span>{escape(label)}</span></a>"


def _links(active: str) -> str:
    """Home and Today first, then the My life group."""
    top = "".join(_link(active, *row) for row in TOP)
    life = "".join(_link(active, *row) for row in MY_LIFE)
    return f"<div class='rail-top'>{top}</div><p class='rail-head' id='my-life'>My life</p><div role='group' aria-labelledby='my-life'>{life}</div>"


def open_shell(active: str, quick_find: bool = True) -> str:
    """Everything before the page's own content: the sidebar, the top bar and the opening of <main>. `quick_find=False` leaves out the Quick find button (Home)."""
    find = "<button type='button' class='ghost' id='palette-open' aria-keyshortcuts='Control+K Meta+K'>Quick find <kbd>Ctrl K</kbd></button>" if quick_find else ""
    return (
        f"<div class='app' data-section='{escape(active)}'>"
        "<aside class='side' aria-label='Sections'>"
        f"<a class='brand' href='/home' aria-label='Atlas home'>{MARK}<span>Atlas</span></a>"
        f"{find}"
        f"<nav class='rail' aria-label='Main'>{_links(active)}</nav>"
        "<div class='side-foot'>"
        f"<nav class='rail quiet' aria-label='Activity and settings'>{''.join(_link(active, *row) for row in QUIET)}</nav>"
        "<div class='foot-row'>"
        "<button type='button' class='ghost' id='theme' aria-label='Switch light and dark theme'>Theme</button></div>"
        "</div></aside>"
        f"<main class='content' id='main' data-eyebrow='{escape({k: name for k, name, _p, _i in SECTIONS}.get(active, 'Atlas'))}'>"
    )


def close_shell(quick_find: bool = True) -> str:
    """The end of <main>, the phone bottom bar, the quick-find dialog and the script. `quick_find=False` leaves out the dialog and its phone button (Home)."""
    bar = [f"<a href='{path}' aria-label='{escape(label)}'>{_icon(icon)}<span>{escape(label)}</span></a>" for _key, label, path, icon in (*TOP, *QUIET)]
    dialog = ""
    if quick_find:
        groups = _palette_groups()
        # Review finding 6: on phones the side panel is hidden, so this button opens the quick-find list: My life first in reach, then every destination.
        bar.insert(
            2,
            f"<button type='button' id='palette-open-small' aria-label='My life and quick find' aria-haspopup='dialog'>{_icon(GRID)}<span>My life</span></button>",
        )
        dialog = (
            "<dialog id='palette' aria-labelledby='palette-title'>"
            "<form method='dialog' class='pal-head'><h2 id='palette-title'>Quick find</h2>"
            "<input id='pal-input' type='search' placeholder='Go to a section…' aria-label='Go to a section' autocomplete='off'></form>"
            f"<div class='pal-list' id='pal-list'>{groups}</div>"
            "<p class='pal-hint'>Enter to open · Esc to close · / also opens this</p>"
            "</dialog>"
        )
    tabs = "".join(bar)
    return (
        "</main></div>"
        f"<nav class='tabbar' aria-label='Main, small screens'>{tabs}</nav>"
        f"{dialog}"
        f"<script>{SCRIPT}</script>"
    )


SCRIPT = """
(function(){
  var root=document.documentElement,key='atlas-theme';
  try{var saved=localStorage.getItem(key);if(saved)root.setAttribute('data-theme',saved);}catch(e){}
  var theme=document.getElementById('theme');
  if(theme)theme.onclick=function(){
    var dark=(root.getAttribute('data-theme')||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'))==='dark';
    var next=dark?'light':'dark';root.setAttribute('data-theme',next);
    try{localStorage.setItem(key,next);}catch(e){}
  };
  var here=document.querySelector('.side .navlink[aria-current]');
  if(here){var tab=document.querySelector('.tabbar a[href="'+here.getAttribute('href')+'"]');if(tab)tab.setAttribute('aria-current','page');}
  var dlg=document.getElementById('palette'),input=document.getElementById('pal-input'),list=document.getElementById('pal-list');
  function openPalette(){if(!dlg)return;if(dlg.showModal)dlg.showModal();else dlg.setAttribute('open','');input.value='';filter();input.focus();}
  function filter(){var q=input.value.trim().toLowerCase();Array.prototype.forEach.call(list.querySelectorAll('li'),function(li){li.hidden=q!==''&&li.textContent.toLowerCase().indexOf(q)<0;});Array.prototype.forEach.call(list.querySelectorAll('.pal-group'),function(sec){sec.hidden=!sec.querySelector('li:not([hidden])');});}
  var open=document.getElementById('palette-open');if(open)open.onclick=openPalette;
  var more=document.getElementById('palette-open-small');if(more)more.onclick=openPalette;
  if(input){input.oninput=filter;input.onkeydown=function(e){if(e.key==='Enter'){var first=Array.prototype.find.call(list.querySelectorAll('li'),function(li){return !li.hidden;});if(first){location.href=first.firstChild.getAttribute('href');}}};}
  document.addEventListener('keydown',function(e){
    var typing=/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();openPalette();}
    else if(e.key==='/'&&!typing&&!(dlg&&dlg.open)){e.preventDefault();openPalette();}
  });
})();
"""
