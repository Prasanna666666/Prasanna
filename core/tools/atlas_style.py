"""The one stylesheet for every Atlas website page: the shared colour tokens for light and dark themes, and one hue for each part of
life. It is inserted into each page's <style> element and loads nothing from outside the page. Colours are hex, so the contrast check
can read them; text pairs are at least 4.5:1.

The look comes from maps: every part of life is its own territory with its own colour, and contour lines run behind each page's title.
"""

from html import escape

# section -> (light accent, light soft fill, dark accent, dark soft fill). `open_shell` names the section on .app; every page then
# takes its colour from --accent. Home, Today, Activity and Settings keep the Atlas brand teal, which is the default.
TERRITORIES = {
    "photos": ("#a12d6d", "#f8e6f0", "#f3a3cb", "#43263a"),
    "search": ("#5546b8", "#eae8fa", "#beb5ff", "#302c50"),
    "health": ("#b3313f", "#fbe7e8", "#ffa3a5", "#472a2d"),
    "travel": ("#3d6a17", "#e8f1dc", "#b5da8b", "#2c3b20"),
    "finance": ("#1f5fae", "#e3edf9", "#9cc4f7", "#22354d"),
    "house": ("#85580a", "#f8eed8", "#ecc66b", "#41351a"),
    "mail": ("#5546b8", "#eae8fa", "#beb5ff", "#302c50"),
}


def _territories() -> str:
    def rule(scope: str, name: str, accent: str, soft: str) -> str:
        return f"{scope}.app[data-section={name}]{{--accent:{accent};--accent-soft:{soft};--focus:{accent}}}"

    light = "".join(rule("", name, row[0], row[1]) for name, row in TERRITORIES.items())
    system = "".join(rule(':root:not([data-theme="light"]) ', name, row[2], row[3]) for name, row in TERRITORIES.items())
    chosen = "".join(rule(':root[data-theme="dark"] ', name, row[2], row[3]) for name, row in TERRITORIES.items())

    def rail(scope: str, tone: int) -> str:
        return "".join(
            f'{scope}:is(.navlink,.life)[href="{path}"]{{--hue:{TERRITORIES[name][tone]};--hue-soft:{TERRITORIES[name][tone + 1]}}}'
            for name, path in RAIL_PATHS.items()
        )

    dark, picked = ':root:not([data-theme="light"]) ', ':root[data-theme="dark"] '  # named first: Python 3.11 allows no reused quote in an f-string
    return f"@layer territories{{{light}{rail('', 0)}@media (prefers-color-scheme:dark){{{system}{rail(dark, 2)}}}{chosen}{rail(picked, 2)}}}"


RAIL_PATHS = {
    "photos": "/pages/photos",
    "search": "/pages/documents",
    "health": "/pages/health",
    "travel": "/pages/travel",
    "finance": "/pages/money",
    "house": "/pages/energy",
}

