"""The one stylesheet for every Atlas website page: light and dark themes, a phone-first layout, and visible focus.

It is plain CSS in one string, inserted into each page's <style> element, so every page looks the same. It loads nothing
from outside the page and uses no script.
"""

CSS = """
:root{--bg:#f6f7fb;--surface:#ffffff;--ink:#14161f;--muted:#5b6172;--line:#dfe2ec;--accent:#4f46e5;--accent-ink:#ffffff;--danger:#b42318;--radius:14px;--shadow:0 1px 2px rgba(20,22,31,.06),0 8px 24px rgba(20,22,31,.06);color-scheme:light}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#0d0f16;--surface:#161923;--ink:#eceef6;--muted:#9aa1b5;--line:#2a2f3d;--accent:#8b85ff;--accent-ink:#0d0f16;--danger:#ff8a80;--shadow:0 1px 2px rgba(0,0,0,.4),0 8px 24px rgba(0,0,0,.35);color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0d0f16;--surface:#161923;--ink:#eceef6;--muted:#9aa1b5;--line:#2a2f3d;--accent:#8b85ff;--accent-ink:#0d0f16;--danger:#ff8a80;--shadow:0 1px 2px rgba(0,0,0,.4),0 8px 24px rgba(0,0,0,.35);color-scheme:dark}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0 auto;max-width:960px;min-height:100vh;background:var(--bg);color:var(--ink);font:16px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:0 16px 48px}
h1{font-size:clamp(1.6rem,4vw,2.1rem);letter-spacing:-.02em;margin:28px 0 6px}
h2{font-size:1.15rem;letter-spacing:-.01em;margin:28px 0 10px}
p{margin:.5rem 0}
small,figcaption{color:var(--muted)}
em{color:var(--muted);font-style:normal}
a{color:var(--accent);text-decoration:none;font-weight:500}
a:hover{text-decoration:underline}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 4px}
nav a,ul.tiles a{display:inline-block;padding:8px 14px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;font-size:.95rem}
nav a:hover,ul.tiles a:hover{border-color:var(--accent);text-decoration:none}
ul{padding-left:0;list-style:none}
ul.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;padding:0;margin:14px 0}
ul.tiles a{display:block;padding:16px;border-radius:var(--radius);box-shadow:var(--shadow)}
ul:has(>li>a){display:flex;flex-wrap:wrap;gap:10px;margin:14px 0}
ul:has(>li>a)>li{margin:0}
ul:has(>li>a)>li>a{display:inline-block;padding:10px 16px;border:1px solid var(--line);border-radius:999px;background:var(--surface);color:var(--ink);font-weight:600;box-shadow:var(--shadow)}
ul:has(>li>a)>li>a:hover{border-color:var(--accent);text-decoration:none}
li{margin:.55rem 0}
form{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:12px 0}
input,select,textarea{font:inherit;color:var(--ink);background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:10px 12px;min-height:44px;max-width:100%}
input[type=search]{flex:1 1 240px;min-width:0}
textarea{width:100%;min-height:8rem}
button{font:inherit;font-weight:600;color:var(--accent-ink);background:var(--accent);border:0;border-radius:10px;padding:10px 18px;min-height:44px;cursor:pointer}
button:hover{filter:brightness(1.07)}
input:focus-visible,select:focus-visible,textarea:focus-visible,button:focus-visible,a:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
fieldset{border:1px solid var(--line);border-radius:var(--radius);padding:12px 14px;margin:12px 0;background:var(--surface)}
legend{padding:0 6px;color:var(--muted);font-size:.9rem}
table{border-collapse:separate;border-spacing:0;width:100%;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;display:block;overflow-x:auto}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);font-size:.95rem;white-space:nowrap}
th{color:var(--muted);font-weight:600;font-size:.8rem;text-transform:uppercase;letter-spacing:.06em}
tr:last-child td{border-bottom:0}
mark{background:color-mix(in srgb,var(--accent) 22%,transparent);color:var(--ink);padding:0 .15em;border-radius:4px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px}
figure{margin:0;background:var(--surface);border:1px solid var(--line);border-radius:12px;overflow:hidden}
figcaption{font-size:.8rem;padding:6px 8px;word-break:break-all}
img{width:100%;height:auto;display:block;object-fit:cover;aspect-ratio:1/1}
@media (max-width:600px){body{padding:0 14px 40px}input[type=search]{flex-basis:100%}button{flex:1 1 auto}table{font-size:.9rem}th,td{padding:8px 9px}}
"""
