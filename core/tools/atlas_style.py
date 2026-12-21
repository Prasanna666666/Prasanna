"""The one stylesheet for every Atlas website page: a sidebar on wide screens, a bottom bar on phones, light and dark themes,
and visible focus. It is one plain CSS string inserted into each page, so every page looks the same. It loads nothing from outside the page.
"""

CSS = """
@layer base,layout,components,utilities;
@layer base{
/* Colours are hex so every reader, including the contrast check, can read them. Text pairs are at least 4.5:1. */
:root{
  --bg:#f6f7fb;--surface:#ffffff;--surface-2:#eef0f6;--ink:#14161f;--muted:#5b6172;--line:#dfe2ec;
  --accent:#4f46e5;--accent-ink:#ffffff;--accent-soft:#e6e5fb;--ok:#1f7a4d;--warn:#8a5a00;--danger:#b42318;
  --mark:#fde68a;--mark-ink:#14161f;--focus:#6366f1;
  --radius:16px;--radius-s:10px;--shadow:0 1px 2px rgba(20,22,31,.06),0 12px 32px -12px rgba(20,22,31,.16);
  --glass:rgba(255,255,255,.78);color-scheme:light;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --bg:#0d0f16;--surface:#161923;--surface-2:#1d212d;--ink:#eceef6;--muted:#9aa1b5;--line:#2a2f3d;
  --accent:#8b85ff;--accent-ink:#0d0f16;--accent-soft:#1f1d3f;--ok:#5fd39a;--warn:#f0c060;--danger:#ff8a80;
  --mark:#5a4a12;--mark-ink:#f5f0dc;--focus:#a5a0ff;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 16px 40px -16px rgba(0,0,0,.6);--glass:rgba(22,25,35,.8);color-scheme:dark;}}
:root[data-theme="dark"]{
  --bg:#0d0f16;--surface:#161923;--surface-2:#1d212d;--ink:#eceef6;--muted:#9aa1b5;--line:#2a2f3d;
  --accent:#8b85ff;--accent-ink:#0d0f16;--accent-soft:#1f1d3f;--ok:#5fd39a;--warn:#f0c060;--danger:#ff8a80;
  --mark:#5a4a12;--mark-ink:#f5f0dc;--focus:#a5a0ff;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 16px 40px -16px rgba(0,0,0,.6);--glass:rgba(22,25,35,.8);color-scheme:dark;}
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-behavior:smooth}
body{margin:0;min-height:100dvh;background:var(--bg);color:var(--ink);font:16px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;-webkit-font-smoothing:antialiased}
h1{font-size:clamp(1.7rem,3.6vw,2.4rem);letter-spacing:-.025em;line-height:1.15;margin:.2rem 0 .4rem;font-weight:750}
h2{font-size:1.1rem;letter-spacing:-.01em;margin:2rem 0 .75rem;font-weight:650}
p{margin:.5rem 0;max-width:68ch}
small,figcaption{color:var(--muted)}
em{color:var(--muted);font-style:normal}
a{color:var(--accent);text-decoration:none;font-weight:550}
a:hover{text-decoration:underline;text-underline-offset:3px}
kbd{font:600 .72rem ui-monospace,SFMono-Regular,Menlo,monospace;border:1px solid var(--line);border-bottom-width:2px;border-radius:6px;padding:.05rem .35rem;color:var(--muted);background:var(--surface)}
ul{padding:0;margin:0;list-style:none}
li{margin:.55rem 0}
}
@layer layout{
.app{display:grid;grid-template-columns:248px minmax(0,1fr);min-height:100dvh}
.side{position:sticky;top:0;height:100dvh;display:flex;flex-direction:column;gap:18px;padding:22px 16px;border-right:1px solid var(--line);background:var(--glass);backdrop-filter:blur(14px) saturate(1.4);-webkit-backdrop-filter:blur(14px) saturate(1.4)}
.brand{display:flex;align-items:center;gap:10px;font-weight:750;font-size:1.1rem;color:var(--ink);padding:4px 8px}
.brand:hover{text-decoration:none}
.mark{display:grid;place-items:center;width:32px;height:32px;border-radius:10px;background:var(--accent);color:var(--accent-ink);font-weight:800}
.rail{display:flex;flex-direction:column;gap:4px}
.navlink{display:flex;align-items:center;gap:12px;padding:10px 12px;border-radius:var(--radius-s);color:var(--ink);font-weight:550;transition:background .18s ease}
.navlink svg,.tabbar svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.navlink:hover{background:var(--surface-2);text-decoration:none}
.navlink[aria-current="page"]{background:var(--accent-soft);color:var(--accent)}
.side-foot{margin-top:auto;display:grid;gap:8px}
.side-foot .local{font-size:.8rem;color:var(--muted);margin:.4rem 0 0;padding:0 4px}
.content{min-width:0;padding:28px clamp(18px,4vw,48px) 96px;max-width:1100px;width:100%}
.tabbar{display:none}
dialog#palette{border:1px solid var(--line);border-radius:20px;background:var(--surface);color:var(--ink);box-shadow:var(--shadow);width:min(480px,calc(100vw - 32px));padding:0;margin-top:12vh}
dialog#palette::backdrop{background:rgba(10,11,16,.45);backdrop-filter:blur(4px)}
}
@layer components{
.card{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:18px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:16px 0}
.stat{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:16px;box-shadow:var(--shadow)}
.stat b{display:block;font-size:1.6rem;letter-spacing:-.02em;font-weight:750}
.stat span{color:var(--muted);font-size:.9rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px;margin:12px 0}
.tile{display:flex;flex-direction:column;gap:10px;padding:18px;border-radius:var(--radius);background:var(--surface);border:1px solid var(--line);box-shadow:var(--shadow);color:var(--ink);transition:transform .2s ease,border-color .2s ease}
.tile:hover{transform:translateY(-2px);border-color:var(--accent);text-decoration:none}
.tile .ic{width:38px;height:38px;border-radius:12px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent)}
.tile .ic svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.tile strong{font-weight:650}
.tile small{color:var(--muted)}
.pill-row{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}
.pill-row a,ul.pills a{display:inline-flex;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;font-size:.92rem}
.pill-row a:hover,ul.pills a:hover{border-color:var(--accent);text-decoration:none}
ul:has(>li>a){display:flex;flex-wrap:wrap;gap:8px}
ul:has(>li>a)>li{margin:0}
ul:has(>li>a)>li>a{display:inline-flex;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;font-size:.92rem}
ul:has(>li>a)>li>a:hover{border-color:var(--accent);text-decoration:none}
.result{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;margin:10px 0;box-shadow:var(--shadow)}
.result .where{font-size:.85rem;color:var(--muted);margin-bottom:4px}
.result p{margin:0}
.empty{border:1px dashed var(--line);border-radius:var(--radius);padding:22px;color:var(--muted);text-align:center;background:var(--surface-2)}
form{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:12px 0}
input,select,textarea{font:inherit;color:var(--ink);background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-s);padding:10px 12px;min-height:44px;max-width:100%}
input[type=search]{flex:1 1 280px;min-width:0}
input[type=file]{min-height:auto;padding:8px}
textarea{width:100%;min-height:8rem}
button,.btn{font:inherit;font-weight:650;color:var(--accent-ink);background:var(--accent);border:0;border-radius:var(--radius-s);padding:10px 18px;min-height:44px;cursor:pointer;transition:transform .15s ease,filter .15s ease}
button:hover{filter:brightness(1.06)}
button:active{transform:translateY(1px)}
button.ghost{background:var(--surface);color:var(--ink);border:1px solid var(--line);box-shadow:none;text-align:left;display:flex;justify-content:space-between;align-items:center;gap:8px}
button.ghost:hover{border-color:var(--accent)}
input:focus-visible,select:focus-visible,textarea:focus-visible,button:focus-visible,a:focus-visible,.navlink:focus-visible,.tile:focus-visible{outline:3px solid var(--focus);outline-offset:2px}
fieldset{border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;margin:14px 0;background:var(--surface)}
legend{padding:0 6px;color:var(--muted);font-size:.9rem}
table{border-collapse:separate;border-spacing:0;width:100%;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;display:block;overflow-x:auto;box-shadow:var(--shadow)}
th,td{text-align:left;padding:11px 14px;border-bottom:1px solid var(--line);font-size:.94rem;white-space:nowrap}
th{color:var(--muted);font-weight:650;font-size:.76rem;text-transform:uppercase;letter-spacing:.07em;background:var(--surface-2)}
tr:last-child td{border-bottom:0}
mark{background:var(--mark);color:var(--mark-ink);padding:0 .2em;border-radius:5px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px}
figure{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius-s);overflow:hidden;transition:transform .2s ease}
figure:hover{transform:translateY(-2px)}
figcaption{font-size:.78rem;padding:7px 9px;word-break:break-all}
img{width:100%;height:auto;display:block;object-fit:cover;aspect-ratio:1/1}
.pal-head{display:grid;gap:8px;padding:16px 16px 8px;margin:0}
.pal-head h2{margin:0;font-size:.8rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.pal-list{padding:4px 8px 8px;max-height:50vh;overflow:auto}
.pal-list li{margin:0}
dialog#palette ul.pal-list{display:block}
dialog#palette .pal-list>li>a{display:block;padding:10px 12px;border:0;border-radius:var(--radius-s);background:transparent;box-shadow:none;font-weight:550}
.pal-list a{display:block;padding:10px 12px;border-radius:var(--radius-s);color:var(--ink);font-weight:550}
.pal-list a:hover,.pal-list a:focus-visible{background:var(--accent-soft);color:var(--accent);text-decoration:none;outline:none}
.pal-hint{margin:0;padding:10px 16px 14px;font-size:.8rem;color:var(--muted);border-top:1px solid var(--line)}
.empty{display:flex;flex-direction:column;align-items:center;text-align:center;gap:8px;border:1px dashed var(--line);border-radius:var(--radius);padding:32px 24px;color:var(--muted);background:var(--surface-2)}
.empty strong{color:var(--ink);font-size:1.05rem;font-weight:650}
.empty p{margin:0;max-width:44ch}
.empty .ic{width:52px;height:52px;border-radius:16px;display:grid;place-items:center;background:var(--accent-soft);color:var(--accent);margin-bottom:6px}
.empty .ic svg{width:26px;height:26px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
a.btn{display:inline-flex;align-items:center;margin-top:10px;padding:10px 16px;border-radius:var(--radius-s);background:var(--accent);color:var(--accent-ink);font-weight:650;text-decoration:none}
a.btn:hover{filter:brightness(1.06);text-decoration:none}
.list{display:grid;gap:8px;margin:12px 0}
.list>li{margin:0}
}
@layer utilities{
.muted{color:var(--muted)}
.lead{font-size:1.05rem;color:var(--muted);max-width:60ch}
.hidden{display:none!important}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
@media (max-width:820px){
  .app{grid-template-columns:1fr}
  .side{display:none}
  .content{padding:20px 16px 104px}
  .tabbar{display:flex;position:fixed;left:12px;right:12px;bottom:12px;z-index:10;justify-content:space-around;gap:4px;padding:8px;border:1px solid var(--line);border-radius:22px;background:var(--glass);backdrop-filter:blur(16px) saturate(1.4);-webkit-backdrop-filter:blur(16px) saturate(1.4);box-shadow:var(--shadow)}
  .tabbar a{display:flex;flex-direction:column;align-items:center;gap:2px;font-size:.7rem;color:var(--muted);padding:6px 8px;border-radius:14px;min-width:56px;text-decoration:none;font-weight:600}
  .tabbar a:hover{color:var(--ink)}
  .tabbar a[aria-current="page"]{color:var(--accent);background:var(--accent-soft)}
  input[type=search]{flex-basis:100%}
  button{flex:1 1 auto}
  th,td{padding:9px 10px}
}
}
@view-transition{navigation:auto}
::view-transition-old(root),::view-transition-new(root){animation-duration:.24s}
@media (prefers-reduced-motion:reduce){::view-transition-old(*),::view-transition-new(*),::view-transition-group(*){animation:none!important}}
"""
