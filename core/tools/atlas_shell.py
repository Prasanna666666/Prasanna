"""The shared frame of every Atlas website page: a sidebar on wide screens, a bottom bar on phones, a command palette (Ctrl/Cmd+K or /),
and a theme switch. It loads nothing from outside the page: icons are inline SVG and the one script is inline (the page's policy allows it).
"""

from __future__ import annotations

from html import escape

# (key, label, path, icon path data). Icons are Lucide-style strokes on a 24x24 grid. TOP leads, LIFE and SOURCES are the two named groups,
# QUIET sits at the bottom. OTHERS have no rail entry: quick find and in-page links reach them.
TOP = (
    ("home", "Chat", "/home", "M4 5h16v11H9l-5 4zM8 9h8M8 12h5"),
    ("today", "Today", "/pages/today", "M12 3v2m0 14v2M3 12h2m14 0h2M5.6 5.6 7 7m10 10 1.4 1.4M18.4 5.6 17 7M7 17l-1.4 1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"),
    ("mail", "Mail", "/mail", "M4 6h16v12H4zM4 7l8 6 8-6"),
)
LIFE = (
    ("health", "Health", "/pages/health", "M12 21s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 11c0 5.6-7 10-7 10z"),
    ("travel", "Travel", "/pages/travel", "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3.4 3.4 3.4 14.600 0 18M12 3c-3.400 3.400-3.400 14.600 0 18"),
    ("finance", "Finance", "/pages/money", "M4 19V9m6 10V5m6 14v-7m4 7H2"),
    ("house", "Home", "/pages/energy", "M13 3 5 14h6l-1 7 8-11h-6z"),
)
# where things come from (owner: Photos, Documents and Mail together, last)
SOURCES = (
    ("photos", "Photos", "/pages/photos", "M4 5h16v14H4zM4 16l4.5-4.5L12 15l2.5-2.5L20 17M9 9.5a1.2 1.2 0 1 0 0-.01"),
    ("search", "Documents", "/pages/documents", "M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6"),
    TOP[2],
)
MY_LIFE = (*LIFE, *SOURCES[:2])  # every named screen but Mail, which the bar already holds
QUIET = (
    ("actions", "Activity", "/actions", "M4 7h11M11 4l4 3-4 3M20 17H9M13 14l-4 3 4 3"),
    (
        "settings",
        "Settings",
        "/settings",
        "M4 7h9m5 0h2M4 17h2m5 0h9M15.5 4.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5zM8.500 14.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5z",
    ),
)
# SCR-01 (owner direction, 21 Dec 2026): the rail holds only the domain workspaces, Activity and Settings. Radar, Practice, Mail, Dates and
# Calendar have no rail entry; they are reached from Quick find and in-page links.
OTHERS = (
    ("radar", "Radar", "/radar", "M12 3a9 9 0 1 0 9 9M12 7a5 5 0 1 0 5 5M12 12l7-7"),
    ("practice", "Practice", "/practice", "M4 5h16v11H9l-5 4zM8 9h8M8 12h5"),
    ("occasions", "Dates", "/occasions", "M7 3v3m10-3v3M4 8h16v12H4zM8 12h3m2 0h3M8 16h3"),
    ("calendar", "Calendar", "/calendar", "M4 5h16v15H4zM4 10h16M8 3v4m8-4v4M8 14h3m2 0h3M8 17h3"),
)
# LEGACY_ROUTES (website screen set, DECISIONS.md, 21 Dec 2026): the /do page is still served for existing users and tests, but it has no rail entry and no quick-find
# entry. Only its page heading (eyebrow) is kept here.
LEGACY_ROUTES = (("do", "Web and app tasks", "/do", "M4 6h16v10H4zM2 20h20M10 9l4 2-4 2z"),)
SECTIONS = (*TOP, *MY_LIFE, *QUIET, *OTHERS, *LEGACY_ROUTES)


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
    """Chat and Today first, then Life, then Sources (owner)."""
    out = f"<div class='rail-top'>{''.join(_link(active, *row) for row in TOP if row[0] != 'mail')}</div>"
    for name, rows in (("Life", LIFE), ("Sources", SOURCES)):
        ident = f"rail-{name.lower()}"
        links = "".join(_link(active, *row) for row in rows)
        out += f"<p class='rail-head' id='{ident}'>{name}</p><div role='group' aria-labelledby='{ident}'>{links}</div>"
    return out