BASE = """
@font-face{font-family:"Atlas Inter";src:url(/static/fonts/inter-latin-wght.woff2) format("woff2");font-weight:100 900;font-style:normal;font-display:swap}
@font-face{font-family:"Atlas Fraunces";src:url(/static/fonts/fraunces-latin-wght.woff2) format("woff2");font-weight:100 900;font-style:normal;font-display:swap}
@layer base,layout,territories,components,utilities,pages;
@layer base{
:root{
  --paper:#f4f6f3;--bg:#f4f6f3;--surface:#ffffff;--surface-2:#eceee9;--ink:#172322;--muted:#52605d;--line:#dbe0db;
  --field-line:#6b7672;--accent:#14675c;--accent-ink:#ffffff;--accent-soft:#e2eeea;--brand:#14675c;--brand-bg:#f5f6f0;--ok:#1f6b45;--warn:#7a5000;--danger:#b42318;
  --mark:#fde68a;--mark-ink:#172322;--focus:#14675c;
  --serif:var(--sans);--sans:-apple-system,BlinkMacSystemFont,"SF Pro Text","Atlas Inter",ui-sans-serif,system-ui,"Segoe UI",Roboto,sans-serif;
  --rail:#0f2b27;--lead:#0f2b27;--rail-2:#1b3d37;--rail-ink:#e9f2ee;--rail-muted:#a5bdb6;--rail-line:#2a4d46;
  --radius:24px;--radius-s:14px;--shadow:0 1px 2px rgba(23,35,34,.05),0 8px 24px -16px rgba(23,35,34,.18);
  --lift:0 1px 1px rgba(23,35,34,.04),0 10px 30px -14px rgba(23,35,34,.16);--lift-2:0 2px 4px rgba(23,35,34,.05),0 26px 50px -22px rgba(23,35,34,.34);color-scheme:light;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --bg:#121716;--surface:#1e2523;--surface-2:#252e2b;--ink:#f3f4ef;--muted:#aab6b2;--line:#323c39;--field-line:#8a9692;
  --accent:#8ad5c2;--accent-ink:#10201c;--accent-soft:#243d37;--brand:#a2d8c8;--brand-bg:#172725;--ok:#6fd8a2;--warn:#f0c060;--danger:#ff9a91;--mark:#5a4a12;--mark-ink:#f5f0dc;--focus:#8ad5c2;
  --rail:#0c1211;--lead:#1a3a34;--rail-2:#1d2926;--rail-line:#28332f;--shadow:0 1px 2px rgba(0,0,0,.4);--lift:0 0 0 1px rgba(255,255,255,.05),0 10px 30px -14px rgba(0,0,0,.6);--lift-2:0 0 0 1px rgba(255,255,255,.08),0 26px 50px -20px rgba(0,0,0,.8);color-scheme:dark;}}
:root[data-theme="dark"]{
  --bg:#121716;--surface:#1e2523;--surface-2:#252e2b;--ink:#f3f4ef;--muted:#aab6b2;--line:#323c39;--field-line:#8a9692;
  --accent:#8ad5c2;--accent-ink:#10201c;--accent-soft:#243d37;--brand:#a2d8c8;--brand-bg:#172725;--ok:#6fd8a2;--warn:#f0c060;--danger:#ff9a91;--mark:#5a4a12;--mark-ink:#f5f0dc;--focus:#8ad5c2;
  --rail:#0c1211;--lead:#1a3a34;--rail-2:#1d2926;--rail-line:#28332f;--shadow:0 1px 2px rgba(0,0,0,.4);--lift:0 0 0 1px rgba(255,255,255,.05),0 10px 30px -14px rgba(0,0,0,.6);--lift-2:0 0 0 1px rgba(255,255,255,.08),0 26px 50px -20px rgba(0,0,0,.8);color-scheme:dark;}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-behavior:smooth}
body{margin:0;min-height:100dvh;color:var(--ink);font:16px/1.6 var(--sans);-webkit-font-smoothing:antialiased;
  background-color:var(--bg)}
h1,h2,.lead{text-wrap:balance}
p{text-wrap:pretty}
html{accent-color:var(--accent)}@media (min-width:821px){html{scrollbar-gutter:stable}}
h1{font-family:var(--serif);font-size:clamp(2.2rem,5vw,3.2rem);letter-spacing:-.045em;line-height:1;margin:0 0 .6rem;font-weight:700}
h2{font-family:var(--serif);font-size:1.3rem;letter-spacing:-.02em;margin:2.4rem 0 .8rem;font-weight:650}
h3{font-size:1.02rem;letter-spacing:-.01em;margin:1.6rem 0 .5rem}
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
.app{display:grid;grid-template-columns:236px minmax(0,1fr);min-height:100dvh;position:relative;isolation:isolate}
.side{position:sticky;top:0;height:100dvh;display:flex;flex-direction:column;gap:22px;padding:26px 14px 20px;color:var(--ink);view-transition-name:side}
.brand{display:flex;align-items:center;gap:10px;font-weight:750;font-size:1.35rem;color:var(--ink);padding:0 10px;letter-spacing:-.045em}
.brand:hover{text-decoration:none}
.mark{display:grid;place-items:center;width:36px;height:36px;border-radius:12px;background:var(--rail);color:#a2d8c8;flex:none}
.mark svg{width:24px;height:24px;fill:currentColor}
.page-head{display:flex;align-items:center;gap:12px}
.page-head h1{margin:0;font-size:1.5rem}
.rail{display:flex;flex-direction:column;gap:2px;overflow-y:auto;min-height:0}
.rail [role=group],.rail-top{display:flex;flex-direction:column;gap:2px}
.going::after{content:'';position:fixed;top:0;left:0;height:3px;width:100%;background:var(--accent);transform-origin:left;animation:going 2.5s ease-out forwards;z-index:99}@keyframes going{from{transform:scaleX(.05)}to{transform:scaleX(.95)}}
.fill{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px;margin-top:24px}.fill form{margin:0;display:grid}.fill .tile{display:grid;gap:10px;align-content:center;width:100%;min-height:128px;padding:22px 24px;border:0;border-radius:26px;background:var(--surface);box-shadow:var(--lift);color:var(--ink);font:inherit;text-align:left;text-decoration:none}.fill .tile small{color:var(--muted);font-weight:600}.fill .tile strong{font-size:1.15rem;line-height:1.35}.fill .tile progress{width:100%}.fill a.tile:hover,.fill button.tile:hover{transform:translateY(-2px);text-decoration:none}
.navlink{--hue:var(--brand);--hue-soft:var(--surface-2);display:flex;align-items:center;gap:12px;min-height:44px;padding:0 12px;border-radius:15px;color:var(--muted);font-size:.97rem;font-weight:600;transition:background .2s ease,color .2s ease,transform .2s ease}
.navlink svg,.tabbar svg,.life svg{width:21px;height:21px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.navlink svg{color:var(--hue)}
.navlink:hover{background:color-mix(in srgb,var(--hue-soft) 60%,transparent);color:var(--ink);text-decoration:none}
.navlink:active{transform:scale(.98)}
.navlink[aria-current="page"]{background:var(--surface);color:var(--ink);box-shadow:var(--lift)}
.side-foot{margin-top:auto;display:grid;gap:2px}

.rail-head{margin:18px 0 6px;padding:0 12px;font-size:.8rem;font-weight:600;color:var(--muted)}
.visually-hidden{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.content{container-type:inline-size;min-width:0;width:100%;padding:42px max(clamp(20px,3.4vw,48px),calc((100% - 1180px)/2)) 90px;outline:none;view-transition-name:main}
.content>h1,.content>:is(.content-head,.top) h1,.content>.page>.top{display:flex;align-items:center;min-height:52px;margin:0 0 24px}
.content>h1,.content>.page>.top h1{font-size:clamp(2.2rem,5vw,3.2rem);letter-spacing:-.045em;line-height:1}
.tabbar{display:none}
.live{display:grid;grid-template-columns:1fr auto;gap:12px;align-items:center;padding:0 0 12px 58px;font-size:.85rem}.live:empty{display:none}.live progress{width:100%}
.lives{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;padding:0 16px 16px}
.life{--hue:#14675c;--hue-soft:#e2eeea;display:grid;justify-items:start;align-content:space-between;gap:20px;min-height:104px;padding:16px;border-radius:22px;background:var(--hue-soft);color:var(--ink);font-size:.95rem}
.life:hover{text-decoration:none}.life svg{width:26px;height:26px;color:var(--hue)}
dialog#palette>h2{margin:0;padding:22px 20px 14px;font-size:1.2rem}
.going .content{cursor:progress}
dialog#palette{border:1px solid var(--line);border-radius:30px;background:var(--surface);color:var(--ink);box-shadow:var(--lift-2);width:min(520px,calc(100vw - 32px));padding:0;margin-top:12vh}
dialog#palette::backdrop{background:rgba(14,16,20,.5)}
}
@layer components{
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:22px 24px;position:relative;overflow:hidden}
.card>:first-child{margin-top:0}
.panel>h2:first-child{margin-top:0}
.card>:last-child{margin-bottom:0}
.content>.card,.content>.empty{margin:16px 0}
.lead{font-size:1.08rem;color:var(--muted);max-width:60ch}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:22px 0}
.stat{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:18px;box-shadow:var(--shadow);position:relative;overflow:hidden}
.stat b{display:block;font-family:var(--serif);font-size:2rem;letter-spacing:-.03em;font-weight:700;line-height:1.15;font-variant-numeric:tabular-nums}
.stat span{color:var(--muted);font-size:.9rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:14px;margin:12px 0}
.tile{display:flex;flex-direction:column;gap:12px;padding:20px;border-radius:var(--radius);background:var(--surface);border:1px solid var(--line);box-shadow:var(--shadow);color:var(--ink);transition:transform .22s ease,border-color .22s ease,box-shadow .22s ease;position:relative;overflow:hidden}
.tile:hover{transform:translateY(-3px);border-color:var(--accent);text-decoration:none;box-shadow:var(--shadow)}
.tile .ic{width:44px;height:44px;border-radius:14px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent)}
.tile .ic svg{width:22px;height:22px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.tile strong{font-family:var(--serif);font-weight:600;font-size:1.12rem}
.tile small{color:var(--muted)}
.pill-row{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}
.pill-row a,ul.pills a{display:inline-flex;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;font-size:.92rem}
.pill-row a[aria-current]{border-color:var(--accent);background:var(--accent-soft)}
.pill-row a:hover,ul.pills a:hover{border-color:var(--accent);text-decoration:none}
ul:has(>li>a){display:flex;flex-wrap:wrap;gap:8px}
ul:has(>li>a)>li{margin:0}
ul:has(>li>a)>li>a{display:inline-flex;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;font-size:.92rem}
ul:has(>li>a)>li>a:hover{border-color:var(--accent);text-decoration:none}
.result{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:16px 18px;margin:12px 0;box-shadow:var(--shadow)}
.result .where{font-size:.82rem;color:var(--accent);margin-bottom:4px;font-weight:600;letter-spacing:.02em}
.result p{margin:0}
.empty{display:flex;flex-direction:column;align-items:center;text-align:center;gap:8px;border:1px solid var(--line);border-radius:var(--radius);padding:36px 24px;color:var(--muted);background:var(--surface)}
.content>.empty{min-height:min(52vh,440px);display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}
.empty strong{color:var(--ink);font-family:var(--serif);font-size:1.25rem;font-weight:600}
.empty p{margin:0;max-width:44ch}
.empty .ic{width:60px;height:60px;border-radius:20px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent);margin-bottom:8px}
.empty .ic svg{width:28px;height:28px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
a.btn{display:inline-flex;align-items:center;margin-top:12px;padding:11px 18px;border-radius:var(--radius-s);background:var(--accent);color:var(--accent-ink);font-weight:650;text-decoration:none}
a.btn:hover{filter:brightness(1.07);text-decoration:none}
p.empty{max-width:none}
.card>.empty{display:block;padding:0;border:0;text-align:left;background:none}
/* Choices and cross-links on a card */
a.card{color:var(--ink);font-weight:500;transition:border-color .18s ease,transform .18s ease}
a.card:hover{text-decoration:none;border-color:var(--accent);transform:translateY(-2px)}
a.card strong{font-size:1.1rem;letter-spacing:-.01em}
a.card[aria-current="true"]{border-color:var(--accent);background:var(--accent-soft)}
.list{display:grid;gap:10px;margin:12px 0}
.list>li{margin:0}
form{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:14px 0}
input,select,textarea{font:inherit;color:var(--ink);background:var(--surface);border:1px solid var(--field-line);border-radius:var(--radius-s);padding:11px 14px;min-height:46px;max-width:100%}
input[type=search]{flex:1 1 300px;min-width:0;font-size:1.02rem}
input[type=file]{min-height:auto;padding:9px}
/* PRD-Q06: narrow screens. A form's rows may shrink, and a long unbroken value wraps instead of pushing the page sideways. */
form>*,fieldset,label{min-width:0;max-width:100%}
/* A field's words sit above its box, and fields share one baseline with their button. */
label:has(>input:not([type=checkbox],[type=radio],[type=file]),>select,>textarea){display:inline-flex;flex-direction:column;gap:6px;font-size:.86rem;font-weight:600;color:var(--muted)}
label:has(>textarea){display:flex;width:100%}
label>input,label>select,label>textarea{font-size:1rem;font-weight:450}
label:has(>input[type=checkbox],>input[type=radio]):not(.card){display:inline-flex;align-items:center;gap:8px}
input[type=checkbox],input[type=radio]{width:18px;height:18px;min-height:0;padding:0;margin:0;flex:none}
input[type=file]::file-selector-button{font:inherit;font-size:.86rem;font-weight:600;margin-right:12px;padding:7px 14px;border:1px solid var(--line);border-radius:999px;background:var(--accent-soft);color:var(--ink);cursor:pointer}
form,p:has(>label){align-items:flex-end}
p:has(>label){display:flex;flex-wrap:wrap;gap:12px;max-width:none}
form:has(>h2,>h3)>:is(h2,h3,p,ul,ol){flex-basis:100%}
p,li,dd,dt,h1,h2,h3,q,label,code,pre{overflow-wrap:anywhere}
pre{white-space:pre-wrap}
input[type=date]:focus-within,input[type=datetime-local]:focus-within{outline:3px solid var(--focus);outline-offset:3px}
textarea{width:100%;min-height:8rem}
button,.btn{font:inherit;font-weight:650;color:var(--accent-ink);background:var(--accent);border:0;border-radius:var(--radius-s);padding:11px 20px;min-height:46px;cursor:pointer;transition:transform .15s ease,filter .15s ease}
button:hover{filter:brightness(1.07)}
/* The one main button of a form is solid; a button that repeats on every row, or sits beside others, is quiet. */
:is(td,li,.grid) button,p>button~button,.quiet-tools button{background:var(--accent-soft);color:var(--ink);min-height:38px;padding:7px 15px;font-size:.9rem}
button:active{transform:translateY(1px)}
button.ghost{background:var(--surface);color:var(--ink);border:1px solid var(--line);box-shadow:none;text-align:left;display:flex;justify-content:space-between;align-items:center;gap:8px}
button.ghost:hover{border-color:var(--accent)}
input:focus-visible,select:focus-visible,textarea:focus-visible,button:focus-visible,a:focus-visible,.navlink:focus-visible,.tile:focus-visible{outline:3px solid var(--focus);outline-offset:3px}
fieldset{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,210px),1fr));gap:14px;align-items:end;border:1px solid var(--line);border-radius:var(--radius);padding:20px 24px 24px;margin:14px 0;background:var(--surface);box-shadow:var(--shadow);width:100%}
fieldset>:is(p,label:has(textarea)),fieldset>small{grid-column:1/-1;margin:0}
fieldset input:not([type=checkbox],[type=radio]),fieldset select{width:100%;min-width:0}
fieldset>br{display:none}
.option-bars{list-style:none;padding:0;margin:14px 0;display:grid;gap:8px}
.option-bars li{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,3fr) auto;gap:12px;align-items:center;overflow-wrap:anywhere}
.option-bars meter{width:100%;height:16px}
details.compare>summary{min-height:44px;cursor:pointer;display:flex;align-items:center;gap:8px}
fieldset>button{justify-self:start}
legend{float:left;grid-column:1/-1;padding:0;color:var(--ink);font-size:1.05rem;font-weight:650;letter-spacing:-.01em}
.card>fieldset,fieldset fieldset{border:0;box-shadow:none;padding:0;margin:0}
table{border-collapse:separate;border-spacing:0;width:100%;margin:14px 0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;box-shadow:var(--shadow)}
th,td{text-align:left;padding:13px 18px;border-bottom:1px solid var(--line);font-size:.95rem;font-variant-numeric:tabular-nums}
th{color:var(--muted);font-weight:600;font-size:.85rem}
thead th{background:var(--surface-2)}
tr:last-child th{border-bottom:0}
thead tr:last-child th{border-bottom:1px solid var(--line)}
td form{margin:0}
@container (max-width:760px){table{display:block;overflow-x:auto}th,td{white-space:nowrap}}
tr:last-child td{border-bottom:0}
mark{background:var(--mark);color:var(--mark-ink);padding:0 .2em;border-radius:5px}
.grid{display:grid;width:100%;grid-template-columns:repeat(auto-fill,minmax(min(100%,190px),1fr));gap:14px}
/* The photo wall: the picture is the card; ticking it frames it. */
.grid label.card{display:block;padding:0 0 12px;margin:0;cursor:pointer;font-size:.88rem;line-height:1.4;transition:border-color .18s ease,box-shadow .18s ease}
.grid label.card>br:first-of-type{display:none}
.grid label.card>img{width:100%;margin-bottom:10px}
.grid label.card>span,.grid label.card>small{padding:0 14px}
.grid label.card>input{position:absolute;top:12px;left:12px;width:22px;height:22px;z-index:1}
.grid label.card:hover{border-color:var(--accent)}
.grid label.card:has(input:checked){border-color:var(--accent);box-shadow:0 0 0 3px var(--accent)}
/* One selected photo, large, and photos side by side: the whole picture is shown, never cropped. */
.viewer img,.compare img{object-fit:contain;aspect-ratio:auto;background:var(--surface-2)}
.viewer img{max-height:72vh}
.compare{display:grid;width:100%;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:14px}
.compare img{height:min(46vh,420px)}
ul.picked>li{display:flex;flex-wrap:wrap;align-items:center;gap:14px}
ul.picked img{width:96px;border-radius:var(--radius-s)}
ul.picked form{margin:0 0 0 auto}
figure{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-s);overflow:hidden;transition:transform .22s ease,box-shadow .22s ease}
figure:hover{transform:translateY(-3px);box-shadow:var(--shadow)}
figcaption{font-size:.78rem;padding:8px 10px;word-break:break-all}
img{width:100%;height:auto;display:block;object-fit:cover;aspect-ratio:1/1}
.pal-head{display:grid;gap:8px;padding:18px 18px 8px;margin:0}
.pal-head h2{margin:0;font-size:1rem}
.pal-list{padding:6px 10px 10px;max-height:50vh;overflow:auto;display:block}
.pal-group{margin:4px 0 8px}
.pal-group[hidden]{display:none}
.pal-group h3{margin:10px 13px 2px;font-size:.78rem;font-weight:650;color:var(--muted);letter-spacing:.01em}
.pal-group ul{list-style:none;margin:0;padding:0}
.pal-list li{margin:0}
dialog#palette .pal-group ul{display:block}
dialog#palette .pal-list li>a{display:block;padding:11px 13px;border:0;border-radius:var(--radius-s);background:transparent;box-shadow:none;font-weight:550;color:var(--ink)}
.pal-list a:hover,.pal-list a:focus-visible{background:var(--accent-soft);color:var(--accent);text-decoration:none}
.pal-list a:focus-visible{outline:2px solid var(--focus);outline-offset:-2px}
.pal-hint{margin:0;padding:11px 18px 15px;font-size:.8rem;color:var(--muted);border-top:1px solid var(--line)}
}
@layer utilities{
.side button.navlink{width:100%;border:0;background:none;color:var(--muted);font-size:.97rem;font-weight:600;text-align:left;justify-content:flex-start}.side button.navlink:hover{background:var(--surface-2);color:var(--ink);filter:none}
@container (max-width:560px){.tiles{grid-template-columns:1fr}.stats{grid-template-columns:1fr 1fr}}
.muted{color:var(--muted)}
details{margin:8px 0}
li.past{display:flex;align-items:center;gap:8px;list-style:none;margin:0 0 10px;padding:14px 18px;border-radius:var(--radius);background:var(--surface);box-shadow:var(--lift)}li.past>a{flex:1;min-width:0;color:var(--ink);font-weight:600;text-decoration:none}li.past>a small{display:block;margin-top:3px;color:var(--muted);font-weight:450}ul:has(>.past){padding:0}li.past>details{margin:0;position:relative}li.past>details>summary{display:grid;place-items:center;width:44px;height:44px;border-radius:50%;list-style:none;cursor:pointer;color:var(--muted);font-weight:700}li.past>details>summary::-webkit-details-marker{display:none}li.past>details>div{position:absolute;right:0;top:46px;z-index:5;display:grid;gap:4px;padding:8px;border-radius:16px;background:var(--surface);box-shadow:0 12px 40px rgb(0 0 0/.18)}li.past form{margin:0}li.past form button{width:100%;background:none;color:var(--ink);box-shadow:none}
.back{display:block;width:max-content;height:26px;margin:-32px 0 6px;font-weight:650;color:var(--accent);text-decoration:none}.changing [hidden]{display:none!important}
.fold{margin:12px 0}.fold>summary{display:flex;align-items:center;gap:10px;min-height:48px;cursor:pointer;list-style:none;font-weight:650;color:var(--ink)}.fold>summary::-webkit-details-marker{display:none}
.fold>summary::after{content:"";flex:none;margin-left:auto;width:9px;height:9px;border:solid var(--muted);border-width:0 2px 2px 0;transform:rotate(-45deg);transition:transform .2s}.fold[open]>summary::after{transform:rotate(45deg)}
.fold>summary>*{margin-left:4px;font-weight:550}:not(.folded)>.fold{padding:4px 20px;border-radius:var(--radius);background:var(--surface);box-shadow:var(--lift)}.folded:not(.card)>.fold{padding:4px 20px;border-radius:var(--radius);background:var(--surface);box-shadow:var(--lift)}
.folded>.fold{margin:0}.pal-more{margin:0;padding:0 18px 12px}.pal-more>summary{cursor:pointer;padding:10px 0;color:var(--muted);font-weight:600}
.content>details:not(.card){border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:8px 20px}
progress{appearance:none;width:min(100%,220px);height:10px;border:0;border-radius:99px;background:var(--surface-2);overflow:hidden;vertical-align:middle}
progress::-webkit-progress-bar{background:var(--surface-2)}
progress::-webkit-progress-value{background:var(--accent);border-radius:99px}
progress::-moz-progress-bar{background:var(--accent)}
/* A trip's days, side by side like pages of a travel book */
ol.itinerary{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,180px),1fr));gap:12px;padding:0;margin:14px 0;list-style:none}
ol.itinerary>li{margin:0;padding:16px 18px;min-height:118px;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface)}
ol.itinerary>li:has(li~li),ol.itinerary>li:first-child,ol.itinerary>li:last-child{border-top:4px solid var(--accent)}
ol.itinerary li li{margin:4px 0;font-size:.9rem;color:var(--muted)}
ul.checks{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,230px),1fr));gap:12px}
ul.checks>li{margin:0;padding:14px 18px;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface)}
ul.checks form{margin:10px 0 0}
/* Dated things in order */
ol.timeline{list-style:none;margin:14px 0;padding:0 0 0 22px;border-left:2px solid var(--line)}
ol.timeline>li{position:relative;margin:0 0 16px}
ol.timeline>li::before{content:"";position:absolute;left:-29px;top:.45em;width:12px;height:12px;border-radius:50%;background:var(--accent);box-shadow:0 0 0 4px var(--bg)}
ul.shelf{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,170px),1fr));gap:14px;margin:18px 0}
ul.shelf>li>a{display:flex;flex-direction:column;justify-content:flex-end;gap:4px;min-height:150px;height:100%;padding:16px;border:1px solid var(--line);border-radius:6px 26px 14px 14px;background:var(--surface);box-shadow:var(--shadow);font-weight:600;overflow-wrap:anywhere;transition:border-color .18s ease,transform .18s ease}
ul.shelf>li>a:hover{transform:translateY(-3px);border-color:var(--accent)}
ul.shelf>li>a[aria-current]{border-color:var(--accent);background:var(--accent-soft)}
ul.shelf small{margin-bottom:auto;color:var(--accent);font-weight:700}
.one-by-one{display:flex;flex-wrap:wrap;gap:8px}
.one-by-one form{margin:0}
ul.facts{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,230px),1fr));gap:10px}
ul.facts>li{margin:0;padding:12px 16px;border:1px solid var(--line);border-radius:var(--radius-s);background:var(--surface)}
ul.facts>li::first-letter{text-transform:uppercase}
.panels{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,400px),1fr));gap:16px;align-items:start;margin:16px 0}
.panels>.card{margin:0;min-width:0}
.panels>.wide{grid-column:1/-1}
.panels .card>h3:first-child{margin-top:0}
.card table,.card figure{box-shadow:none}
figure>svg{display:block;height:auto;max-height:240px;padding:0 10px 10px}
.card figure:hover{transform:none;box-shadow:none}
/* A week as rows: the day on the left, what is on it on the right */
.content[data-eyebrow="Calendar"]>.card{margin:0;border-radius:0;border-bottom-width:0;box-shadow:none}
.content[data-eyebrow="Calendar"]>.card:has(>h2+:is(ul,.empty):last-child){display:grid;grid-template-columns:minmax(0,230px) minmax(0,1fr);gap:4px 24px;padding:16px 24px;align-items:baseline}
.content[data-eyebrow="Calendar"]>.card h2{margin:0;font-size:1.02rem}
.content[data-eyebrow="Calendar"]>.card li{margin:0 0 6px;font-weight:600}
.content[data-eyebrow="Calendar"]>.content-head+.card,.content[data-eyebrow="Calendar"]>:not(.card)+.card{border-radius:var(--radius) var(--radius) 0 0}
.content[data-eyebrow="Calendar"]>.card:not(:has(+.card)){border-radius:0 0 var(--radius) var(--radius);border-bottom-width:1px}
@container (max-width:560px){.content[data-eyebrow="Calendar"]>.card:has(>h2+:is(ul,.empty):last-child){grid-template-columns:1fr}}
summary{cursor:pointer;font-weight:600;color:var(--muted);padding:6px 0}
summary:focus-visible{outline:3px solid var(--focus);outline-offset:3px}
.today{max-width:960px;margin:0 auto;container-type:inline-size}
.today .date{color:var(--muted);margin:4px 0 18px}
.today h2{font-size:1.1rem;margin:22px 0 8px}
.today-grid{display:grid;gap:16px;grid-template-columns:minmax(0,1fr);grid-template-areas:"lead" "glance" "list"}
.today-lead{grid-area:lead}.glance{grid-area:glance}.today-list{grid-area:list}
.today-list h2:first-of-type{margin-top:0}
@container (min-width:760px){.today-grid:not(.single){grid-template-columns:minmax(0,1fr) 340px;grid-template-rows:auto 1fr;grid-template-areas:"lead glance" "list glance"}.glance{align-self:start}}
.lead-item{background:var(--lead);color:var(--rail-ink);border:1px solid var(--rail-line);border-radius:22px;box-shadow:var(--shadow);padding:24px 28px 26px;--focus:#8ad5c2}
.lead-item .kind{font-size:.88rem;font-weight:650;color:#8ad5c2}
.lead-item a:not(.btn){color:#8ad5c2}
.lead-item small{color:var(--rail-muted)}
.lead-item a.btn{background:#8ad5c2;color:#10201c}
.lead-item .value{font-size:clamp(1.6rem,5vw,2.4rem);letter-spacing:-.03em;line-height:1.1;font-weight:700;margin:4px 0 6px}
.lead-item .btn{margin-top:6px}
.quiet-day{border:1px dashed var(--line);border-radius:var(--radius);padding:8px 16px;color:var(--muted)}
.glance{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px}
.tiles3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.today .tile-filter,.today .day{color:var(--ink);background:var(--surface-2);border:1px solid transparent;display:flex;flex-direction:column;align-items:center;min-width:0}
.today .tile-filter{padding:8px 4px}
.tile-filter b{font-size:1.7rem;line-height:1.15;font-variant-numeric:tabular-nums}
.tile-filter span{font-size:.75rem;color:var(--muted)}
.today [data-filter][aria-pressed="true"],.today [data-change-filter][aria-pressed="true"]{border-color:var(--accent);background:var(--accent-soft)}
.today [data-filter]:disabled{cursor:default;opacity:.55;filter:none}
.strip-head{font-size:.8rem;color:var(--muted);margin:12px 0 4px}
.strip{display:grid;grid-template-columns:repeat(14,minmax(0,1fr));gap:2px;align-items:end}
.today .day{justify-content:flex-end;gap:2px;height:92px;padding:4px 0;background:none;border-radius:8px}
.today .day i{display:block;width:60%;min-height:3px;border-radius:3px;background:var(--accent)}
.today .day:disabled i{background:var(--line)}
.day span,.day em{font-size:.68rem;line-height:1.2;font-weight:600}
.day span{color:var(--muted)}
.hint{font-size:.78rem;margin:8px 0 0}
.plan{display:block;border-left:2px solid var(--line);padding-left:12px}
.plan>li{display:flex;gap:12px;align-items:flex-start;margin:10px 0}
.plan>li[hidden],.plan[hidden]{display:none}
.plan>li>div{min-width:0;display:grid}
.plan small{overflow-wrap:anywhere}
.badge{flex:0 0 62px;text-align:center;border-radius:10px;background:var(--surface-2);font-size:.75rem;padding:6px 2px;color:var(--muted)}
.badge b{display:block;font-size:1.15rem;line-height:1.1;color:var(--ink)}
.badge.warn{background:var(--accent-soft);color:var(--warn)}
.showing{display:flex;gap:10px;align-items:center;margin:0 0 8px}
.showing[hidden]{display:none}
.today .showing button{flex:0 0 auto;min-height:36px;padding:4px 12px}
.choose summary{min-height:44px;display:flex;align-items:center;font-size:.8rem}
.choose form{display:flex;flex-wrap:wrap;gap:8px}
.today .choose button{min-height:44px;color:var(--ink);background:var(--surface-2)}
.lead-item .choose summary{color:var(--rail-muted)}
.next-step{margin-top:10px}
.goal-ask{display:flex;flex-wrap:wrap;gap:8px;align-items:end;margin-top:24px}
.goal-ask input{display:block;max-width:100%}
.change-filters{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 4px}
.today .change-filters button{min-height:44px;padding:4px 12px;color:var(--ink);background:var(--surface-2);border:1px solid transparent}
.today .change-filters button:disabled{opacity:.55;cursor:default}
.gaps{font-size:.85rem;color:var(--muted);margin-top:18px}
.gaps li{margin:2px 0}
.more-links{display:flex;flex-wrap:wrap;gap:16px;margin-top:24px}
.answer .sources h2{display:none}
.today ul.timeline>li>a{display:inline;padding:0;border:0;background:none;color:var(--accent)}
.hidden{display:none!important}
@media (max-width:820px){
  .grid:has(>label.card){grid-template-columns:repeat(2,minmax(0,1fr))}
  .app{grid-template-columns:1fr}
  .side{display:none}
  .content{padding:40px 18px 112px}
  .tabbar{display:flex;position:fixed;left:14px;right:14px;bottom:14px;z-index:10;justify-content:space-around;gap:4px;padding:7px;border-radius:28px;background:color-mix(in srgb,var(--surface) 88%,transparent);backdrop-filter:blur(18px) saturate(1.4);box-shadow:var(--lift-2);view-transition-name:tabbar}
  .tabbar a{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:.7rem;color:var(--muted);padding:6px 8px;border-radius:16px;min-width:56px;text-decoration:none;font-weight:650}
  .tabbar a:hover{color:var(--ink)}
  .tabbar button{display:flex;flex-direction:column;align-items:center;gap:3px;font:inherit;font-size:.7rem;color:var(--muted);padding:6px 8px;border:0;border-radius:16px;min-width:56px;min-height:0;background:none;box-shadow:none;font-weight:650;cursor:pointer}
  .tabbar button:hover{color:var(--ink)}
  .tabbar :is(a,button)[aria-current="page"]{color:var(--ink);background:var(--accent-soft)}
  body:has(#home-ask input[name=q]:focus) .tabbar{display:none}  /* typing in Chat: the menu would float over the keyboard */
  input[type=search]{flex-basis:100%}
  button{flex:1 1 auto}
  .tabbar a,.tabbar button{flex:1 1 0;min-width:0;padding:6px 2px}
  th,td{padding:9px 10px}
}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
}
@view-transition{navigation:auto}
::view-transition-old(root),::view-transition-new(root){animation-duration:.24s}
::view-transition-old(main){animation:leave .14s ease-in both}
::view-transition-new(main){animation:arrive .32s cubic-bezier(.2,.8,.2,1) both}
@keyframes leave{to{opacity:0}}
@keyframes arrive{from{opacity:0;transform:translateY(10px)}}
@media (prefers-reduced-motion:reduce){::view-transition-old(*),::view-transition-new(*),::view-transition-group(*){animation:none!important}}
"""

CSS = BASE + _territories()


def field_error_attributes(error_id: str) -> str:
    """The attributes for an input whose error is the element with `error_id` (WCAG 3.3.1, 1.3.1): the field is marked invalid and points at its message."""
    return f" aria-invalid='true' aria-describedby='{error_id}'"


def field_error(error_id: str, message: str) -> str:
    """The message for one field, with the id its input points to. A form-level error with no field stays a plain role=alert."""
    return f"<p id='{error_id}' role='alert'>{escape(message)}</p>"
