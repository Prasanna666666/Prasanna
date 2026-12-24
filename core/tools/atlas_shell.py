"""The shared frame of every Atlas website page: a sidebar on wide screens, a bottom bar on phones, a command palette (Ctrl/Cmd+K or /),
and a theme switch. It loads nothing from outside the page: icons are inline SVG and the one script is inline (the page's policy allows it).
"""

from __future__ import annotations

from html import escape

# (key, label, path, icon path data). Icons are Lucide-style strokes on a 24x24 grid.
SECTIONS = (
    ("home", "Home", "/home", "M3 10.5 12 3l9 7.5V21h-6v-6H9v6H3z"),
    ("today", "Dashboard", "/today", "M12 4v2m0 12v2M4 12h2m12 0h2M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z"),
    ("search", "Search", "/", "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm6.2 12.2L21 20"),
    ("photos", "Photos", "/photos", "M4 5h16v14H4zM4 16l4.5-4.5L12 15l2.5-2.5L20 17M9 9.5a1.2 1.2 0 1 0 0-.01"),
    ("mail", "Mail", "/mail", "M4 6h16v12H4zM4 7l8 6 8-6"),
    ("health", "Health", "/health", "M12 21s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 11c0 5.6-7 10-7 10z"),
    ("finance", "Finance", "/finance", "M4 19V9m6 10V5m6 14v-7m4 7H2"),
    ("house", "Energy", "/house", "M13 3 5 14h6l-1 7 8-11h-6z"),
    ("occasions", "Dates", "/occasions", "M7 3v3m10-3v3M4 8h16v12H4zM8 12h3m2 0h3M8 16h3"),
    ("calendar", "Calendar", "/calendar", "M4 5h16v15H4zM4 10h16M8 3v4m8-4v4M8 14h3m2 0h3M8 17h3"),
    ("actions", "Actions", "/actions", "M4 7h11M11 4l4 3-4 3M20 17H9M13 14l-4 3 4 3"),
    ("travel", "Travel", "/travel", "M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18"),
    ("settings", "Settings", "/settings", "M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7zM12 2v3m0 14v3M2 12h3m14 0h3"),
)
PALETTE_ITEMS = (*((label, path) for _key, label, path, _icon in SECTIONS), ("Signed-in sites", "/sites"))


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
PLUG = "M9 2v5M15 2v5M7 7h10v4a5 5 0 0 1-10 0zM12 16v6"


def empty_state(title: str, text: str, href: str = "", label: str = "", icon: str = INBOX) -> str:
    """A designed empty state: an icon, what is missing, and the one next step. Plain text is escaped; no script."""
    action = f"<a class='btn' href='{escape(href, quote=True)}'>{escape(label)}</a>" if href and label else ""
    return f"<div class='empty'><span class='ic'>{_icon(icon)}</span><strong>{escape(title)}</strong><p>{escape(text)}</p>{action}</div>"


TOP = ("home", "today")
RAIL_LABELS = {"home": "New chat"}


def _links(active: str) -> str:
    """New chat, Dashboard and Past chats first, then every other section, all in view."""
    top: list[str] = []
    apps: list[str] = []
    for key, label, path, icon in SECTIONS:
        current = " aria-current='page'" if key == active else ""
        link = f"<a class='navlink' href='{path}'{current}>{_icon(icon)}<span>{escape(RAIL_LABELS.get(key, label))}</span></a>"
        (top if key in TOP else apps).append(link)
    top.append(f"<a class='navlink' href='/history'>{_icon(INBOX)}<span>Past chats</span></a>")
    return f"{''.join(top)}<p class='rail-head'>Apps</p>{''.join(apps)}"


def open_shell(active: str) -> str:
    """Everything before the page's own content: the sidebar, the top bar and the opening of <main>."""
    return (
        f"<div class='app' data-section='{escape(active)}'>"
        "<aside class='side' aria-label='Sections'>"
        f"<a class='brand' href='/home' aria-label='Atlas home'>{MARK}<span>Atlas</span></a>"
        f"<nav class='rail' aria-label='Main'>{_links(active)}</nav>"
        "<div class='side-foot'>"
        "<button type='button' class='ghost' id='palette-open' aria-keyshortcuts='Control+K Meta+K'>Quick find <kbd>Ctrl K</kbd></button>"
        "<button type='button' class='ghost' id='theme' aria-label='Switch light and dark theme'>Theme</button>"
        "<p class='local'>Your files stay on this computer.<span class='visually-hidden'> Provider searches, such as Gmail, are sent to that provider.</span></p>"
        "</div></aside>"
        f"<main class='content' id='main' data-eyebrow='{escape({k: name for k, name, _p, _i in SECTIONS}.get(active, 'Atlas'))}'>"
    )


def close_shell() -> str:
    """The end of <main>, the phone bottom bar, the quick-find dialog and the script."""
    items = "".join(f"<li><a href='{path}'>{escape(label)}</a></li>" for label, path in PALETTE_ITEMS)
    tabs = "".join(f"<a href='{path}' aria-label='{escape(label)}'>{_icon(icon)}<span>{escape(label)}</span></a>" for _key, label, path, icon in SECTIONS[:5])
    # Review finding 6: on phones the side panel is hidden, so this button opens the same quick-find list of every destination.
    tabs += "<button type='button' id='palette-open-small' aria-label='More sections and quick find' aria-haspopup='dialog'><span aria-hidden='true'>&#8943;</span><span>More</span></button>"
    return (
        "</main></div>"
        f"<nav class='tabbar' aria-label='Main, small screens'>{tabs}</nav>"
        "<dialog id='palette' aria-labelledby='palette-title'>"
        "<form method='dialog' class='pal-head'><h2 id='palette-title'>Quick find</h2>"
        "<input id='pal-input' type='search' placeholder='Go to a section…' aria-label='Go to a section' autocomplete='off'></form>"
        f"<ul class='pal-list' id='pal-list'>{items}</ul>"
        "<p class='pal-hint'>Enter to open · Esc to close · / also opens this</p>"
        "</dialog>"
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
  var dlg=document.getElementById('palette'),input=document.getElementById('pal-input'),list=document.getElementById('pal-list');
  function openPalette(){if(!dlg)return;if(dlg.showModal)dlg.showModal();else dlg.setAttribute('open','');input.value='';filter();input.focus();}
  function filter(){var q=input.value.trim().toLowerCase();Array.prototype.forEach.call(list.children,function(li){li.hidden=q!==''&&li.textContent.toLowerCase().indexOf(q)<0;});}
  var open=document.getElementById('palette-open');if(open)open.onclick=openPalette;
  var more=document.getElementById('palette-open-small');if(more)more.onclick=openPalette;
  if(input){input.oninput=filter;input.onkeydown=function(e){if(e.key==='Enter'){var first=Array.prototype.find.call(list.children,function(li){return !li.hidden;});if(first){location.href=first.firstChild.getAttribute('href');}}};}
  document.addEventListener('keydown',function(e){
    var typing=/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();openPalette();}
    else if(e.key==='/'&&!typing&&!(dlg&&dlg.open)){e.preventDefault();openPalette();}
  });
})();
"""
