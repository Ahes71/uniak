"""Prepare only public browser files for Render Static Site."""
from __future__ import annotations

import os
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'public'
FILES = (
    'index.html', 'admin.html', 'giris.html', 'etkinlikler.html', 'duyurular.html',
    'destek.html', '404.html', 'app.js', 'auth.js', 'community.js', 'data.js',
    'features.css', 'pages.css', 'style.css', 'subpage-shell.js', 'support.js',
)
ASSETS = ('ilk-durak.jpeg', 'kampuse-hosgeldin.jpeg', 'uniak-logo.jpeg')

OUT.mkdir(parents=True, exist_ok=True)
for name in FILES:
    shutil.copy2(ROOT / name, OUT / name)
asset_out = OUT / 'assets'
asset_out.mkdir(exist_ok=True)
for name in ASSETS:
    shutil.copy2(ROOT / 'assets' / name, asset_out / name)

api_url = os.environ.get('UNIAK_API_URL', '').strip().rstrip('/')
if not api_url:
    raise SystemExit('Yayın için UNIAK_API_URL gerekli; API Web Service adresini Static Site ortam değişkenlerine ekleyin.')
if not api_url.startswith('https://'):
    raise SystemExit('UNIAK_API_URL HTTPS ile başlamalı.')
(OUT / 'config.js').write_text(
    f"if (location.protocol === 'file:') {{\n"
    f"  const page = location.pathname.split('/').pop() || 'index.html';\n"
    f"  location.replace(`http://127.0.0.1:8765/${{page}}${{location.search}}${{location.hash}}`);\n"
    f"}}\nwindow.UNIAK_CONFIG = Object.freeze({{ apiBase: {json.dumps(api_url)} }});\n",
    encoding='utf-8',
)
print(f'Static dosyalar hazır: {len(FILES)} sayfa/kod dosyası ve assets')
