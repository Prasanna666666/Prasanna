"""The one stylesheet for every Atlas website page. Each section has its own colour (set by the shell's data-section attribute), a serif
display face for headings, a faint grid behind the page and light and dark themes. It is inserted into each page's <style> element and
loads nothing from outside the page. Colours are hex, so the contrast check can read them; text pairs are at least 4.5:1.
"""

# section -> (light accent, dark accent). Text on the accent is the theme's accent-ink.
SECTION_ACCENTS = {
    "home": ("#3f4fd6", "#8f9bff"),
    "search": ("#0f766e", "#5eead4"),
    "photos": ("#be185d", "#f9a8d4"),
    "mail": ("#0369a1", "#7dd3fc"),
    "health": ("#15803d", "#86efac"),
    "finance": ("#a16207", "#fcd34d"),
    "travel": ("#7c3aed", "#c4b5fd"),
}


def _mix(hex_color: str, base: str, share: float) -> str:
    """A plain hex tint: `share` of the accent over the surface. Plain hex, not color-mix(), so every reader can parse it."""
    a = [int(hex_color[i : i + 2], 16) for i in (1, 3, 5)]
    b = [int(base[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * share + y * (1 - share)):02x}" for x, y in zip(a, b, strict=True))


LIGHT_SURFACE, DARK_SURFACE = "#fffdf8", "#161a21"


def _section_rules() -> str:
    light, dark = [], []
    for name, (lt, dk) in SECTION_ACCENTS.items():
        soft_l, soft_d = _mix(lt, LIGHT_SURFACE, 0.12), _mix(dk, DARK_SURFACE, 0.18)
        light.append(f".app[data-section={name}]{{--accent:{lt};--accent-soft:{soft_l};--glow:{lt}22}}")
        dark.append(f":root[data-theme=dark] .app[data-section={name}]{{--accent:{dk};--accent-soft:{soft_d};--glow:{dk}2a}}")
    return (
        "\n".join(light)
        + "\n@media (prefers-color-scheme:dark){\n"
        + "\n".join(
            f":root:not([data-theme=light]) .app[data-section={n}]{{--accent:{d[1]};--accent-soft:{_mix(d[1], DARK_SURFACE, 0.18)};--glow:{d[1]}2a}}"
            for n, d in SECTION_ACCENTS.items()
        )
        + "\n}\n"
        + "\n".join(dark)
    )


BASE = """
@font-face{font-family:"Atlas Inter";src:url(/static/fonts/inter-latin-wght.woff2) format("woff2");font-weight:100 900;font-style:normal;font-display:swap}
@font-face{font-family:"Atlas Fraunces";src:url(/static/fonts/fraunces-latin-wght.woff2) format("woff2");font-weight:100 900;font-style:normal;font-display:swap}
@layer base,layout,components,utilities;
@layer base{
:root{
  --paper:#f4efe6;--bg:#f4efe6;--surface:#fffdf8;--surface-2:#f0eadf;--ink:#1b1a17;--muted:#5e5a50;--line:#ddd4c4;
  --accent:#3f4fd6;--accent-ink:#ffffff;--accent-soft:#e9ebff;--glow:#3f4fd622;--ok:#1f7a4d;--warn:#8a5a00;--danger:#b42318;
  --mark:#fde68a;--mark-ink:#1b1a17;--focus:#3f4fd6;
  --serif:"Atlas Fraunces",ui-serif,"Iowan Old Style","Palatino Linotype",Georgia,serif;--sans:"Atlas Inter",ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  --radius:18px;--radius-s:12px;--shadow:0 1px 2px rgba(27,26,23,.05),0 14px 34px -16px rgba(27,26,23,.22);--glass:rgba(255,253,248,.82);color-scheme:light;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --bg:#0e1014;--surface:#161a21;--surface-2:#1c2129;--ink:#f1efe9;--muted:#a5aab6;--line:#2b313c;
  --accent-ink:#0e1014;--ok:#5fd39a;--warn:#f0c060;--danger:#ff8a80;--mark:#5a4a12;--mark-ink:#f5f0dc;--focus:#8f9bff;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 18px 40px -18px rgba(0,0,0,.7);--glass:rgba(22,26,33,.84);color-scheme:dark;}}
:root[data-theme="dark"]{
  --bg:#0e1014;--surface:#161a21;--surface-2:#1c2129;--ink:#f1efe9;--muted:#a5aab6;--line:#2b313c;
  --accent-ink:#0e1014;--ok:#5fd39a;--warn:#f0c060;--danger:#ff8a80;--mark:#5a4a12;--mark-ink:#f5f0dc;--focus:#8f9bff;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 18px 40px -18px rgba(0,0,0,.7);--glass:rgba(22,26,33,.84);color-scheme:dark;}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-behavior:smooth}
body{margin:0;min-height:100dvh;color:var(--ink);font:16px/1.6 var(--sans);-webkit-font-smoothing:antialiased;
  background-color:var(--bg);
  background-image:radial-gradient(circle at 1px 1px,color-mix(in srgb,var(--ink) 9%,transparent) 1px,transparent 0);background-size:22px 22px}
h1,h2,.lead{text-wrap:balance}
p{text-wrap:pretty}
html{accent-color:var(--accent)}
h1{font-family:var(--serif);font-size:clamp(2rem,4.4vw,3.1rem);letter-spacing:-.02em;line-height:1.08;margin:.1rem 0 .5rem;font-weight:600}
h2{font-family:var(--serif);font-size:1.35rem;letter-spacing:-.01em;margin:2.2rem 0 .8rem;font-weight:600}
p{margin:.55rem 0;max-width:68ch}
small,figcaption{color:var(--muted)}
em{color:var(--muted);font-style:normal}
a{color:var(--accent);text-decoration:none;font-weight:600}
a:hover{text-decoration:underline;text-underline-offset:4px}
kbd{font:600 .72rem ui-monospace,SFMono-Regular,Menlo,monospace;border:1px solid var(--line);border-bottom-width:2px;border-radius:6px;padding:.05rem .35rem;color:var(--muted);background:var(--surface)}
ul{padding:0;margin:0;list-style:none}
li{margin:.55rem 0}
}
@layer layout{
.app{display:grid;grid-template-columns:260px minmax(0,1fr);min-height:100dvh;position:relative;isolation:isolate}
.app::before{content:"";position:fixed;inset:-20vmax auto auto 40vw;width:70vmax;height:70vmax;background:radial-gradient(closest-side,var(--glow),transparent);pointer-events:none;z-index:-1;filter:blur(24px)}
.side{position:sticky;top:0;height:100dvh;display:flex;flex-direction:column;gap:18px;padding:24px 16px;border-right:1px solid var(--line);background:var(--glass);backdrop-filter:blur(16px) saturate(1.5);-webkit-backdrop-filter:blur(16px) saturate(1.5)}
.brand{display:flex;align-items:center;gap:12px;font-family:var(--serif);font-weight:600;font-size:1.25rem;color:var(--ink);padding:4px 8px;letter-spacing:-.01em}
.brand:hover{text-decoration:none}
.mark{display:grid;place-items:center;width:36px;height:36px;border-radius:11px;background:var(--accent);color:var(--accent-ink);font-family:var(--serif);font-weight:700;font-size:1.1rem;box-shadow:0 6px 16px -6px var(--accent)}
.rail{display:flex;flex-direction:column;gap:3px}
.navlink{position:relative;display:flex;align-items:center;gap:12px;padding:10px 12px 10px 14px;border-radius:var(--radius-s);color:var(--ink);font-weight:550;transition:background .18s ease,color .18s ease}
.navlink::before{content:"";position:absolute;left:0;top:10px;bottom:10px;width:3px;border-radius:3px;background:transparent}
.navlink svg,.tabbar svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex:none}
.navlink:hover{background:var(--surface-2);text-decoration:none}
.navlink[aria-current="page"]{background:var(--accent-soft);color:var(--ink);font-weight:650}
.navlink[aria-current="page"] svg{color:var(--accent)}
.navlink[aria-current="page"]::before{background:var(--accent)}
.side-foot{margin-top:auto;display:grid;gap:8px}
.side-foot .local{font-size:.8rem;color:var(--muted);margin:.4rem 0 0;padding:0 4px}
.content{container-type:inline-size;min-width:0;padding:34px clamp(20px,4.5vw,56px) 104px;max-width:1120px;width:100%}
.content[data-eyebrow]::before{content:attr(data-eyebrow);display:inline-flex;align-items:center;gap:8px;font-size:.74rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--accent);margin-bottom:6px}
.content[data-eyebrow]::after{content:"";display:block;width:56px;height:3px;border-radius:3px;background:var(--accent);margin:0 0 18px}
.tabbar{display:none}
dialog#palette{border:1px solid var(--line);border-radius:22px;background:var(--surface);color:var(--ink);box-shadow:var(--shadow);width:min(500px,calc(100vw - 32px));padding:0;margin-top:12vh}
dialog#palette::backdrop{background:rgba(14,16,20,.5);backdrop-filter:blur(6px)}
}
@layer components{
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:20px;position:relative;overflow:hidden}
.card::before{content:"";position:absolute;left:0;right:0;top:0;height:3px;background:var(--accent)}
.lead{font-size:1.08rem;color:var(--muted);max-width:60ch}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:22px 0}
.stat{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:18px;box-shadow:var(--shadow);position:relative;overflow:hidden}
.stat::after{content:"";position:absolute;right:-30px;top:-30px;width:90px;height:90px;border-radius:50%;background:var(--glow);filter:blur(6px)}
.stat b{display:block;font-family:var(--serif);font-size:2rem;letter-spacing:-.02em;font-weight:600;line-height:1.1}
.stat span{color:var(--muted);font-size:.9rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:14px;margin:12px 0}
.tile{display:flex;flex-direction:column;gap:12px;padding:20px;border-radius:var(--radius);background:var(--surface);border:1px solid var(--line);box-shadow:var(--shadow);color:var(--ink);transition:transform .22s ease,border-color .22s ease,box-shadow .22s ease;position:relative;overflow:hidden}
.tile:hover{transform:translateY(-3px);border-color:var(--accent);text-decoration:none;box-shadow:0 22px 40px -22px var(--glow)}
.tile .ic{width:44px;height:44px;border-radius:14px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent)}
.tile .ic svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.tile strong{font-family:var(--serif);font-weight:600;font-size:1.12rem}
.tile small{color:var(--muted)}
.pill-row{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}
.pill-row a,ul.pills a{display:inline-flex;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;font-size:.92rem}
.pill-row a:hover,ul.pills a:hover{border-color:var(--accent);text-decoration:none}
ul:has(>li>a){display:flex;flex-wrap:wrap;gap:8px}
ul:has(>li>a)>li{margin:0}
ul:has(>li>a)>li>a{display:inline-flex;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;font-size:.92rem}
ul:has(>li>a)>li>a:hover{border-color:var(--accent);text-decoration:none}
.result{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;margin:12px 0;box-shadow:var(--shadow);border-left:4px solid var(--accent)}
.result .where{font-size:.82rem;color:var(--muted);margin-bottom:4px;font-weight:600;letter-spacing:.02em}
.result p{margin:0}
.empty{display:flex;flex-direction:column;align-items:center;text-align:center;gap:8px;border:1px dashed color-mix(in srgb,var(--accent) 40%,var(--line));border-radius:var(--radius);padding:36px 24px;color:var(--muted);background:var(--surface)}
.content>.empty{min-height:min(62vh,560px);display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}
.empty strong{color:var(--ink);font-family:var(--serif);font-size:1.25rem;font-weight:600}
.empty p{margin:0;max-width:44ch}
.empty .ic{width:60px;height:60px;border-radius:20px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent);margin-bottom:8px}
.empty .ic svg{width:28px;height:28px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
a.btn{display:inline-flex;align-items:center;margin-top:12px;padding:11px 18px;border-radius:var(--radius-s);background:var(--accent);color:var(--accent-ink);font-weight:650;text-decoration:none;box-shadow:0 10px 22px -12px var(--accent)}
a.btn:hover{filter:brightness(1.07);text-decoration:none}
.list{display:grid;gap:10px;margin:12px 0}
.list>li{margin:0}
form{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:14px 0}
input,select,textarea{font:inherit;color:var(--ink);background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-s);padding:11px 14px;min-height:46px;max-width:100%}
input[type=search]{flex:1 1 300px;min-width:0;font-size:1.02rem}
input[type=file]{min-height:auto;padding:9px}
/* PRD-Q06: narrow screens. A form's rows may shrink, and a long unbroken value wraps instead of pushing the page sideways. */
form>*,fieldset,label{min-width:0;max-width:100%}
p,li,dd,dt,h1,h2,h3,q,label,code,pre{overflow-wrap:anywhere}
pre{white-space:pre-wrap}
input[type=date]:focus-within,input[type=datetime-local]:focus-within{outline:3px solid var(--focus);outline-offset:3px}
textarea{width:100%;min-height:8rem}
button,.btn{font:inherit;font-weight:650;color:var(--accent-ink);background:var(--accent);border:0;border-radius:var(--radius-s);padding:11px 20px;min-height:46px;cursor:pointer;box-shadow:0 10px 22px -12px var(--accent);transition:transform .15s ease,filter .15s ease}
button:hover{filter:brightness(1.07)}
button:active{transform:translateY(1px)}
button.ghost{background:var(--surface);color:var(--ink);border:1px solid var(--line);box-shadow:none;text-align:left;display:flex;justify-content:space-between;align-items:center;gap:8px}
button.ghost:hover{border-color:var(--accent)}
input:focus-visible,select:focus-visible,textarea:focus-visible,button:focus-visible,a:focus-visible,.navlink:focus-visible,.tile:focus-visible{outline:3px solid var(--focus);outline-offset:3px}
fieldset{border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;margin:16px 0;background:var(--surface)}
legend{padding:0 6px;color:var(--muted);font-size:.9rem}
table{border-collapse:separate;border-spacing:0;width:100%;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;display:block;overflow-x:auto;box-shadow:var(--shadow)}
th,td{text-align:left;padding:12px 15px;border-bottom:1px solid var(--line);font-size:.95rem;white-space:nowrap}
th{color:var(--muted);font-weight:650;font-size:.74rem;text-transform:uppercase;letter-spacing:.08em;background:var(--surface-2)}
tr:last-child td{border-bottom:0}
mark{background:var(--mark);color:var(--mark-ink);padding:0 .2em;border-radius:5px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}
figure{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-s);overflow:hidden;transition:transform .22s ease,box-shadow .22s ease}
figure:hover{transform:translateY(-3px);box-shadow:0 18px 30px -18px var(--glow)}
figcaption{font-size:.78rem;padding:8px 10px;word-break:break-all}
img{width:100%;height:auto;display:block;object-fit:cover;aspect-ratio:1/1}
.pal-head{display:grid;gap:8px;padding:18px 18px 8px;margin:0}
.pal-head h2{margin:0;font-family:var(--sans);font-size:.76rem;text-transform:uppercase;letter-spacing:.12em;color:var(--muted)}
.pal-list{padding:6px 10px 10px;max-height:50vh;overflow:auto;display:block}
.pal-list li{margin:0}
dialog#palette ul.pal-list{display:block}
dialog#palette .pal-list>li>a{display:block;padding:11px 13px;border:0;border-radius:var(--radius-s);background:transparent;box-shadow:none;font-weight:550;color:var(--ink)}
.pal-list a:hover,.pal-list a:focus-visible{background:var(--accent-soft);color:var(--accent);text-decoration:none;outline:none}
.pal-hint{margin:0;padding:11px 18px 15px;font-size:.8rem;color:var(--muted);border-top:1px solid var(--line)}
}
@layer utilities{
@container (max-width:560px){.tiles{grid-template-columns:1fr}.stats{grid-template-columns:1fr 1fr}}
.muted{color:var(--muted)}
.hidden{display:none!important}
@media (max-width:820px){
  .app{grid-template-columns:1fr}
  .app::before{display:none}
  .side{display:none}
  .content{padding:22px 18px 112px}
  .tabbar{display:flex;position:fixed;left:12px;right:12px;bottom:12px;z-index:10;justify-content:space-around;gap:4px;padding:8px;border:1px solid var(--line);border-radius:24px;background:var(--glass);backdrop-filter:blur(18px) saturate(1.5);-webkit-backdrop-filter:blur(18px) saturate(1.5);box-shadow:var(--shadow)}
  .tabbar a{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:.7rem;color:var(--muted);padding:6px 8px;border-radius:16px;min-width:56px;text-decoration:none;font-weight:650}
  .tabbar a:hover{color:var(--ink)}
  .tabbar button{display:flex;flex-direction:column;align-items:center;gap:3px;font:inherit;font-size:.7rem;color:var(--muted);padding:6px 8px;border:0;border-radius:16px;min-width:56px;min-height:0;background:none;box-shadow:none;font-weight:650;cursor:pointer}
  .tabbar button:hover{color:var(--ink)}
  .tabbar a[aria-current="page"]{color:var(--accent);background:var(--accent-soft)}
  input[type=search]{flex-basis:100%}
  button{flex:1 1 auto}
  .tabbar a,.tabbar button{flex:1 1 0;min-width:0;padding:6px 2px}
  th,td{padding:9px 10px}
}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
}
@view-transition{navigation:auto}
::view-transition-old(root),::view-transition-new(root){animation-duration:.24s}
@media (prefers-reduced-motion:reduce){::view-transition-old(*),::view-transition-new(*),::view-transition-group(*){animation:none!important}}
"""

CSS = BASE + _section_rules() + "\n"