def open_shell(active: str) -> str:
    """Everything before the page's own content: the menu and the opening of <main>."""
    return (
        f"<div class='app' data-section='{escape(active)}'>"
        "<aside class='side' aria-label='Sections'>"
        f"<a class='brand' href='/home' aria-label='Atlas home'>{MARK}<span>Atlas</span></a>"
        f"<nav class='rail' aria-label='Main'>{_links(active)}</nav>"
        "<div class='side-foot'>"
        f"<nav class='rail quiet' aria-label='Activity and settings'>{''.join(_link(active, *row) for row in QUIET)}</nav>"
        "</div></aside>"
        f"<main class='content' id='main' tabindex='-1' data-eyebrow='{escape({k: name for k, name, _p, _i in SECTIONS}.get(active, 'Atlas'))}'>"
    )


def close_shell(quick_find: bool = True) -> str:
    """The end of <main>, the phone bottom bar, the optional navigation palette and the frame's script."""
    bar = [f"<a href='{path}' aria-label='{escape(label)}'>{_icon(icon)}<span>{escape(label)}</span></a>" for _key, label, path, icon in (*TOP, QUIET[1])]
    dialog = ""
    if quick_find:
        bar.insert(2, f"<button type='button' id='palette-open-small' aria-label='My life' aria-haspopup='dialog'>{_icon(GRID)}<span>My life</span></button>")
        groups = "".join(
            f"<p class='rail-head'{'' if n else ' id=' + chr(39) + 'palette-title' + chr(39)}>{name}</p><nav class='lives' aria-label='{name}'>"
            + "".join(f"<a class='life l-{key}' href='{path}'>{_icon(icon)}<span>{escape(label)}</span></a>" for key, label, path, icon in rows)
            + "</nav>"
            for n, (name, rows) in enumerate((("Life", LIFE), ("Sources", SOURCES)))
        )
        dialog = f"<dialog id='palette' aria-labelledby='palette-title'>{groups}</dialog>"
    return f"</main></div><nav class='tabbar' aria-label='Main, small screens'>{''.join(bar)}</nav>{dialog}<script data-frame>{SCRIPT}</script>"


