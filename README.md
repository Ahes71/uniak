# ÜniAK Yönetim Merkezi

Python standart kütüphanesi ve SQLite kullanan web uygulaması.

## Render Web Service

Build command: `python -m py_compile server.py`
Start command: `python server.py`

Set these environment variables in Render: `UNIAK_HOST=0.0.0.0`, `UNIAK_DATA_DIR=/var/data`, and a long random `UNIAK_SETUP_TOKEN`. Render sets `PORT` automatically.

SQLite must live on persistent storage. Attach a Render disk mounted at `/var/data`; Render Free web services do not support persistent disks. Without persistent storage, accounts and app data can disappear on restarts or deploys. The deployed database starts empty; do not upload your local `data/` folder. After creating the first admin account, remove `UNIAK_SETUP_TOKEN` from the Render environment settings.

Keep this GitHub repository private because this is an account management system. Never commit `.env`, database files, passwords, or API keys.
