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
    'destek.html', '404.html', 'app.js', 'auth.js', 'community.js', 'data.js', 'supabase-api.js',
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

supabase_url = os.environ.get('SUPABASE_URL', '').strip().rstrip('/')
publishable_key = os.environ.get('SUPABASE_PUBLISHABLE_KEY', '').strip()
if not supabase_url.startswith('https://') or not supabase_url.endswith('.supabase.co'):
    raise SystemExit('Static Site için Supabase projesinin HTTPS SUPABASE_URL değeri gerekli.')
if not publishable_key.startswith('sb_publishable_'):
    raise SystemExit('Static Site için SUPABASE_PUBLISHABLE_KEY gerekli; gizli anahtar kullanmayın.')
(OUT / 'config.js').write_text(
    f"window.UNIAK_CONFIG = Object.freeze({{ mode: 'supabase', supabaseUrl: {json.dumps(supabase_url)}, supabasePublishableKey: {json.dumps(publishable_key)} }});\n",
    encoding='utf-8',
)
print(f'Static dosyalar hazır: {len(FILES)} sayfa/kod dosyası ve assets')