# The frame's script. A menu or page link, Back, and every form change the page in place: the next page is fetched from this server, its <main>
# replaces this one and the menu stays where it is. The open page also asks this server again every few seconds and redraws only when the Core's
# answer changed. Without script every link and form still works as a plain one.
SCRIPT = r"""
(function(){
  function status(){
    var box=document.getElementById('reading'),wait=3000;  // the bars live in one place, Settings; elsewhere nothing is asked
    (!box||document.hidden?Promise.resolve(null):fetch('/status.json',{credentials:'same-origin'}).then(function(r){return r.ok?r.json():null;})).then(function(data){
      if(!data)return;
      box.querySelectorAll('[data-read]').forEach(function(line){
        line.textContent='';
        data.sources.forEach(function(row){
          if(row.name!==line.dataset.read||!row.left)return;
          var bar=document.createElement('progress'),said=document.createElement('b');
          var more=row.left;bar.max=100;bar.value=row.percent;said.textContent=row.percent+'% · '+more.toLocaleString()+' left';
          line.appendChild(bar);line.appendChild(said);
        });
      });
    }).catch(function(){}).then(function(){setTimeout(status,wait);});
  }
  status();
  var root=document.documentElement,key='atlas-theme',nonce=(document.currentScript||{}).nonce||'';
  var on=document.addEventListener.bind(document),winOn=window.addEventListener.bind(window),every=window.setInterval.bind(window);
  /* Light by day, dark from 19:00 to 07:00 on this computer's clock, unless the owner picked Light or Dark. */
  function theme(){var saved='';try{saved=localStorage.getItem(key)||'';}catch(e){}var hour=new Date().getHours();root.setAttribute('data-theme',saved||(hour>=7&&hour<19?'light':'dark'));}
  theme();every(theme,60000);on('visibilitychange',theme);winOn('storage',theme);
  var calm=matchMedia('(prefers-reduced-motion: reduce)');
  function smooth(run){if(document.startViewTransition&&!calm.matches)return document.startViewTransition(run).updateCallbackDone;run();return Promise.resolve();}
  function dialog(){return document.getElementById('palette');}
  on('click',function(e){
    if(e.target.closest('#theme')){
      var dark=root.getAttribute('data-theme')==='dark';
      var next=dark?'light':'dark';smooth(function(){root.setAttribute('data-theme',next);});try{localStorage.setItem(key,next);}catch(x){}
    }
    if(e.target.closest('#palette-open-small')&&dialog())dialog().showModal();
    if(e.target===dialog())dialog().close();
  });
  on('keydown',function(e){if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&dialog()){e.preventDefault();if(!dialog().open)dialog().showModal();}});
  function mark(){document.querySelectorAll('.tabbar a').forEach(function(a){var here=a.getAttribute('href')===location.pathname;if(here)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});
    /* My life holds every page that is not in the bar itself. */
    var life=document.getElementById('palette-open-small'),at=location.pathname;if(life){if(/^\/pages\//.test(at)&&at!=='/pages/today')life.setAttribute('aria-current','page');else life.removeAttribute('aria-current');}}
  mark();
  /* What a page's own script adds to the document or window ends with that page. */
  var life=new AbortController(),timers=[];
  function scoped(add){return function(type,run,opt){opt=typeof opt==='object'&&opt?Object.assign({},opt):{capture:!!opt};if(!opt.signal)opt.signal=life.signal;return add(type,run,opt);};}
  document.addEventListener=scoped(on);window.addEventListener=scoped(winOn);
  window.setInterval=function(){var id=every.apply(null,arguments);timers.push(id);return id;};
  function own(url){return url.origin===location.origin&&!/^\/(thumb|photos\/image|documents\/(picture|open)|mail\/file|static)/.test(url.pathname);}
  var turn=0,ready={};
  function get(url){var hit=ready[url];delete ready[url];if(hit&&Date.now()-hit.at<8000)return hit.page;return ask(url);}
  function ask(url,opt){return fetch(url,Object.assign({credentials:'same-origin',cache:'no-store'},opt||{})).then(function(r){
    if((r.headers.get('content-type')||'').indexOf('text/html')<0)throw new Error('not a page');
    return r.text().then(function(text){return {url:r.url,doc:new DOMParser().parseFromString(text,'text/html')};});});}
  function put(page){
    var next=page.doc.querySelector('.app'),now=document.querySelector('.app');if(!next||!now)throw new Error('no frame');
    var kept=Array.prototype.map.call(document.querySelectorAll('.fold[open]>summary'),function(s){return s.firstChild.textContent;}),same=page.doc.title===document.title,changing=same&&document.getElementById('main').classList.contains('changing');
    winDispatch();life.abort();life=new AbortController();timers.forEach(clearInterval);timers=[];
    var style=page.doc.querySelector('head style'),old=document.querySelector('head style');if(style&&old&&style.textContent!==old.textContent)old.textContent=style.textContent;
    document.title=page.doc.title;
    now.dataset.section=next.dataset.section;
    now.querySelector('#main').replaceWith(next.querySelector('#main'));
    document.querySelectorAll('.side a.navlink').forEach(function(a){var twin=next.querySelector('.side a.navlink[href="'+a.getAttribute('href')+'"]');if(twin&&twin.hasAttribute('aria-current'))a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});
    tidy(same?kept:[]);only(changing||/[?&]view=records\b/.test(page.url||''));
    if(dialog()&&dialog().open)dialog().close();
    var tail=Array.prototype.filter.call(page.doc.querySelectorAll('script'),function(s){return !s.hasAttribute('data-frame')&&!s.closest('#main');});
    document.querySelectorAll('#main script').forEach(run);tail.forEach(run);
  }
  function winDispatch(){window.dispatchEvent(new Event('pagehide'));}
  function run(old){var s=document.createElement('script');s.nonce=nonce;if(old.src)s.src=old.getAttribute('src');else s.textContent='{'+old.textContent+'\n}';if(old.isConnected&&old.ownerDocument===document)old.replaceWith(s);else{document.body.appendChild(s);s.remove();}}
  function go(url,opt,keep){
    var mine=++turn;root.classList.add('going');
    return (opt?ask(url,opt):get(url)).then(function(page){
      if(mine!==turn)return;
      if(!page.doc.querySelector('#main'))throw new Error('no frame');
      return smooth(function(){
        if(keep!=='back'){if(page.url===location.href)history.replaceState({},'',page.url);else history.pushState({},'',page.url);}
        var top=window.scrollY;put(page);mark();if(keep==='stay')window.scrollTo(0,top);else window.scrollTo(0,0);
        if(keep==='stay'){var p=document.querySelector('.page');if(p)p.classList.add('settled');}
      });
    }).then(function(){root.classList.remove('going');});
  }
  window.atlasGo=go;window.atlasTheme=theme;
  on('click',function(e){
    if(e.defaultPrevented||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
    var a=e.target.closest('a[href]');if(!a||a.target||a.hasAttribute('download')||a.hasAttribute('data-shot'))return;
    var url=new URL(a.href);if(!own(url)||(url.hash&&url.pathname===location.pathname&&url.search===location.search))return;
    e.preventDefault();
    /* The click shows at once. A page that is slow to come is then loaded the ordinary way, so a button never looks dead. */
    if(a.matches('.side a.navlink,.tabbar a')){document.querySelectorAll('.side a.navlink,.tabbar a').forEach(function(x){x.removeAttribute('aria-current');});a.setAttribute('aria-current','page');}
    var slow=setTimeout(function(){turn++;location.href=url.href;},2500);
    go(url.href).then(function(){clearTimeout(slow);},function(){clearTimeout(slow);location.href=url.href;});
  });
  on('pointerover',function(e){var a=e.target.closest&&e.target.closest('.side a.navlink,.tabbar a');if(!a||ready[a.href]||a.hasAttribute('aria-current'))return;var page=ask(a.href);page.catch(function(){});ready[a.href]={at:Date.now(),page:page};});
  on('submit',function(e){
    var f=e.target,act=f.getAttribute('action');if(e.defaultPrevented||act==='/chat'||f.method==='dialog'||f.enctype==='multipart/form-data'||f.querySelector('input[type=file]')||f.target)return;
    var url=new URL(act||location.href,location.href);if(!own(url))return;
    e.preventDefault();var data=new FormData(f),by=e.submitter;if(by&&by.name&&!data.has(by.name))data.append(by.name,by.value);
    if(by)by.setAttribute('aria-busy','true');var body=new URLSearchParams(data);
    if(f.method==='get'){url.search=body;go(url.href).catch(function(){location.href=url.href;});}
    else go(url.href,{method:'POST',body:body},'stay').catch(function(){location.reload();});
  });
  on('change',function(e){
    var i=e.target;if(!i.matches||!i.matches('input[type=file][data-send]')||!i.files.length)return;
    fetch('/upload?name='+encodeURIComponent(i.files[0].name),{method:'POST',body:i.files[0]}).then(function(){return go(location.href,{},'stay');});
  });
  /* A page reads as a page, not as a form: whatever can be filled in waits behind its own name and opens on a tap. A page with one thing to fill
     in keeps it open, and so does one that has something to say. Without script everything is simply open. */
  function fields(f){return f.querySelectorAll('input:not([type=hidden]):not([type=submit]),select,textarea').length;}
  function tidy(kept){
    var main=document.getElementById('main');if(!main||main.querySelector('.home,.page:not(.alone),.settings'))return;
    var forms=Array.prototype.filter.call(main.querySelectorAll('form'),fields);if(forms.length<2)return;
    function fold(name,parts,host,before){
      var d=document.createElement('details'),s=document.createElement('summary');d.className='fold';s.textContent=name;d.appendChild(s);
      host.insertBefore(d,before);parts.forEach(function(p){d.appendChild(p);});if(kept.indexOf(name)>=0||d.querySelector('details[open]'))d.open=true;return d;
    }
    /* A long page of the same few controls under each heading: one tile for each heading. */
    var tops=main.querySelectorAll('h2');
    if(main.innerText.split(/\s+/).length>300)Array.prototype.forEach.call(tops,function(h){
      if(h.closest('.card,article,.fold,.folded'))return;var parts=[],n=h.nextSibling,has=false;
      while(n&&n.nodeName!=='H2'&&n.nodeName!=='H1'){if(n.querySelector){if(n.querySelector('h2'))break;if(n.querySelector('table,svg,figure'))return;if(n.matches('form')||n.querySelector('form'))has=true;}parts.push(n);n=n.nextSibling;}
      if(has)fold(h.textContent.trim(),parts,h.parentNode,h),h.remove();
    });
    if(!/[?&]open=/.test(location.search))Array.prototype.forEach.call(main.querySelectorAll('details[open]:not(.fold)'),function(d){if(d.querySelector('form')&&!d.querySelector('[role=alert]'))d.open=false;});
    forms.forEach(function(f){
      if(f.closest('.fold'))return;
      var box=f.closest('.card,section,article'),heads=box&&box!==main?box.querySelectorAll('h2,h3'):[];
      if(box&&box.querySelector('[role=alert]'))return;
      if(heads.length===1&&!box.querySelector('table,svg,figure,ol,progress')){
        var chip=box.querySelector('.pill,.status,.badge,[data-state]'),d=fold(heads[0].textContent.trim(),Array.prototype.slice.call(box.childNodes),box,null);
        heads[0].hidden=true;box.classList.add('folded');if(chip&&chip.closest('.fold')){chip=chip.cloneNode(true);d.firstChild.appendChild(chip);}
        return;
      }
      if(f.closest('details'))return;
      var up=f.previousElementSibling,parts=[f];
      while(up&&up.tagName==='P'){parts.unshift(up);up=up.previousElementSibling;}
      var named=up&&/^H[2-4]$/.test(up.tagName),send=f.querySelector('button:not([type=button]),input[type=submit]');
      if(!named)parts=[f];
      var name=named?up.textContent.trim():((send&&(send.textContent||send.value))||'Change').trim();
      fold(name,parts,f.parentNode,parts[0]);if(named)up.remove();
    });
  }
  /* "Add or change": only what can be done, never the pictures and figures the page itself shows. */
  function only(on){
    var main=document.getElementById('main');if(!main||!on)return;main.classList.add('changing');
    var does='form,details:has(form)';
    (function trim(host){Array.prototype.slice.call(host.children).forEach(function(n){
      if(n.matches('h1,script,style,[role=alert],[role=status],.back')||n.matches('form,details:has(form)'))return;
      if(!n.querySelector(does))n.hidden=true;else if(n.matches('details'))return;else if(!n.matches('.folded'))trim(n);
    });})(main);
    var h=main.querySelector('h1');if(h&&!main.querySelector('.back')){var a=document.createElement('a'),to=NEW['/'+main.closest('.app').dataset.section];if(to){a.className='back';a.href=to;a.textContent='‹ '+h.textContent.trim();h.textContent='Add or change';h.before(a);}}
  }
  var NEW={'/today':'/pages/today','/finance':'/pages/money','/health':'/pages/health','/travel':'/pages/travel','/house':'/pages/energy'};
  tidy([]);only(/[?&]view=records\b/.test(location.search));
  winOn('popstate',function(){go(location.href,null,'back').catch(function(){location.reload();});});
  /* Live: ask again while the page is open and in view; draw only what changed. */
  var since=Date.now();
  every(function(){
    var page=document.querySelector('.page[data-live]');if(!page||document.hidden||document.querySelector('dialog[open]')||Date.now()-since<(page.dataset.fresh?page.dataset.live*1000:4000))return;page.dataset.fresh='1';
    since=Date.now();var mine=turn;
    ask(location.href).then(function(got){
      var next=got.doc.querySelector('.page'),now=document.querySelector('.page');if(mine!==turn||!next||!now)return;
      if(next.innerHTML===(now.__sent||now.innerHTML))return;
      smooth(function(){var sent=next.innerHTML;put(got);var fresh=document.querySelector('.page');fresh.__sent=sent;fresh.classList.add('settled');});
    }).catch(function(){});
  },1000);
  var first=document.querySelector('.page');if(first)first.__sent=first.innerHTML;
})();
"""
