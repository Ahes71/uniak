#!/usr/bin/env python3
"""Local ÜniAK management server. Python standard library + SQLite only."""
from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import time
import urllib.parse
import webbrowser
from datetime import date as _date, datetime as _datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / 'data'
DB_PATH = DATA_DIR / 'uniak.sqlite3'
SCHEMA_PATH = ROOT / 'db' / 'schema.sql'
DATABASE_URL = os.environ.get('UNIAK_DATABASE_URL', '').strip()
HOST = os.environ.get('UNIAK_HOST', '127.0.0.1')
PORT = int(os.environ.get('PORT', os.environ.get('UNIAK_PORT', '8765')))
ALLOWED_ORIGINS = {origin.strip().rstrip('/') for origin in os.environ.get('UNIAK_ALLOWED_ORIGINS', '').split(',') if origin.strip()}
SESSION_SECONDS = 12 * 60 * 60
MAX_BODY = 256 * 1024
PBKDF2_ROUNDS = 310_000
LOGIN_FAILURES: dict[str, list[float]] = {}
ACCESS_REQUESTS: dict[str, list[float]] = {}
PERMISSION_LABELS = {
    'admin.access':'Yönetim paneline erişme (yalnızca sistem yöneticisi)','users.view':'Tüm hesapları görüntüleme',
    'users.invite':'Üye hesabı davet etme','users.manage':'Hesapları düzenleme ve kapatma',
    'commissions.manage':'Komisyonları yönetme','events.create':'Etkinlik oluşturma',
    'events.manage':'Tüm etkinlikleri düzenleme','announcements.create':'Duyuru paylaşma',
    'activities.submit':'Etkinlik/faaliyet bildirimi gönderme','activities.review':'Etkinlik ve puan taleplerini inceleme',
    'contacts.view':'Teşkilat telefon rehberini görüntüleme','contacts.manage':'Teşkilat telefon numaralarını düzenleme',
    'support.manage':'Destek kayıtlarını yanıtlama ve yönetme',
    'collaborations.create':'İl iş birliği çağrısı açma','collaborations.manage':'İş birliği çağrılarını yönetme'
}
ROLES = ('general_president','province_president','commission_president','team_member','read_only','support_agent')
DEFAULT_ROLE_PERMISSIONS = {
    'general_president':{'users.view','users.invite','users.manage','commissions.manage','events.create','events.manage','announcements.create','activities.submit','activities.review','support.manage','collaborations.manage','contacts.view','contacts.manage'},
    'province_president':{'announcements.create','activities.submit','collaborations.create','collaborations.manage','contacts.view'},
    'commission_president':{'events.create','announcements.create','activities.review','contacts.view'},
    'team_member':{'activities.submit'},
    'read_only':set(),
    'support_agent':{'support.manage'}
}


class PostgresRow(dict):
    def __init__(self, row):
        super().__init__((key, value.isoformat() if isinstance(value, (_datetime, _date)) else value) for key, value in row.items())
    def __getitem__(self, key):
        if isinstance(key, int): return list(self.values())[key]
        return super().__getitem__(key)


class PostgresCursor:
    """Small SQLite-shaped adapter so the existing API can use Supabase Postgres."""
    def __init__(self, cursor): self.cursor = cursor; self._lastrowid = None
    def execute(self, query, params=()):
        query = query.replace('?', '%s').replace(' COLLATE NOCASE', '')
        # Keep the one SQLite replace operation used by account setup working
        # with the same upsert semantics on hosted PostgreSQL.
        if re.match(r'\s*INSERT\s+OR\s+REPLACE\s+INTO\s+system_settings\b', query, flags=re.I):
            query = re.sub(r'INSERT\s+OR\s+REPLACE\s+INTO', 'INSERT INTO', query, count=1, flags=re.I)
            query = query.rstrip().rstrip(';') + ' ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=CURRENT_TIMESTAMP'
        query = re.sub(r'\b(email|username)\s*=\s*%s', r'lower(\1)=lower(%s)', query, flags=re.I)
        if re.match(r'\s*INSERT\s+INTO\s+users\b', query, flags=re.I) and ' RETURNING ' not in query.upper():
            query = query.rstrip().rstrip(';') + ' RETURNING id'
        self.cursor = self.cursor.execute(query, params)
        if ' RETURNING id' in query.upper():
            row = self.cursor.fetchone()
            self._lastrowid = row['id'] if row else None
        return self
    def executemany(self, query, rows):
        query = query.replace('?', '%s').replace(' COLLATE NOCASE', '')
        self.cursor = self.cursor.executemany(query, rows)
        return self
    def fetchone(self):
        row = self.cursor.fetchone()
        return PostgresRow(row) if row is not None else None
    def fetchall(self): return [PostgresRow(row) for row in self.cursor.fetchall()]
    def __iter__(self): return (PostgresRow(row) for row in self.cursor)
    @property
    def rowcount(self): return self.cursor.rowcount
    @property
    def lastrowid(self): return self._lastrowid


class PostgresConnection:
    def __init__(self, connection): self.connection = connection
    def execute(self, query, params=()): return PostgresCursor(self.connection.cursor()).execute(query, params)
    def executemany(self, query, rows): return PostgresCursor(self.connection.cursor()).executemany(query, rows)
    def commit(self): return self.connection.commit()
    def rollback(self): return self.connection.rollback()
    def __enter__(self): self.connection.__enter__(); return self
    def __exit__(self, kind, value, traceback): return self.connection.__exit__(kind, value, traceback)


def connect():
    if DATABASE_URL:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError('Supabase bağlantısı için psycopg paketini kur.') from exc
        return PostgresConnection(psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10))
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    db.execute('PRAGMA journal_mode = WAL')
    return db


def load_seed() -> dict:
    source = (ROOT / 'data.js').read_text(encoding='utf-8-sig')
    prefix = 'window.UNIAK_DATA = '
    if not source.startswith(prefix):
        raise RuntimeError('data.js seed format is invalid')
    return json.loads(source[len(prefix):].strip().rstrip(';'))


def init_db() -> None:
    if DATABASE_URL:
        with connect() as db:
            missing = db.execute("""SELECT name FROM (VALUES
                ('org_units'),('users'),('role_permissions'),('system_settings'),('sessions'),('invite_tokens'),
                ('events'),('event_responses'),('announcements'),('activities'),('activity_reviews'),
                ('notifications'),('support_tickets'),('support_messages'),('audit_log'),('login_attempts'),
                ('account_requests'),('province_collaborations'),('province_collaboration_replies')
            ) AS required(name) WHERE to_regclass('public.' || name) IS NULL ORDER BY name""").fetchall()
            if missing:
                names = ', '.join(row['name'] for row in missing)
                raise RuntimeError(f"Supabase şeması eksik ({names}). supabase/hosted_postgres.sql dosyasını SQL Editor'da çalıştırıp sunucuyu yeniden başlat.")
        return
    DATA_DIR.mkdir(exist_ok=True)
    with connect() as db:
        db.executescript(SCHEMA_PATH.read_text(encoding='utf-8'))
        user_columns={row['name'] for row in db.execute('PRAGMA table_info(users)')}
        if 'username' not in user_columns:
            db.execute("ALTER TABLE users ADD COLUMN username TEXT NOT NULL DEFAULT ''")
        existing=db.execute("SELECT id,email FROM users WHERE username='' ORDER BY id").fetchall()
        for row in existing:
            base=re.sub(r'[^A-Za-z0-9_.-]','',row['email'].split('@',1)[0])[:32] or 'uye'
            username=base
            suffix=1
            while db.execute('SELECT 1 FROM users WHERE username=? COLLATE NOCASE AND id<>?',(username,row['id'])).fetchone():
                suffix+=1;username=f'{base[:32-len(str(suffix))]}{suffix}'
            db.execute('UPDATE users SET username=? WHERE id=?',(username,row['id']))
        db.commit()
        _migrate_users_table(db)
        activity_columns={row['name'] for row in db.execute('PRAGMA table_info(activities)')}
        for column, definition in (
            ('instagram_link',"TEXT NOT NULL DEFAULT ''"),
            ('x_link',"TEXT NOT NULL DEFAULT ''"),
            ('assigned_commission_id','INTEGER REFERENCES org_units(id) ON DELETE SET NULL'),
            ('occurred_on',"TEXT NOT NULL DEFAULT ''"),
            ('venue',"TEXT NOT NULL DEFAULT ''"),
            ('description',"TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in activity_columns:
                db.execute(f'ALTER TABLE activities ADD COLUMN {column} {definition}')
        db.execute("UPDATE activities SET occurred_on=substr(created_at,1,10) WHERE occurred_on='' OR occurred_on IS NULL")
        activity_sql=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='activities'").fetchone()[0]
        if 'BETWEEN 0 AND 200' in activity_sql:
            db.commit();db.execute('PRAGMA foreign_keys=OFF');db.execute('BEGIN IMMEDIATE')
            try:
                db.execute('''CREATE TABLE activities_new (
                    id TEXT PRIMARY KEY, province_unit_id INTEGER REFERENCES org_units(id) ON DELETE SET NULL,
                    title TEXT NOT NULL, points_requested INTEGER NOT NULL DEFAULT 0 CHECK (points_requested BETWEEN 0 AND 10000),
                    points_approved INTEGER NOT NULL DEFAULT 0 CHECK (points_approved BETWEEN 0 AND 10000),
                    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
                    evidence_url TEXT NOT NULL DEFAULT '', instagram_link TEXT NOT NULL DEFAULT '', x_link TEXT NOT NULL DEFAULT '',
                    assigned_commission_id INTEGER REFERENCES org_units(id) ON DELETE SET NULL,
                    occurred_on TEXT NOT NULL DEFAULT '', venue TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
                    submitted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, review_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT
                )''')
                db.execute('''INSERT INTO activities_new SELECT id,province_unit_id,title,points_requested,points_approved,status,evidence_url,
                    instagram_link,x_link,assigned_commission_id,occurred_on,venue,description,submitted_by,reviewed_by,review_note,created_at,reviewed_at FROM activities''')
                db.execute('DROP TABLE activities');db.execute('ALTER TABLE activities_new RENAME TO activities')
                db.execute('CREATE INDEX IF NOT EXISTS idx_activities_status ON activities(status, created_at DESC)')
                db.commit()
            except Exception:
                db.rollback();db.execute('PRAGMA foreign_keys=ON');raise
            db.execute('PRAGMA foreign_keys=ON')
        user_columns={row['name'] for row in db.execute('PRAGMA table_info(users)')}
        if 'phone' not in user_columns:
            db.execute("ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
        request_columns={row['name'] for row in db.execute('PRAGMA table_info(account_requests)')}
        if 'phone' not in request_columns:
            db.execute("ALTER TABLE account_requests ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username COLLATE NOCASE)')
        db.execute("INSERT OR IGNORE INTO org_units(kind,name) VALUES ('general','Genel Merkez')")
        seed = load_seed()
        for p in seed['provinces']:
            db.execute("INSERT OR IGNORE INTO org_units(kind,name,region,unit_type) VALUES ('province',?,?,?)",
                       (p['name'], p['region'], p['type']))
        for name in seed['commissions']:
            db.execute("INSERT OR IGNORE INTO org_units(kind,name) VALUES ('commission',?)", (name,))
        for role, permissions in DEFAULT_ROLE_PERMISSIONS.items():
            for permission in permissions:
                db.execute('INSERT OR IGNORE INTO role_permissions(role,permission) VALUES (?,?)',(role,permission))
        db.execute("DELETE FROM role_permissions WHERE permission='admin.access'")
        db.execute("INSERT OR IGNORE INTO system_settings(key,value) VALUES ('role_permissions_seeded_v2','1')")
        seeded_v3=db.execute("SELECT 1 FROM system_settings WHERE key='role_permissions_seeded_v3'").fetchone()
        if not seeded_v3:
            db.execute("DELETE FROM role_permissions WHERE role='province_president' AND permission='events.create'")
            db.execute("DELETE FROM role_permissions WHERE role='support_agent' AND permission!='support.manage'")
            db.execute("INSERT INTO system_settings(key,value) VALUES ('role_permissions_seeded_v3','1')")
        if not db.execute("SELECT 1 FROM system_settings WHERE key='role_permissions_seeded_v4'").fetchone():
            db.execute("DELETE FROM role_permissions WHERE role IN ('province_president','team_member') AND permission='events.create'")
            db.execute("INSERT INTO system_settings(key,value) VALUES ('role_permissions_seeded_v4','1')")
        root=db.execute("SELECT value FROM system_settings WHERE key='root_admin_user_id'").fetchone()
        if not root:
            candidate=db.execute("SELECT id FROM users WHERE username='Ahes71' COLLATE NOCASE ORDER BY id LIMIT 1").fetchone()
            if not candidate:
                candidate=db.execute("SELECT id FROM users WHERE role='system_admin' ORDER BY id LIMIT 1").fetchone()
            if not candidate:
                candidate=db.execute("SELECT id FROM users WHERE role='general_president' ORDER BY id LIMIT 1").fetchone()
            if candidate:
                db.execute("UPDATE users SET role='system_admin',updated_at=CURRENT_TIMESTAMP WHERE id=?",(candidate['id'],))
                db.execute("INSERT INTO system_settings(key,value) VALUES ('root_admin_user_id',?)",(str(candidate['id']),))
        else:
            db.execute("UPDATE users SET role='system_admin' WHERE id=?",(int(root['value']),))
        db.execute("UPDATE org_units SET leader_user_id=(SELECT id FROM users WHERE org_unit_id=org_units.id AND role IN ('system_admin','general_president','province_president','commission_president') AND status!='disabled' ORDER BY CASE role WHEN 'system_admin' THEN 0 ELSE 1 END,id LIMIT 1) WHERE kind='general'")
        if not db.execute("SELECT 1 FROM system_settings WHERE key='event_review_commission_id'").fetchone():
            event_unit=db.execute("SELECT id FROM org_units WHERE kind='commission' ORDER BY CASE WHEN name LIKE '%Etkinlik%' THEN 0 WHEN name LIKE '%Kampüse Hoş Geldin%' THEN 1 WHEN name LIKE '%Medya%' THEN 2 ELSE 3 END,name LIMIT 1").fetchone()
            if event_unit:db.execute("INSERT INTO system_settings(key,value) VALUES ('event_review_commission_id',?)",(str(event_unit['id']),))
        db.execute('DELETE FROM sessions WHERE expires_at < ?', (int(time.time()),))


def _migrate_users_table(db: sqlite3.Connection) -> None:
    columns={row['name'] for row in db.execute('PRAGMA table_info(users)')}
    table_sql=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()[0]
    has_system_admin="'system_admin'" in table_sql
    root_setting=db.execute("SELECT value FROM system_settings WHERE key='root_admin_user_id'").fetchone()
    root_id=int(root_setting['value']) if root_setting else None
    if root_id is None:
        root=db.execute("SELECT id FROM users WHERE username='Ahes71' COLLATE NOCASE ORDER BY id LIMIT 1").fetchone()
        if not root:root=db.execute("SELECT id FROM users WHERE role='general_president' ORDER BY id LIMIT 1").fetchone()
        root_id=int(root['id']) if root else None
    if not has_system_admin:
        phone_expr='phone' if 'phone' in columns else "''"
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('''CREATE TABLE users_new (
                id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE, password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('system_admin','general_president','province_president','commission_president','team_member','read_only','support_agent')),
                org_unit_id INTEGER REFERENCES org_units(id) ON DELETE SET NULL,
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','invited','disabled')),
                instagram TEXT NOT NULL DEFAULT '', x_profile TEXT NOT NULL DEFAULT '', linkedin TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )''')
            db.execute(f'''INSERT INTO users_new(id,full_name,username,email,password_hash,role,org_unit_id,status,instagram,x_profile,linkedin,phone,created_at,updated_at)
                SELECT id,full_name,username,email,password_hash,
                CASE WHEN id=? THEN 'system_admin' ELSE role END,
                org_unit_id,status,instagram,x_profile,linkedin,{phone_expr},created_at,updated_at FROM users''',(root_id or -1,))
            db.execute('DROP TABLE users')
            db.execute('ALTER TABLE users_new RENAME TO users')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username COLLATE NOCASE)')
            if root_id is not None:
                db.execute("INSERT OR REPLACE INTO system_settings(key,value,updated_at) VALUES ('root_admin_user_id',?,CURRENT_TIMESTAMP)",(str(root_id),))
            db.commit()
        except Exception:
            db.rollback()
            db.execute('PRAGMA foreign_keys=ON')
            raise
        db.execute('PRAGMA foreign_keys=ON')
    elif root_id is not None:
        db.execute("UPDATE users SET role='system_admin' WHERE id=?",(root_id,))
        db.execute("INSERT OR IGNORE INTO system_settings(key,value) VALUES ('root_admin_user_id',?)",(str(root_id),))


def password_digest(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ROUNDS)
    return f'pbkdf2_sha256${PBKDF2_ROUNDS}${salt.hex()}${digest.hex()}'


def password_matches(password: str, encoded: str) -> bool:
    if isinstance(encoded, str) and encoded.startswith(('$2a$', '$2b$', '$2y$')):
        try:
            import bcrypt
            return bcrypt.checkpw(password.encode('utf-8'), encoded.encode('ascii'))
        except (ImportError, ValueError, TypeError):
            return False
    try:
        scheme, rounds, salt_hex, expected = encoded.split('$', 3)
        if scheme != 'pbkdf2_sha256':
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt_hex), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def valid_password(password: str) -> bool:
    return isinstance(password, str) and 12 <= len(password) <= 200 and any(c.isalpha() for c in password) and any(c.isdigit() for c in password)


def clean_text(value, limit: int, required: bool = True) -> str:
    if not isinstance(value, str):
        raise ValueError('Metin alanı geçersiz.')
    value = value.strip()
    if required and not value:
        raise ValueError('Gerekli alan boş bırakılamaz.')
    if len(value) > limit:
        raise ValueError(f'Metin {limit} karakterden kısa olmalı.')
    return value


def ident(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def stamp() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


class Handler(BaseHTTPRequestHandler):
    server_version = 'UniakLocal/1.0'
    sys_version = ''

    def log_message(self, fmt, *args):
        # Keep routine local requests out of the console; errors are logged below.
        if args and str(args[0]).startswith('5'):
            super().log_message(fmt, *args)

    def _headers(self, content_type='application/json; charset=utf-8', length=None):
        self.send_header('Content-Type', content_type)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'strict-origin-when-cross-origin')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'")
        self.send_header('Cache-Control', 'no-store' if content_type.startswith('application/json') else 'no-cache')
        if length is not None:
            self.send_header('Content-Length', str(length))
        origin = self.headers.get('Origin', '').rstrip('/')
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Access-Control-Allow-Credentials', 'true')
            self.send_header('Vary', 'Origin')

    def do_OPTIONS(self):
        origin = self.headers.get('Origin', '').rstrip('/')
        if origin not in ALLOWED_ORIGINS:
            self.send_response(403); self.end_headers(); return
        self.send_response(204)
        self._headers('text/plain; charset=utf-8', 0)
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, PATCH, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-CSRF-Token')
        self.send_header('Access-Control-Max-Age', '600')
        self.end_headers()

    def json_response(self, status: int, payload: dict, extra_headers: list[tuple[str, str]] | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self._headers(length=len(body))
        for key, value in extra_headers or []:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ValueError('İstek boyutu geçersiz.')
        if size <= 0 or size > MAX_BODY:
            raise ValueError('İstek boyutu geçersiz veya çok büyük.')
        try:
            value = json.loads(self.rfile.read(size).decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError('JSON verisi okunamadı.')
        if not isinstance(value, dict):
            raise ValueError('İstek gövdesi JSON nesnesi olmalı.')
        return value

    def current_user(self):
        raw = ''
        cookie_header = self.headers.get('Cookie', '')
        jar = cookies.SimpleCookie()
        try:
            jar.load(cookie_header)
            raw = jar['uniak_session'].value if 'uniak_session' in jar else ''
        except (cookies.CookieError, KeyError):
            raw = ''
        if not raw:
            return None, None
        with connect() as db:
            row = db.execute('''SELECT s.csrf_token,s.expires_at,u.id,u.full_name,u.username,u.email,u.role,u.status,u.org_unit_id,
                o.name AS unit_name,o.kind AS unit_kind,u.instagram,u.x_profile,u.linkedin,u.phone
                FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN org_units o ON o.id=u.org_unit_id
                WHERE s.token_hash=?''', (ident(raw),)).fetchone()
            if not row or row['expires_at'] < int(time.time()) or row['status'] != 'active':
                if row:
                    db.execute('DELETE FROM sessions WHERE token_hash=?', (ident(raw),))
                return None, None
            return dict(row), row['csrf_token']

    def require_user(self, csrf=False):
        user, token = self.current_user()
        if not user:
            self.json_response(401, {'error': 'Oturum açman gerekiyor.'})
            return None
        if csrf and not hmac.compare_digest(self.headers.get('X-CSRF-Token', ''), token or ''):
            self.json_response(403, {'error': 'İstek doğrulanamadı. Sayfayı yenileyip tekrar dene.'})
            return None
        return user

    def has_permission(self,user:dict,permission:str)->bool:
        if self.is_root_admin(user):return True
        if permission=='admin.access':return False
        with connect() as db:
            return bool(db.execute('SELECT 1 FROM role_permissions WHERE role=? AND permission=?',(user.get('role'),permission)).fetchone())

    def permissions_for(self,user:dict)->list[str]:
        if self.is_root_admin(user):return list(PERMISSION_LABELS)
        with connect() as db:
            rows=db.execute('SELECT permission FROM role_permissions WHERE role=? ORDER BY permission',(user.get('role'),)).fetchall()
        return [row['permission'] for row in rows]

    def role_permissions_for(self,role:str)->set[str]:
        with connect() as db:
            rows=db.execute('SELECT permission FROM role_permissions WHERE role=?',(role,)).fetchall()
        return {row['permission'] for row in rows}

    def is_root_admin(self,user:dict)->bool:
        if not user:return False
        with connect() as db:
            root=db.execute("SELECT value FROM system_settings WHERE key='root_admin_user_id'").fetchone()
        return bool(root and str(user.get('id'))==str(root['value']))

    def clean_phone(self,value)->str:
        phone=clean_text(value or '',32,False)
        if phone and not re.fullmatch(r'[0-9+() .-]{7,32}',phone):
            raise ValueError('Telefon numarasını ülke koduyla ve geçerli biçimde yaz.')
        return phone

    def clean_social_link(self,value,network,required=False)->str:
        raw=clean_text(value or '',500,required)
        if not raw:return ''
        try:url=urllib.parse.urlsplit(raw)
        except ValueError:raise ValueError(f'Geçerli bir {network} bağlantısı gir.')
        hosts={'instagram':{'instagram.com','www.instagram.com'},'x':{'x.com','www.x.com','twitter.com','www.twitter.com'}}[network]
        if url.scheme!='https' or (url.hostname or '').lower() not in hosts or url.username or url.password:
            raise ValueError(f'{network} bağlantısı https://{network} alan adından olmalı.')
        if not url.path.strip('/'):
            raise ValueError(f'{network} gönderi veya profil bağlantısını gir.')
        return urllib.parse.urlunsplit((url.scheme,url.netloc,url.path.rstrip('/'),'',''))

    def clean_linkedin_link(self,value)->str:
        raw=clean_text(value or '',500,False)
        if not raw:return ''
        try:url=urllib.parse.urlsplit(raw)
        except ValueError:raise ValueError('Geçerli bir LinkedIn bağlantısı gir.')
        if url.scheme!='https' or (url.hostname or '').lower() not in {'linkedin.com','www.linkedin.com'} or url.username or url.password or not url.path.strip('/'):
            raise ValueError('LinkedIn bağlantısı https://www.linkedin.com alan adından olmalı.')
        return urllib.parse.urlunsplit((url.scheme,url.netloc,url.path.rstrip('/'),'',''))

    def update_profile(self,user,data):
        name=clean_text(data.get('name',user.get('full_name')),100)
        phone=self.clean_phone(data.get('phone',user.get('phone','')))
        instagram=self.clean_social_link(data.get('instagram',user.get('instagram','')),'instagram')
        x_profile=self.clean_social_link(data.get('x',user.get('x_profile','')),'x')
        linkedin=self.clean_linkedin_link(data.get('linkedin',user.get('linkedin','')))
        with connect() as db:
            db.execute("UPDATE users SET full_name=?,phone=?,instagram=?,x_profile=?,linkedin=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                       (name,phone,instagram,x_profile,linkedin,user['id']))
            self.audit(db,user['id'],'update','profile',user['id'])
            row=db.execute("SELECT u.id,u.full_name,u.username,u.email,u.role,u.status,u.org_unit_id,o.name AS unit_name,o.kind AS unit_kind,u.instagram,u.x_profile,u.linkedin,u.phone FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id WHERE u.id=?",(user['id'],)).fetchone()
        self.json_response(200,{'ok':True,'user':self.public_user(dict(row))})

    def update_contact(self,user,uid,data):
        if not self.has_permission(user,'contacts.manage'):
            self.json_response(403,{'error':'Telefon numarası düzenleme yetkin yok.'});return
        phone=self.clean_phone(data.get('phone',''))
        with connect() as db:
            target=db.execute('SELECT role FROM users WHERE id=?',(uid,)).fetchone()
            if not target:self.json_response(404,{'error':'Kişi bulunamadı.'});return
            if target['role']=='system_admin':self.json_response(403,{'error':'Sistem yöneticisi kaydı rehberden düzenlenemez.'});return
            db.execute('UPDATE users SET phone=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(phone,uid))
            self.audit(db,user['id'],'update','contact',uid)
        self.json_response(200,{'ok':True})

    def event_review_commission(self,db):
        setting=db.execute("SELECT value FROM system_settings WHERE key='event_review_commission_id'").fetchone()
        return int(setting['value']) if setting and str(setting['value']).isdigit() else None

    def can_review_activities(self,user,db=None):
        if self.is_root_admin(user):return True
        if not self.has_permission(user,'activities.review'):return False
        if user.get('role')=='general_president':return True
        owned=False
        if db is None:
            with connect() as conn:
                owned=user.get('role')=='commission_president' and (user.get('org_unit_id')==self.event_review_commission(conn) or bool(conn.execute("SELECT 1 FROM activities WHERE status='pending' AND assigned_commission_id=? LIMIT 1",(user.get('org_unit_id'),)).fetchone()))
        else:
            owned=user.get('role')=='commission_president' and (user.get('org_unit_id')==self.event_review_commission(db) or bool(db.execute("SELECT 1 FROM activities WHERE status='pending' AND assigned_commission_id=? LIMIT 1",(user.get('org_unit_id'),)).fetchone()))
        return owned

    def audit(self, db, user_id, action, entity_type, entity_id=''):
        db.execute('INSERT INTO audit_log(actor_id,action,entity_type,entity_id) VALUES (?,?,?,?)',
                   (user_id, action, entity_type, str(entity_id)))

    def notify_users(self, db, audience, kind, target_id, title, body):
        users = db.execute("SELECT id,role,org_unit_id FROM users WHERE status='active'").fetchall()
        target = audience.strip()
        province_name = target.removesuffix(' teşkilatı')
        commission_name = target.removesuffix(' Komisyonu')
        province = db.execute("SELECT id FROM org_units WHERE kind='province' AND name=?", (province_name,)).fetchone()
        commission = db.execute("SELECT id FROM org_units WHERE kind='commission' AND name=?", (commission_name,)).fetchone()
        for person in users:
            include = target in ('Tüm teşkilat','Tüm iller','Genel Merkez')
            include |= target == 'İl başkanları' and person['role'] == 'province_president'
            include |= target == 'Komisyonlar' and person['role'] == 'commission_president'
            include |= target == 'Komisyon başkanları' and person['role'] == 'commission_president'
            include |= target == 'İl başkanları' and person['role'] == 'general_president'
            include |= bool(province and person['org_unit_id'] == province['id'])
            include |= bool(commission and person['org_unit_id'] == commission['id'])
            if include:
                db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',
                           (secrets.token_urlsafe(16), person['id'], title, body, kind, str(target_id)))

    def event_dict(self, db, row, user_id):
        counts = db.execute("SELECT response,COUNT(*) AS n FROM event_responses WHERE event_id=? GROUP BY response", (row['id'],)).fetchall()
        count = {x['response']: x['n'] for x in counts}
        mine = db.execute('SELECT response FROM event_responses WHERE event_id=? AND user_id=?', (row['id'], user_id)).fetchone()
        unit = db.execute('SELECT name FROM org_units WHERE id=?', (row['organizer_unit_id'],)).fetchone() if row['organizer_unit_id'] else None
        return {'id':row['id'],'title':row['title'],'category':row['category'],'date':row['starts_at'],'venue':row['venue'],
                'region':row['audience'],'description':row['description'],'capacity':row['capacity'] or '',
                'organizer':row['organizer'] or (unit['name'] if unit else 'ÜniAK'), 'attendees':count.get('yes',0),
                'declines':count.get('no',0),'response':mine['response'] if mine else None,'example':False,'status':row['status'],'ownerId':row['created_by']}

    def bootstrap(self, user):
        with connect() as db:
            provinces = [dict(r) for r in db.execute("SELECT id,name,region,unit_type FROM org_units WHERE kind='province' ORDER BY name COLLATE NOCASE").fetchall()]
            member_rows = db.execute('''SELECT u.id,u.full_name,u.email,u.role,u.org_unit_id,u.status,u.instagram,u.x_profile,u.linkedin,u.phone,o.name AS unit
                FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id WHERE u.status IN ('active','invited') AND (? OR u.org_unit_id=? OR u.id=?) ORDER BY o.name,u.full_name''',(self.is_root_admin(user) or (self.has_permission(user,'users.view') and user.get('role') not in ('province_president','commission_president','team_member','read_only')),user.get('org_unit_id'),user['id'])).fetchall()
            members=[]
            for m in member_rows:
                members.append({'id':str(m['id']),'name':m['full_name'],'role':{'system_admin':'Sistem Yöneticisi','general_president':'Genel Başkan','province_president':'İl Başkanı','commission_president':'Komisyon Başkanı','team_member':'Ekip Üyesi','read_only':'Salt Okunur','support_agent':'Destek Sorumlusu'}.get(m['role'],m['role']),
                                'unit':m['unit'] or 'Genel Merkez','accountStatus':'Hesap aktif' if m['status']=='active' else 'Davet bekliyor',
                                'instagram':m['instagram'],'x':m['x_profile'],'linkedin':m['linkedin'],
                                **({'email':m['email']} if self.has_permission(user,'users.view') or m['id']==user['id'] else {}),
                                **({'phone':m['phone']} if self.has_permission(user,'contacts.view') or m['id']==user['id'] else {})})
            all_event_rows=db.execute("SELECT * FROM events WHERE status!='cancelled' ORDER BY starts_at").fetchall()
            def audience_visible(audience):
                return self.has_permission(user,'events.manage') or audience in ('Tüm iller','Tüm teşkilat','Genel Merkez') or audience in (user.get('unit_name'),f"{user.get('unit_name')} teşkilatı",f"{user.get('unit_name')} Komisyonu") or audience=='İl başkanları' and user['role'] in ('province_president','general_president') or audience in ('Komisyonlar','Komisyon başkanları') and user['role']=='commission_president'
            events=[self.event_dict(db,row,user['id']) for row in all_event_rows if audience_visible(row['audience'])]
            # Create one in-app reminder per target account once an event is within 24 hours.
            from datetime import datetime, timezone, timedelta
            now=datetime.now(timezone.utc);soon=now+timedelta(hours=24)
            for row in all_event_rows:
                try:
                    start=datetime.fromisoformat(row['starts_at'].replace('Z','+00:00'))
                    if start.tzinfo is None:start=start.replace(tzinfo=timezone.utc)
                    near=now<=start<=soon
                except ValueError:near=False
                if near and audience_visible(row['audience']) and not db.execute("SELECT 1 FROM notifications WHERE user_id=? AND kind='event' AND target_id=? AND title LIKE 'Yaklaşan etkinlik:%'",(user['id'],row['id'])).fetchone():
                    db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',(secrets.token_urlsafe(16),user['id'],f"Yaklaşan etkinlik: {row['title']}",f"{row['starts_at']} · {row['venue']}",'event',row['id']))
            ann_rows=db.execute('SELECT a.id,a.title,a.category,a.body,a.audience,a.pinned,a.created_at AS date,u.full_name AS author FROM announcements a LEFT JOIN users u ON u.id=a.created_by ORDER BY a.pinned DESC,a.created_at DESC').fetchall()
            announcements=[{**dict(a),'pinned':bool(a['pinned']),'example':False} for a in ann_rows if audience_visible(a['audience'])]
            activity_rows=db.execute('''SELECT a.id,o.name AS province,a.title AS type,a.points_requested AS points,
                a.points_approved,a.status,a.created_at,a.occurred_on,a.venue,a.description,a.review_note,a.submitted_by,a.instagram_link,a.x_link,a.assigned_commission_id,c.name AS assigned_commission
                FROM activities a LEFT JOIN org_units o ON o.id=a.province_unit_id LEFT JOIN org_units c ON c.id=a.assigned_commission_id
                ORDER BY a.created_at DESC LIMIT 300''').fetchall()
            reviewer=self.can_review_activities(user,db)
            activities=[{'id':a['id'],'province':a['province'] or 'Genel Merkez','type':a['type'],'points':a['points_approved'] if a['status']=='approved' else None,
                         'status':{'pending':'İnceleniyor','approved':'Onaylandı','rejected':'Reddedildi'}[a['status']], 'time':a['created_at'],'reviewNote':a['review_note'],
                         'eventDate':a['occurred_on'],'venue':a['venue'],'description':a['description'],'instagramLink':a['instagram_link'],'xLink':a['x_link'],'assignedCommission':a['assigned_commission'] or 'Etkinlik Birimi','submittedBy':a['submitted_by']}
                        for a in activity_rows if reviewer or a['submitted_by']==user['id']]
            scores={row['province_unit_id']:row['score'] for row in db.execute("SELECT province_unit_id,SUM(points_approved) AS score FROM activities WHERE status='approved' GROUP BY province_unit_id")}
            from datetime import date
            today=date.today();week_start=today-timedelta(days=today.weekday());month_start=today.replace(day=1)
            weekly={row['province_unit_id']:row['score'] for row in db.execute("SELECT province_unit_id,SUM(points_approved) AS score FROM activities WHERE status='approved' AND occurred_on BETWEEN ? AND ? GROUP BY province_unit_id",(week_start.isoformat(),today.isoformat()))}
            monthly={row['province_unit_id']:row['score'] for row in db.execute("SELECT province_unit_id,SUM(points_approved) AS score FROM activities WHERE status='approved' AND occurred_on BETWEEN ? AND ? GROUP BY province_unit_id",(month_start.isoformat(),today.isoformat()))}
            for province in provinces:
                province['score']=int(scores.get(province['id'],0));province['weeklyScore']=int(weekly.get(province['id'],0));province['monthlyScore']=int(monthly.get(province['id'],0))
            notices=db.execute('SELECT id,title,body,kind,target_id AS target,is_read,created_at AS time FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 100',(user['id'],)).fetchall()
            notifications=[{**dict(n),'read':bool(n['is_read'])} for n in notices]
            support_count=db.execute("SELECT COUNT(*) FROM support_tickets WHERE user_id=? AND status IN ('open','in_progress')",(user['id'],)).fetchone()[0]
            access_requests=[]
            if self.is_root_admin(user):
                access_requests=[dict(r) for r in db.execute('''SELECT id,full_name,username,email,phone,role,unit_name,message,status,review_note,created_at,reviewed_at,user_id
                    FROM account_requests ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,created_at DESC LIMIT 200''')]
            commission_names=[r['name'] for r in db.execute("SELECT name FROM org_units WHERE kind='commission' ORDER BY name COLLATE NOCASE")]
            return {'user':self.public_user(user),'provinces':[dict(p) for p in provinces],'commissions':commission_names,'members':members,
                    'events':events,'announcements':announcements,'activities':activities,'notifications':notifications,'supportOpenCount':support_count,
                    'accessRequests':access_requests,'provinceCollaborations':self.province_collaboration_rows(db,user),'permissions':self.permissions_for(user)}

    def province_collaboration_rows(self, db, user):
        rows=db.execute('''SELECT c.id,c.title,c.category,c.description,c.status,c.created_at,c.created_by,
                o.id AS province_id,o.name AS province,o.region,u.full_name AS author
            FROM province_collaborations c JOIN org_units o ON o.id=c.province_unit_id
            JOIN users u ON u.id=c.created_by
            WHERE c.status='open' OR c.created_by=? ORDER BY c.created_at DESC LIMIT 100''',(user['id'],)).fetchall()
        output=[]
        for row in rows:
            replies=db.execute('''SELECT r.id,r.message,r.created_at,r.province_unit_id,u.id AS user_id,u.full_name AS author,o.name AS province
                FROM province_collaboration_replies r JOIN users u ON u.id=r.created_by
                JOIN org_units o ON o.id=r.province_unit_id WHERE r.collaboration_id=? ORDER BY r.created_at''',(row['id'],)).fetchall()
            output.append({**dict(row),'replies':[dict(reply) for reply in replies],
                'myReply':next((dict(reply) for reply in replies if reply['province_unit_id']==user.get('org_unit_id')),None),
                'replyCount':len(replies)})
        return output

    def list_province_collaborations(self, user):
        with connect() as db: rows=self.province_collaboration_rows(db,user)
        self.json_response(200,{'collaborations':rows})

    def create_province_collaboration(self, user, data):
        if not self.has_permission(user,'collaborations.create') or user.get('unit_kind')!='province':
            self.json_response(403,{'error':'İş birliği çağrısı yalnızca il teşkilatı hesabından açılabilir.'});return
        title=clean_text(data.get('title'),120)
        category=clean_text(data.get('category'),40)
        description=clean_text(data.get('description'),1200)
        if category not in ('Ortak etkinlik','Deneyim paylaşımı','Eğitim','Sosyal sorumluluk','Kampüs çalışması'):
            raise ValueError('İş birliği konusu geçersiz.')
        with connect() as db:
            active=db.execute("SELECT id FROM org_units WHERE id=? AND kind='province'",(user['org_unit_id'],)).fetchone()
            if not active:raise ValueError('İl teşkilatı bulunamadı.')
            cid=secrets.token_urlsafe(16)
            db.execute('INSERT INTO province_collaborations(id,province_unit_id,created_by,title,category,description) VALUES (?,?,?,?,?,?)',
                (cid,active['id'],user['id'],title,category,description))
            teams=db.execute("SELECT id FROM users WHERE status='active' AND org_unit_id!=? AND role IN ('province_president','team_member')",(active['id'],)).fetchall()
            for team in teams:
                db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',
                    (secrets.token_urlsafe(16),team['id'],'Yeni iller arası iş birliği çağrısı',f"{user['unit_name']} · {title}",'system',cid))
            self.audit(db,user['id'],'create','province_collaboration',cid)
        self.json_response(201,{'id':cid})

    def reply_province_collaboration(self, user, cid, data):
        if not self.has_permission(user,'collaborations.create') or user.get('unit_kind')!='province':
            self.json_response(403,{'error':'Yanıt yalnızca il teşkilatı hesabından gönderilebilir.'});return
        message=clean_text(data.get('message'),800)
        with connect() as db:
            post=db.execute('SELECT * FROM province_collaborations WHERE id=?',(cid,)).fetchone()
            if not post:self.json_response(404,{'error':'İş birliği çağrısı bulunamadı.'});return
            if post['status']!='open':self.json_response(409,{'error':'Bu iş birliği çağrısı kapatılmış.'});return
            if post['province_unit_id']==user['org_unit_id']:self.json_response(400,{'error':'Kendi ilinin çağrısına yanıt veremezsin.'});return
            rid=secrets.token_urlsafe(16)
            db.execute('''INSERT INTO province_collaboration_replies(id,collaboration_id,province_unit_id,created_by,message)
                VALUES (?,?,?,?,?) ON CONFLICT(collaboration_id,province_unit_id) DO UPDATE SET
                id=excluded.id,created_by=excluded.created_by,message=excluded.message,created_at=CURRENT_TIMESTAMP''',
                (rid,cid,user['org_unit_id'],user['id'],message))
            author=db.execute("SELECT id FROM users WHERE org_unit_id=? AND status='active' AND role IN ('province_president','team_member')",(post['province_unit_id'],)).fetchall()
            for person in author:
                if person['id']!=user['id']:
                    db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',
                        (secrets.token_urlsafe(16),person['id'],'İş birliği çağrına yanıt geldi',f"{user['unit_name']} · {post['title']}",'system',cid))
            self.audit(db,user['id'],'reply','province_collaboration',cid)
        self.json_response(201,{'ok':True})

    def update_province_collaboration(self, user, cid, data):
        status=data.get('status')
        if status not in ('open','closed'):raise ValueError('İş birliği durumu geçersiz.')
        with connect() as db:
            post=db.execute('SELECT * FROM province_collaborations WHERE id=?',(cid,)).fetchone()
            if not post:self.json_response(404,{'error':'İş birliği çağrısı bulunamadı.'});return
            if post['created_by']!=user['id'] and not self.has_permission(user,'collaborations.manage'):
                self.json_response(403,{'error':'Bu çağrıyı yalnızca oluşturan kişi kapatabilir.'});return
            db.execute('UPDATE province_collaborations SET status=? WHERE id=?',(status,cid))
            self.audit(db,user['id'],status,'province_collaboration',cid)
        self.json_response(200,{'ok':True})

    def public_user(self, user):
        return {'id':user['id'],'name':user['full_name'],'username':user['username'],'email':user['email'],'role':user['role'],'unit':user.get('unit_name') or 'Genel Merkez',
                'unitKind':user.get('unit_kind'),'instagram':user.get('instagram') or '','x':user.get('x_profile') or '', 'linkedin':user.get('linkedin') or '',
                'phone':user.get('phone') or '', 'isRootAdmin':self.is_root_admin(user)}

    def do_GET(self):
        path=urllib.parse.urlsplit(self.path).path
        if path.startswith('/api/'):
            self.api_get(path)
        else:
            self.static_file(path)

    def do_POST(self): self.api_write('POST')
    def do_PUT(self): self.api_write('PUT')
    def do_PATCH(self): self.api_write('PATCH')
    def do_DELETE(self): self.api_write('DELETE')

    def api_get(self, path):
        if path=='/api/setup-status':
            with connect() as db:
                total=db.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            self.json_response(200,{'setupRequired':total==0,'setupTokenRequired':bool(os.environ.get('UNIAK_SETUP_TOKEN'))}); return
        if path=='/api/session':
            user,csrf=self.current_user()
            if not user:
                with connect() as db: empty=db.execute('SELECT COUNT(*) FROM users').fetchone()[0]==0
                self.json_response(401,{'error':'Oturum açman gerekiyor.','setupRequired':empty}); return
            self.json_response(200,{'user':self.public_user(user),'csrf':csrf}); return
        if path=='/api/access-options':
            with connect() as db:
                units=[dict(r) for r in db.execute("SELECT kind,name FROM org_units WHERE kind IN ('province','commission','general') ORDER BY kind,name COLLATE NOCASE")]
            self.json_response(200,{'units':units});return
        user=self.require_user()
        if not user:return
        if path=='/api/bootstrap':
            self.json_response(200,self.bootstrap(user));return
        if path=='/api/permissions':
            if not self.is_root_admin(user):self.json_response(403,{'error':'Bu yönetim alanı yalnızca sistem yöneticisine açıktır.'});return
            with connect() as db:
                matrix={role:[] for role in ROLES}
                for row in db.execute('SELECT role,permission FROM role_permissions ORDER BY role,permission'):
                    if row['role'] in matrix:matrix[row['role']].append(row['permission'])
                commissions=[dict(r) for r in db.execute("SELECT id,name FROM org_units WHERE kind='commission' ORDER BY name COLLATE NOCASE")]
                reviewer_id=self.event_review_commission(db)
            self.json_response(200,{'roles':list(ROLES),'labels':PERMISSION_LABELS,'matrix':matrix,'commissions':commissions,'eventReviewCommissionId':reviewer_id});return
        if path=='/api/province-collaborations':
            self.list_province_collaborations(user);return
        if path=='/api/support/tickets':
            self.list_tickets(user);return
        if path=='/api/users':
            if not self.has_permission(user,'users.view'):self.json_response(403,{'error':'Hesap listesini görüntüleme yetkin yok.'});return
            global_scope=self.is_root_admin(user) or user.get('role') not in ('province_president','commission_president','team_member','read_only')
            with connect() as db:
                query='''SELECT u.id,u.full_name,u.username,u.email,u.role,u.status,u.instagram,u.x_profile,u.linkedin,u.phone,o.name AS unit
                    FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id'''
                if not global_scope:
                    query+=' WHERE u.org_unit_id=? OR u.id=?'
                    rows=db.execute(query+' ORDER BY o.name,u.full_name',(user.get('org_unit_id'),user['id'])).fetchall()
                else:
                    rows=db.execute(query+' ORDER BY o.name,u.full_name').fetchall()
            users=[dict(r) for r in rows]
            if not self.has_permission(user,'contacts.view'):
                for row in users:row.pop('phone',None)
            self.json_response(200,{'users':users});return
        if path=='/api/contacts':
            if not self.has_permission(user,'contacts.view'):self.json_response(403,{'error':'Telefon rehberini görüntüleme yetkin yok.'});return
            with connect() as db:
                rows=db.execute('''SELECT u.id,u.full_name,u.username,u.role,u.phone,o.name AS unit
                    FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id
                    WHERE u.status='active' AND u.role IN ('system_admin','general_president','province_president','commission_president')
                    ORDER BY CASE u.role WHEN 'system_admin' THEN 0 WHEN 'general_president' THEN 1 WHEN 'province_president' THEN 2 ELSE 3 END,o.name,u.full_name''').fetchall()
            self.json_response(200,{'contacts':[dict(r) for r in rows]});return
        if path.startswith('/api/users/'):
            if not self.has_permission(user,'users.view'):self.json_response(403,{'error':'Hesapları görüntüleme yetkin yok.'});return
            uid=path.rsplit('/',1)[-1]
            with connect() as db:
                row=db.execute('''SELECT u.id,u.full_name,u.username,u.email,u.role,u.status,u.org_unit_id,u.instagram,u.x_profile,u.linkedin,u.phone,o.name AS unit
                    FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id WHERE u.id=?''',(uid,)).fetchone()
            if not row or (user.get('role') in ('province_president','commission_president','team_member','read_only') and row['org_unit_id']!=user.get('org_unit_id') and str(row['id'])!=str(user['id'])):
                self.json_response(404,{'error':'Hesap bulunamadı.'});return
            payload=dict(row)
            if not self.has_permission(user,'contacts.view'):payload.pop('phone',None)
            self.json_response(200,{'user':payload});return
        if path=='/api/access-requests':
            if not self.is_root_admin(user):self.json_response(403,{'error':'Başvuruları yalnızca sistem yöneticisi inceleyebilir.'});return
            with connect() as db:
                rows=db.execute('''SELECT id,full_name,username,email,phone,role,unit_name,message,status,review_note,created_at,reviewed_at,user_id
                    FROM account_requests ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,created_at DESC LIMIT 200''').fetchall()
            self.json_response(200,{'requests':[dict(r) for r in rows]});return
        self.json_response(404,{'error':'API adresi bulunamadı.'})

    def api_write(self, method):
        path=urllib.parse.urlsplit(self.path).path
        try:
            data=self.read_json()
            if path=='/api/setup' and method=='POST': self.setup_initial_admin(data);return
            if path=='/api/login' and method=='POST': self.login(data);return
            if path=='/api/invites/accept' and method=='POST': self.accept_invite(data);return
            if path=='/api/access-requests' and method=='POST': self.request_access(data);return
            user=self.require_user(csrf=True)
            if not user:return
            if path=='/api/logout' and method=='POST': self.logout();return
            if path=='/api/profile' and method=='PATCH': self.update_profile(user,data);return
            if path=='/api/province-collaborations' and method=='POST': self.create_province_collaboration(user,data);return
            if path.startswith('/api/province-collaborations/') and path.endswith('/replies') and method=='POST': self.reply_province_collaboration(user,path.split('/')[-2],data);return
            if path.startswith('/api/province-collaborations/') and method=='PATCH': self.update_province_collaboration(user,path.rsplit('/',1)[-1],data);return
            if path=='/api/users' and method=='POST': self.create_user(user,data);return
            if path.startswith('/api/users/') and method=='PATCH': self.update_user(user,path.rsplit('/',1)[-1],data);return
            if path=='/api/permissions' and method=='PUT': self.save_permissions(user,data);return
            if path.startswith('/api/contacts/') and method=='PATCH': self.update_contact(user,path.rsplit('/',1)[-1],data);return
            if path.startswith('/api/access-requests/') and path.endswith('/review') and method=='POST': self.review_access_request(user,path.split('/')[-2],data);return
            if path=='/api/commissions' and method=='POST': self.create_commission(user,data);return
            if path.startswith('/api/commissions/') and method in ('PATCH','DELETE'): self.manage_commission(user,urllib.parse.unquote(path.rsplit('/',1)[-1]),data,method);return
            if path=='/api/events' and method=='POST': self.create_event(user,data);return
            if path.startswith('/api/events/') and path.endswith('/rsvp') and method=='POST': self.rsvp_event(user,path.split('/')[-2],data);return
            if path.startswith('/api/events/') and method=='PUT': self.update_event(user,path.rsplit('/',1)[-1],data);return
            if path=='/api/announcements' and method=='POST': self.create_announcement(user,data);return
            if path=='/api/activities' and method=='POST': self.create_activity(user,data);return
            if path=='/api/activities/review' and method=='POST': self.review_activity(user,data);return
            if path.startswith('/api/notifications/') and path.endswith('/read') and method=='POST': self.read_notification(user,path.split('/')[-2]);return
            if path=='/api/notifications/read-all' and method=='POST': self.read_all_notifications(user);return
            if path=='/api/support/tickets' and method=='POST': self.create_ticket(user,data);return
            if path.startswith('/api/support/tickets/') and path.endswith('/messages') and method=='POST': self.reply_ticket(user,path.split('/')[-2],data);return
            if path.startswith('/api/support/tickets/') and method=='PATCH': self.update_ticket(user,path.rsplit('/',1)[-1],data);return
            self.json_response(404,{'error':'API adresi bulunamadı.'})
        except ValueError as exc:
            self.json_response(400,{'error':str(exc)})
        except sqlite3.IntegrityError as exc:
            message='Bu kayıt daha önce eklenmiş veya seçilen görev dolu.'
            self.json_response(409,{'error':message})
        except Exception as exc:
            if getattr(exc, 'sqlstate', None) in ('23502', '23503', '23505', '23514'):
                self.json_response(409,{'error':'Bu kayıt zaten mevcut veya ilişkili alanlar geçersiz.'});return
            print(f'[ÜniAK] {type(exc).__name__}: {exc}')
            self.json_response(500,{'error':'Sunucuda beklenmeyen bir hata oluştu.'})

    def setup_initial_admin(self, data):
        setup_token=os.environ.get('UNIAK_SETUP_TOKEN','')
        if setup_token:
            if not hmac.compare_digest(str(data.get('setupToken','')),setup_token):
                self.json_response(403,{'error':'İlk kurulum anahtarı hatalı.'});return
        elif self.client_address[0] not in ('127.0.0.1','::1'):
            self.json_response(403,{'error':'Bulut ilk kurulumu için yönetim panelinde UNIAK_SETUP_TOKEN ayarlanmalı.'});return
        name=clean_text(data.get('name'),100)
        username=clean_text(data.get('username'),40)
        if not re.fullmatch(r'[A-Za-z0-9_.-]{3,40}',username):raise ValueError('Kullanıcı adı 3–40 karakter olmalı; harf, rakam, nokta, tire veya alt çizgi içerebilir.')
        if username.casefold()!='ahes71':raise ValueError('İlk sistem yöneticisi kullanıcı adı Ahes71 olmalı.')
        email=clean_text(data.get('email'),254).lower()
        password=data.get('password','')
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):raise ValueError('Geçerli bir e-posta adresi gir.')
        if not valid_password(password):raise ValueError('Şifre en az 12 karakter olmalı ve harf ile rakam içermeli.')
        phone=self.clean_phone(data.get('phone',''))
        if not phone:raise ValueError('Telefon numarası zorunludur.')
        with connect() as db:
            if db.execute('SELECT COUNT(*) FROM users').fetchone()[0]:
                self.json_response(409,{'error':'İlk kurulum zaten tamamlanmış.'});return
            unit=db.execute("SELECT id FROM org_units WHERE kind='general' AND name='Genel Merkez'").fetchone()
            cur=db.execute("INSERT INTO users(full_name,username,email,password_hash,role,org_unit_id,status,phone) VALUES (?,?,?,?,'system_admin',?,'active',?)",
                            (name,username,email,password_digest(password),unit['id'],phone))
            user_id=cur.lastrowid
            db.execute("INSERT OR REPLACE INTO system_settings(key,value,updated_at) VALUES ('root_admin_user_id',?,CURRENT_TIMESTAMP)",(str(user_id),))
            db.execute('UPDATE org_units SET leader_user_id=? WHERE id=?',(user_id,unit['id']))
            self.audit(db,user_id,'initial_setup','user',user_id)
            user=db.execute('''SELECT u.*,o.name AS unit_name,o.kind AS unit_kind FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id WHERE u.id=?''',(user_id,)).fetchone()
            self.create_session(db,user_id)
            cookie=self.session_cookie
        self.json_response(201,{'user':self.public_user(dict(user)),'csrf':self.csrf_token},[('Set-Cookie',cookie)])

    def create_session(self, db, user_id):
        raw=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(32); now=int(time.time())
        db.execute('INSERT INTO sessions(token_hash,user_id,csrf_token,created_at,expires_at) VALUES (?,?,?,?,?)',
                   (ident(raw),user_id,csrf,now,now+SESSION_SECONDS))
        secure='; Secure' if ALLOWED_ORIGINS or self.headers.get('X-Forwarded-Proto','').lower()=='https' else ''
        same_site='None' if ALLOWED_ORIGINS else 'Strict'
        self.session_cookie=f'uniak_session={raw}; Path=/; HttpOnly; SameSite={same_site}; Max-Age={SESSION_SECONDS}{secure}'
        self.csrf_token=csrf

    def login(self,data):
        email=clean_text(data.get('email'),254).lower(); password=data.get('password','')
        key=f'{self.client_address[0]}:{email}'; now=time.time()
        failures=[x for x in LOGIN_FAILURES.get(key,[]) if now-x<900]
        if len(failures)>=8:
            LOGIN_FAILURES[key]=failures
            self.json_response(429,{'error':'Çok fazla başarısız deneme. 15 dakika sonra tekrar dene.'});return
        with connect() as db:
            row=db.execute('''SELECT u.*,o.name AS unit_name,o.kind AS unit_kind FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id WHERE u.email=? COLLATE NOCASE OR u.username=? COLLATE NOCASE''',(email,email)).fetchone()
            ok=bool(row and row['status']=='active' and password_matches(password,row['password_hash']))
            db.execute('INSERT INTO login_attempts(identity,remote_ip,succeeded,attempted_at) VALUES (?,?,?,?)',(email,self.client_address[0],int(ok),int(now)))
            if not ok:
                LOGIN_FAILURES[key]=failures+[now]
                self.json_response(401,{'error':'E-posta veya şifre hatalı.'});return
            LOGIN_FAILURES.pop(key,None);self.create_session(db,row['id']);self.audit(db,row['id'],'login','session')
            payload={'user':self.public_user(dict(row)),'csrf':self.csrf_token};cookie=self.session_cookie
        self.json_response(200,payload,[('Set-Cookie',cookie)])

    def request_access(self,data):
        ip=self.client_address[0];now=time.time();recent=[x for x in ACCESS_REQUESTS.get(ip,[]) if now-x<3600]
        if len(recent)>=3:
            ACCESS_REQUESTS[ip]=recent;self.json_response(429,{'error':'Bu cihazdan çok sayıda başvuru gönderildi. Daha sonra tekrar dene.'});return
        ACCESS_REQUESTS[ip]=recent+[now]
        if clean_text(data.get('website',''),120,False):
            self.json_response(201,{'ok':True,'message':'Başvurun Genel Merkeze iletildi.'});return
        name=clean_text(data.get('name'),100);username=clean_text(data.get('username'),40);email=clean_text(data.get('email'),254).lower()
        role=clean_text(data.get('role'),40);unit_name=clean_text(data.get('unit'),100);message=clean_text(data.get('message',''),500,False);phone=self.clean_phone(data.get('phone',''))
        if not phone:raise ValueError('Başvuru için telefon numarası zorunludur.')
        if not re.fullmatch(r'[A-Za-z0-9_.-]{3,40}',username):raise ValueError('Kullanıcı adı 3–40 karakter olmalı; harf, rakam, nokta, tire veya alt çizgi içerebilir.')
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):raise ValueError('Geçerli bir e-posta adresi gir.')
        if role not in ('province_president','commission_president','team_member','read_only'):raise ValueError('Başvurulan görev geçersiz.')
        with connect() as db:
            expected={'province_president':'province','commission_president':'commission'}.get(role)
            if expected:
                unit=db.execute('SELECT id FROM org_units WHERE name=? AND kind=?',(unit_name,expected)).fetchone()
            else:
                unit=db.execute("SELECT id FROM org_units WHERE name=? AND kind IN ('general','province','commission') ORDER BY CASE kind WHEN 'general' THEN 0 WHEN 'province' THEN 1 ELSE 2 END LIMIT 1",(unit_name,)).fetchone()
            if not unit:raise ValueError('Seçilen görev alanı bulunamadı veya bu görev için uygun değil.')
            if db.execute('SELECT 1 FROM users WHERE email=? COLLATE NOCASE OR username=? COLLATE NOCASE',(email,username)).fetchone():
                raise ValueError('Bu e-posta veya kullanıcı adıyla kayıtlı bir hesap var. Genel Merkezle iletişime geç.')
            if db.execute("SELECT 1 FROM account_requests WHERE status='pending' AND (email=? COLLATE NOCASE OR username=? COLLATE NOCASE)",(email,username)).fetchone():
                raise ValueError('Bu bilgilerle bekleyen bir başvuru zaten var.')
            request_id=secrets.token_urlsafe(18)
            db.execute('INSERT INTO account_requests(id,full_name,username,email,phone,role,unit_name,message) VALUES (?,?,?,?,?,?,?,?)',
                       (request_id,name,username,email,phone,role,unit_name,message))
            admins=db.execute("SELECT id FROM users WHERE role IN ('system_admin','general_president') AND status='active'").fetchall()
            role_label={'province_president':'İl Başkanı','commission_president':'Komisyon Başkanı','team_member':'Ekip Üyesi','read_only':'Salt Okunur'}[role]
            for admin in admins:
                db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',
                           (secrets.token_urlsafe(16),admin['id'],'Yeni hesap başvurusu',f'{name} · {role_label} · {unit_name}','system',request_id))
        self.json_response(201,{'ok':True,'message':'Başvurun Genel Merkeze iletildi. Onaylanırsa davet bağlantısı sana Genel Merkez tarafından iletilir.'})

    def review_access_request(self,user,request_id,data):
        if not self.is_root_admin(user):self.json_response(403,{'error':'Başvuruları yalnızca sistem yöneticisi onaylayabilir.'});return
        decision=clean_text(data.get('decision'),20);note=clean_text(data.get('note',''),500,False)
        if decision not in ('approved','rejected'):raise ValueError('Başvuru kararı geçersiz.')
        with connect() as db:
            request=db.execute("SELECT * FROM account_requests WHERE id=? AND status='pending'",(request_id,)).fetchone()
            if not request:self.json_response(404,{'error':'Bekleyen başvuru bulunamadı.'});return
            now=stamp();user_id=None;invite_url=''
            if decision=='approved':
                if db.execute('SELECT 1 FROM users WHERE email=? COLLATE NOCASE OR username=? COLLATE NOCASE',(request['email'],request['username'])).fetchone():
                    self.json_response(409,{'error':'Bu başvurunun e-posta adresi veya kullanıcı adı artık kullanımda.'});return
                expected={'province_president':'province','commission_president':'commission'}.get(request['role'])
                if expected:
                    unit=db.execute('SELECT * FROM org_units WHERE name=? AND kind=?',(request['unit_name'],expected)).fetchone()
                else:
                    unit=db.execute("SELECT * FROM org_units WHERE name=? AND kind IN ('general','province','commission') ORDER BY CASE kind WHEN 'general' THEN 0 WHEN 'province' THEN 1 ELSE 2 END LIMIT 1",(request['unit_name'],)).fetchone()
                if not unit:self.json_response(409,{'error':'Başvurudaki birim artık bulunamıyor.'});return
                if request['role'] in ('province_president','commission_president') and db.execute("SELECT 1 FROM users WHERE org_unit_id=? AND role=? AND status!='disabled'",(unit['id'],request['role'])).fetchone():
                    self.json_response(409,{'error':'Bu birimde zaten aktif veya davet edilmiş bir başkan var.'});return
                invitation=secrets.token_urlsafe(32)
                cur=db.execute("INSERT INTO users(full_name,username,email,password_hash,role,org_unit_id,status,phone) VALUES (?,?,?,?,?,?,'invited',?)",
                               (request['full_name'],request['username'],request['email'],password_digest(secrets.token_urlsafe(40)),request['role'],unit['id'],request['phone']))
                user_id=cur.lastrowid;db.execute('INSERT INTO invite_tokens(token_hash,user_id,expires_at) VALUES (?,?,?)',(ident(invitation),user_id,int(time.time())+7*86400))
                if request['role'] in ('province_president','commission_president'):db.execute('UPDATE org_units SET leader_user_id=? WHERE id=?',(user_id,unit['id']))
                invite_url=f'/giris.html?invite={urllib.parse.quote(invitation)}'
                self.audit(db,user['id'],'approve_access_request','user',user_id)
            else:self.audit(db,user['id'],'reject_access_request','account_request',request_id)
            db.execute('UPDATE account_requests SET status=?,review_note=?,reviewed_by=?,user_id=?,reviewed_at=? WHERE id=?',
                       (decision,note,user['id'],user_id,now,request_id))
        self.json_response(200,{'ok':True,'decision':decision,'inviteUrl':invite_url,'expiresInDays':7 if invite_url else 0})

    def accept_invite(self,data):
        token=clean_text(data.get('token'),200); password=data.get('password','')
        if not valid_password(password):raise ValueError('Yeni şifre en az 12 karakter olmalı ve harf ile rakam içermeli.')
        with connect() as db:
            invite=db.execute('SELECT * FROM invite_tokens WHERE token_hash=? AND used_at IS NULL AND expires_at>?',(ident(token),int(time.time()))).fetchone()
            if not invite:self.json_response(400,{'error':'Davet bağlantısı geçersiz veya süresi dolmuş.'});return
            db.execute("UPDATE users SET password_hash=?,status='active',updated_at=CURRENT_TIMESTAMP WHERE id=?",(password_digest(password),invite['user_id']))
            db.execute('UPDATE invite_tokens SET used_at=? WHERE token_hash=?',(int(time.time()),ident(token)))
            user=db.execute('''SELECT u.*,o.name AS unit_name,o.kind AS unit_kind FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id WHERE u.id=?''',(invite['user_id'],)).fetchone()
            self.create_session(db,user['id']);self.audit(db,user['id'],'invite_accepted','user',user['id']);cookie=self.session_cookie
            payload={'user':self.public_user(dict(user)),'csrf':self.csrf_token}
        self.json_response(200,payload,[('Set-Cookie',cookie)])

    def logout(self):
        user,_=self.current_user(); raw='';jar=cookies.SimpleCookie();jar.load(self.headers.get('Cookie',''))
        if 'uniak_session' in jar:raw=jar['uniak_session'].value
        with connect() as db:
            if raw:db.execute('DELETE FROM sessions WHERE token_hash=?',(ident(raw),))
            if user:self.audit(db,user['id'],'logout','session')
        self.json_response(200,{'ok':True},[('Set-Cookie','uniak_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0')])

    def create_user(self,user,data):
        if not self.has_permission(user,'users.invite'):self.json_response(403,{'error':'Üye davet etme yetkin yok.'});return
        name=clean_text(data.get('name'),100);username=clean_text(data.get('username'),40);email=clean_text(data.get('email'),254).lower();role=clean_text(data.get('role'),40)
        if not re.fullmatch(r'[A-Za-z0-9_.-]{3,40}',username):raise ValueError('Kullanıcı adı 3–40 karakter olmalı; harf, rakam, nokta, tire veya alt çizgi içerebilir.')
        unit_name=clean_text(data.get('unit'),100);allowed={'general_president','province_president','commission_president','team_member','read_only','support_agent'}
        if role not in allowed:raise ValueError('Görev seçimi geçersiz.')
        if role=='general_president' and not self.is_root_admin(user):
            self.json_response(403,{'error':'Genel Başkan hesabını yalnızca sistem yöneticisi oluşturabilir.'});return
        if not self.is_root_admin(user) and not self.role_permissions_for(role).issubset(set(self.permissions_for(user))):
            self.json_response(403,{'error':'Kendi yetki düzeyini aşan bir göreve hesap davet edemezsin.'});return
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):raise ValueError('Geçerli bir e-posta adresi gir.')
        if role=='general_president' and unit_name!='Genel Merkez':raise ValueError('Genel Başkan görevi Genel Merkez birimine atanmalı.')
        with connect() as db:
            expected_kind={'province_president':'province','commission_president':'commission','general_president':'general'}.get(role)
            if expected_kind:
                unit=db.execute('SELECT * FROM org_units WHERE name=? AND kind=?',(unit_name,expected_kind)).fetchone()
            else:
                unit=db.execute("SELECT * FROM org_units WHERE name=? AND kind IN ('general','province','commission') ORDER BY CASE kind WHEN 'general' THEN 0 WHEN 'province' THEN 1 ELSE 2 END LIMIT 1",(unit_name,)).fetchone()
            if not unit:raise ValueError('Görev birimi bulunamadı.')
            if not self.is_root_admin(user) and user.get('role') in ('province_president','commission_president','team_member','read_only') and unit['id']!=user.get('org_unit_id'):
                self.json_response(403,{'error':'Yalnızca kendi organizasyon birimine hesap davet edebilirsin.'});return
            if role in ('general_president','province_president','commission_president') and db.execute("SELECT 1 FROM users WHERE org_unit_id=? AND role=? AND status!='disabled'",(unit['id'],role)).fetchone():
                raise ValueError('Bu görev alanında zaten bir başkan hesabı var.')
            invitation=secrets.token_urlsafe(32)
            cur=db.execute("INSERT INTO users(full_name,username,email,password_hash,role,org_unit_id,status,instagram,x_profile,linkedin,phone) VALUES (?,?,?,?,?,?,'invited',?,?,?,?)",
                           (name,username,email,password_digest(secrets.token_urlsafe(40)),role,unit['id'],clean_text(data.get('instagram',''),100,False),clean_text(data.get('x',''),100,False),clean_text(data.get('linkedin',''),300,False),self.clean_phone(data.get('phone',''))))
            uid=cur.lastrowid;db.execute('INSERT INTO invite_tokens(token_hash,user_id,expires_at) VALUES (?,?,?)',(ident(invitation),uid,int(time.time())+7*86400))
            if role in ('general_president','province_president','commission_president'):db.execute('UPDATE org_units SET leader_user_id=? WHERE id=?',(uid,unit['id']))
            self.audit(db,user['id'],'create_invite','user',uid)
        self.json_response(201,{'id':uid,'inviteUrl':f'/giris.html?invite={urllib.parse.quote(invitation)}','inviteToken':invitation,'expiresInDays':7})

    def create_commission(self,user,data):
        if not self.has_permission(user,'commissions.manage'):self.json_response(403,{'error':'Komisyon yönetme yetkin yok.'});return
        name=clean_text(data.get('name'),100)
        with connect() as db:
            db.execute("INSERT INTO org_units(kind,name) VALUES ('commission',?)",(name,));self.audit(db,user['id'],'create','commission',name)
        self.json_response(201,{'name':name})

    def save_permissions(self,user,data):
        if not self.is_root_admin(user):self.json_response(403,{'error':'Yetkileri yalnızca sistem yöneticisi değiştirebilir.'});return
        matrix=data.get('matrix')
        if not isinstance(matrix,dict):raise ValueError('Yetki listesi okunamadı.')
        normalized={}
        for role in ROLES:
            values=matrix.get(role,[])
            if not isinstance(values,list) or any(not isinstance(p,str) or p not in PERMISSION_LABELS or p=='admin.access' for p in values):
                raise ValueError('Yetki seçimi geçersiz.')
            normalized[role]=set(values)
        with connect() as db:
            db.execute('DELETE FROM role_permissions')
            for role,permissions in normalized.items():
                db.executemany('INSERT INTO role_permissions(role,permission) VALUES (?,?)',[(role,p) for p in sorted(permissions)])
            reviewer_id=data.get('eventReviewCommissionId')
            if reviewer_id in ('',None):
                raise ValueError('Etkinlik başvurularını yönetecek komisyonu seç.')
            if not str(reviewer_id).isdigit() or not db.execute("SELECT 1 FROM org_units WHERE id=? AND kind='commission'",(int(reviewer_id),)).fetchone():
                raise ValueError('Etkinlik değerlendirme komisyonu geçersiz.')
            db.execute("INSERT INTO system_settings(key,value,updated_at) VALUES ('event_review_commission_id',?,CURRENT_TIMESTAMP) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=CURRENT_TIMESTAMP",(str(int(reviewer_id)),))
            self.audit(db,user['id'],'update','role_permissions','all')
            self.audit(db,user['id'],'assign','event_review_commission',reviewer_id)
        self.json_response(200,{'ok':True})

    def update_user(self,user,uid,data):
        if not self.has_permission(user,'users.manage'):self.json_response(403,{'error':'Hesap düzenleme yetkin yok.'});return
        name=clean_text(data.get('name'),100);username=clean_text(data.get('username'),40);email=clean_text(data.get('email'),254).lower();role=clean_text(data.get('role'),40)
        unit_name=clean_text(data.get('unit'),100);status=data.get('status')
        allowed={'general_president','province_president','commission_president','team_member','read_only','support_agent'}
        if role not in allowed:raise ValueError('Görev seçimi geçersiz.')
        if not re.fullmatch(r'[A-Za-z0-9_.-]{3,40}',username):raise ValueError('Kullanıcı adı 3–40 karakter olmalı; harf, rakam, nokta, tire veya alt çizgi içerebilir.')
        if status not in ('active','invited','disabled'):raise ValueError('Hesap durumu geçersiz.')
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):raise ValueError('Geçerli bir e-posta adresi gir.')
        if uid==str(user['id']) and (role!='general_president' or status!='active' or unit_name!='Genel Merkez'):
            raise ValueError('Kendi Genel Başkan hesabını devre dışı bırakamaz veya görevini değiştiremezsin.')
        invite_url=None
        with connect() as db:
            current=db.execute('SELECT id,org_unit_id,role,phone FROM users WHERE id=?',(uid,)).fetchone()
            if not current:self.json_response(404,{'error':'Hesap bulunamadı.'});return
            if not self.is_root_admin(user) and user.get('role') in ('province_president','commission_president','team_member','read_only') and current['org_unit_id']!=user.get('org_unit_id'):
                self.json_response(404,{'error':'Hesap bulunamadı.'});return
            if self.is_root_admin({'id':uid}):self.json_response(403,{'error':'Sistem yöneticisi hesabının görevi buradan değiştirilemez.'});return
            if current['role']=='system_admin':self.json_response(403,{'error':'Sistem yöneticisi hesabı değiştirilemez.'});return
            if current['role']=='general_president' and not self.is_root_admin(user):
                self.json_response(403,{'error':'Genel Başkan hesabını yalnızca sistem yöneticisi yönetebilir.'});return
            if role=='general_president' and not self.is_root_admin(user):
                self.json_response(403,{'error':'Genel Başkan görevini yalnızca sistem yöneticisi atayabilir.'});return
            if not self.is_root_admin(user) and not self.role_permissions_for(role).issubset(set(self.permissions_for(user))):
                self.json_response(403,{'error':'Kendi yetki düzeyini aşan bir göreve hesap atayamazsın.'});return
            expected={'general_president':'general','province_president':'province','commission_president':'commission'}.get(role)
            if expected:unit=db.execute('SELECT id FROM org_units WHERE name=? AND kind=?',(unit_name,expected)).fetchone()
            else:unit=db.execute("SELECT id FROM org_units WHERE name=? AND kind IN ('general','province','commission') ORDER BY CASE kind WHEN 'general' THEN 0 WHEN 'province' THEN 1 ELSE 2 END LIMIT 1",(unit_name,)).fetchone()
            if not unit:raise ValueError('Görev birimi bu görev türüyle eşleşmiyor.')
            if not self.is_root_admin(user) and user.get('role') in ('province_president','commission_president','team_member','read_only') and unit['id']!=user.get('org_unit_id'):
                self.json_response(403,{'error':'Yalnızca kendi organizasyon birimin içindeki hesapları yönetebilirsin.'});return
            if role in ('general_president','province_president','commission_president') and db.execute("SELECT 1 FROM users WHERE org_unit_id=? AND role=? AND status!='disabled' AND id!=?",(unit['id'],role,uid)).fetchone():
                raise ValueError('Bu görev alanında zaten aktif bir başkan hesabı var.')
            if current['role'] in ('general_president','province_president','commission_president') and (current['role']!=role or current['org_unit_id']!=unit['id']):
                db.execute('UPDATE org_units SET leader_user_id=NULL WHERE leader_user_id=?',(uid,))
            phone=self.clean_phone(data.get('phone','')) if self.has_permission(user,'contacts.manage') else current['phone']
            db.execute('''UPDATE users SET full_name=?,username=?,email=?,role=?,org_unit_id=?,status=?,instagram=?,x_profile=?,linkedin=?,phone=?,updated_at=CURRENT_TIMESTAMP WHERE id=?''',
                (name,username,email,role,unit['id'],status,clean_text(data.get('instagram',''),100,False),clean_text(data.get('x',''),100,False),clean_text(data.get('linkedin',''),300,False),phone,uid))
            if role in ('general_president','province_president','commission_president'):
                db.execute('UPDATE org_units SET leader_user_id=? WHERE id=?',(uid,unit['id']))
            if status in ('disabled','invited'):db.execute('DELETE FROM sessions WHERE user_id=?',(uid,))
            if status=='invited':
                db.execute('UPDATE invite_tokens SET used_at=? WHERE user_id=? AND used_at IS NULL',(int(time.time()),uid))
                invitation=secrets.token_urlsafe(32)
                db.execute('INSERT INTO invite_tokens(token_hash,user_id,expires_at) VALUES (?,?,?)',(ident(invitation),uid,int(time.time())+7*86400))
                invite_url=f'/giris.html?invite={urllib.parse.quote(invitation)}'
            self.audit(db,user['id'],'update','user',uid)
        self.json_response(200,{'ok':True,'inviteUrl':invite_url})

    def manage_commission(self,user,old_name,data,method):
        if not self.has_permission(user,'commissions.manage'):self.json_response(403,{'error':'Komisyon yönetme yetkin yok.'});return
        with connect() as db:
            unit=db.execute("SELECT id FROM org_units WHERE kind='commission' AND name=?",(old_name,)).fetchone()
            if not unit:self.json_response(404,{'error':'Komisyon bulunamadı.'});return
            if method=='PATCH':
                name=clean_text(data.get('name'),100)
                db.execute('UPDATE org_units SET name=? WHERE id=?',(name,unit['id']))
                self.audit(db,user['id'],'rename','commission',unit['id'])
                self.json_response(200,{'name':name});return
            members=db.execute('SELECT COUNT(*) FROM users WHERE org_unit_id=?',(unit['id'],)).fetchone()[0]
            if members:self.json_response(409,{'error':f'Bu komisyonda {members} hesap var. Silmeden önce üyeleri başka birime taşı.'});return
            db.execute('DELETE FROM org_units WHERE id=?',(unit['id'],))
            self.audit(db,user['id'],'delete','commission',old_name)
        self.json_response(200,{'ok':True})

    def create_event(self,user,data):
        if user.get('unit_kind')=='province' or user.get('role') in ('province_president','team_member'):
            self.json_response(403,{'error':'İl ekipleri takvim etkinliği oluşturamaz; tamamlanan etkinliği faaliyet başvurusu olarak gönderir.'});return
        if not self.has_permission(user,'events.create'):self.json_response(403,{'error':'Etkinlik oluşturma yetkin yok.'});return
        title=clean_text(data.get('title'),160);category=clean_text(data.get('category'),60);starts=clean_text(data.get('date'),40)
        venue=clean_text(data.get('venue'),180);audience=clean_text(data.get('region'),120);description=clean_text(data.get('description',''),3000,False)
        organizer=clean_text(data.get('organizer','ÜniAK'),100,False) or 'ÜniAK'
        try:
            from datetime import datetime
            parsed=datetime.fromisoformat(starts.replace('Z','+00:00'))
            if parsed.timestamp()<=time.time():raise ValueError('Etkinlik tarihi ileri bir zaman olmalı.')
            starts=parsed.isoformat()
        except ValueError:raise ValueError('Etkinlik tarihini kontrol et.')
        cap=data.get('capacity')
        try:cap=int(cap) if cap not in (None,'') else None
        except (ValueError,TypeError):raise ValueError('Kontenjan pozitif bir sayı olmalı.')
        if cap is not None and cap<1:raise ValueError('Kontenjan en az 1 olmalı.')
        event_id=secrets.token_urlsafe(16)
        with connect() as db:
            db.execute('INSERT INTO events(id,title,category,starts_at,venue,audience,description,capacity,organizer,organizer_unit_id,created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       (event_id,title,category,starts,venue,audience,description,cap,organizer,user['org_unit_id'],user['id']))
            self.notify_users(db,audience,'event',event_id,f'Yeni etkinlik: {title}',f'{starts} · {venue}')
            self.audit(db,user['id'],'create','event',event_id)
            row=db.execute('SELECT * FROM events WHERE id=?',(event_id,)).fetchone();payload=self.event_dict(db,row,user['id'])
        self.json_response(201,{'event':payload})

    def update_event(self,user,event_id,data):
        with connect() as db:
            row=db.execute('SELECT * FROM events WHERE id=?',(event_id,)).fetchone()
            if not row:self.json_response(404,{'error':'Etkinlik bulunamadı.'});return
            if not self.has_permission(user,'events.manage') and row['created_by']!=user['id']:
                self.json_response(403,{'error':'Bu etkinliği düzenleme yetkin yok.'});return
            title=clean_text(data.get('title'),160);venue=clean_text(data.get('venue'),180);description=clean_text(data.get('description',''),3000,False)
            starts=clean_text(data.get('date'),40)
            from datetime import datetime
            try:starts=datetime.fromisoformat(starts.replace('Z','+00:00')).isoformat()
            except ValueError:raise ValueError('Etkinlik tarihi geçersiz.')
            db.execute('UPDATE events SET title=?,starts_at=?,venue=?,description=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(title,starts,venue,description,event_id))
            self.notify_users(db,row['audience'],'event',event_id,f'Etkinlik güncellendi: {title}',f'{starts} · {venue}')
            self.audit(db,user['id'],'update','event',event_id)
            payload=self.event_dict(db,db.execute('SELECT * FROM events WHERE id=?',(event_id,)).fetchone(),user['id'])
        self.json_response(200,{'event':payload})

    def rsvp_event(self,user,event_id,data):
        response=data.get('response')
        if response not in ('yes','no'):raise ValueError('Katılım yanıtı geçersiz.')
        with connect() as db:
            event=db.execute("SELECT * FROM events WHERE id=? AND status='published'",(event_id,)).fetchone()
            if not event:self.json_response(404,{'error':'Etkinlik bulunamadı.'});return
            db.execute('INSERT INTO event_responses(event_id,user_id,response) VALUES (?,?,?) ON CONFLICT(event_id,user_id) DO UPDATE SET response=excluded.response,updated_at=CURRENT_TIMESTAMP',(event_id,user['id'],response))
            self.audit(db,user['id'],'rsvp','event',event_id);payload=self.event_dict(db,event,user['id'])
        self.json_response(200,{'event':payload})

    def create_announcement(self,user,data):
        if not self.has_permission(user,'announcements.create'):self.json_response(403,{'error':'Duyuru paylaşma yetkin yok.'});return
        title=clean_text(data.get('title'),160);category=clean_text(data.get('category'),60);body=clean_text(data.get('body'),6000);audience=clean_text(data.get('audience'),120)
        pinned=bool(data.get('pinned'))
        with connect() as db:
            aid=secrets.token_urlsafe(16)
            db.execute('INSERT INTO announcements(id,title,category,body,audience,pinned,created_by) VALUES (?,?,?,?,?,?,?)',(aid,title,category,body,audience,pinned,user['id']))
            self.notify_users(db,audience,'announcement',aid,f'Yeni duyuru: {title}',f'{category} · Hedef: {audience}')
            self.audit(db,user['id'],'create','announcement',aid)
        self.json_response(201,{'id':aid})

    def create_activity(self,user,data):
        if not self.has_permission(user,'activities.submit'):self.json_response(403,{'error':'Faaliyet puanı talep etme yetkin yok.'});return
        title=clean_text(data.get('type') or data.get('title'),160)
        instagram=self.clean_social_link(data.get('instagram_link') or data.get('instagram'),'instagram',True)
        x_link=self.clean_social_link(data.get('x_link') or data.get('x'),'x',False)
        from datetime import date
        occurred_on=clean_text(data.get('event_date'),10)
        try:event_day=date.fromisoformat(occurred_on)
        except ValueError:raise ValueError('Etkinlik tarihini kontrol et.')
        if event_day>date.today():raise ValueError('Etkinlik başvurusu, etkinlik yapıldıktan sonra gönderilebilir.')
        venue=clean_text(data.get('venue'),180)
        description=clean_text(data.get('description'),2000)
        with connect() as db:
            if user.get('unit_kind')=='province':
                unit=db.execute("SELECT id,name FROM org_units WHERE kind='province' AND id=?",(user['org_unit_id'],)).fetchone()
            elif user.get('role') in ('general_president','system_admin'):
                province=clean_text(data.get('province'),100)
                unit=db.execute("SELECT id,name FROM org_units WHERE kind='province' AND name=?",(province,)).fetchone()
            else:
                self.json_response(403,{'error':'Faaliyet bildirimini bir il teşkilatı hesabından gönder.'});return
            if not unit:raise ValueError('İl bulunamadı.')
            reviewer_id=self.event_review_commission(db)
            if not reviewer_id:raise ValueError('Etkinlik başvurularını yönetecek komisyon henüz seçilmedi.')
            aid=secrets.token_urlsafe(16)
            db.execute('INSERT INTO activities(id,province_unit_id,title,points_requested,evidence_url,instagram_link,x_link,assigned_commission_id,occurred_on,venue,description,submitted_by) VALUES (?,?,?,0,?,?,?,?,?,?,?,?)',
                (aid,unit['id'],title,instagram,instagram,x_link,reviewer_id,occurred_on,venue,description,user['id']))
            self.audit(db,user['id'],'create','activity',aid)
            recipients=db.execute("SELECT id FROM users WHERE status='active' AND ((role='commission_president' AND org_unit_id=?) OR role IN ('system_admin','general_president'))",(reviewer_id,)).fetchall()
            for recipient in recipients:db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',(secrets.token_urlsafe(16),recipient['id'],'Yeni il etkinlik bildirimi',f"{unit['name']} · {title} · inceleme bekliyor",'activity',aid))
        self.json_response(201,{'id':aid,'status':'pending'})

    def review_activity(self,user,data):
        if not self.can_review_activities(user):self.json_response(403,{'error':'Puan taleplerini yalnızca Genel Başkan veya seçilmiş etkinlik komisyonu inceleyebilir.'});return
        aid=clean_text(data.get('id'),80);status=data.get('status')
        if status not in ('approved','rejected'):raise ValueError('İnceleme durumu geçersiz.')
        note=clean_text(data.get('note',''),500,False)
        with connect() as db:
            row=db.execute('SELECT * FROM activities WHERE id=?',(aid,)).fetchone()
            if not row:self.json_response(404,{'error':'Puan talebi bulunamadı.'});return
            if row['status']!='pending':self.json_response(409,{'error':'Bu başvuru daha önce sonuçlandırılmış.'});return
            if user['id']==row['submitted_by']:
                self.json_response(403,{'error':'Kendi gönderdiğin başvuruyu puanlayamazsın.'});return
            if user.get('role')=='commission_president' and (not self.has_permission(user,'activities.review') or row['assigned_commission_id']!=user.get('org_unit_id')):
                self.json_response(403,{'error':'Bu başvuru başka bir komisyona atanmış.'});return
            try:points=int(data.get('points')) if status=='approved' else 0
            except (ValueError,TypeError):raise ValueError('Verilecek puanı tam sayı olarak gir.')
            if not 0<=points<=10000:raise ValueError('Puan 0 ile 10.000 arasında olmalı.')
            db.execute('UPDATE activities SET status=?,points_approved=?,reviewed_by=?,review_note=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?',(status,points,user['id'],note,aid))
            db.execute('INSERT INTO activity_reviews(activity_id,reviewer_id,decision,points_awarded,note) VALUES (?,?,?,?,?)',(aid,user['id'],status,points,note))
            if row['submitted_by']:db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',(secrets.token_urlsafe(16),row['submitted_by'],'Puan talebin sonuçlandı',note or ('Talep onaylandı.' if status=='approved' else 'Talep reddedildi.'),'activity',aid))
            self.audit(db,user['id'],status,'activity',aid)
        self.json_response(200,{'ok':True})

    def read_notification(self,user,nid):
        with connect() as db:db.execute('UPDATE notifications SET is_read=TRUE WHERE id=? AND user_id=?',(nid,user['id']))
        self.json_response(200,{'ok':True})

    def read_all_notifications(self,user):
        with connect() as db:db.execute('UPDATE notifications SET is_read=TRUE WHERE user_id=?',(user['id'],))
        self.json_response(200,{'ok':True})

    def list_tickets(self,user):
        with connect() as db:
            can_manage=self.has_permission(user,'support.manage')
            where='' if can_manage else 'WHERE t.user_id=?'
            params=() if can_manage else (user['id'],)
            rows=db.execute(f'''SELECT t.*,u.full_name AS owner_name FROM support_tickets t JOIN users u ON u.id=t.user_id {where}
                ORDER BY CASE t.status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END,t.updated_at DESC''',params).fetchall()
            output=[]
            for row in rows:
                msgs=db.execute('SELECT m.id,m.sender_id,m.message,m.created_at,u.full_name AS sender FROM support_messages m JOIN users u ON u.id=m.sender_id WHERE m.ticket_id=? ORDER BY m.id',(row['id'],)).fetchall()
                output.append({**dict(row),'messages':[dict(m) for m in msgs]})
        self.json_response(200,{'tickets':output})

    def create_ticket(self,user,data):
        subject=clean_text(data.get('subject'),160);category=clean_text(data.get('category'),60);message=clean_text(data.get('message'),5000)
        priority=data.get('priority','normal')
        if priority not in ('low','normal','high'):raise ValueError('Öncelik seçimi geçersiz.')
        with connect() as db:
            tid=secrets.token_urlsafe(16);db.execute('INSERT INTO support_tickets(id,user_id,subject,category,priority) VALUES (?,?,?,?,?)',(tid,user['id'],subject,category,priority))
            db.execute('INSERT INTO support_messages(ticket_id,sender_id,message) VALUES (?,?,?)',(tid,user['id'],message))
            self.audit(db,user['id'],'create','support_ticket',tid)
        self.json_response(201,{'id':tid,'status':'open'})

    def reply_ticket(self,user,tid,data):
        message=clean_text(data.get('message'),5000)
        with connect() as db:
            ticket=db.execute('SELECT * FROM support_tickets WHERE id=?',(tid,)).fetchone()
            if not ticket:self.json_response(404,{'error':'Destek kaydı bulunamadı.'});return
            can_manage=self.has_permission(user,'support.manage')
            if ticket['user_id']!=user['id'] and not can_manage:self.json_response(403,{'error':'Bu destek kaydına erişim yetkin yok.'});return
            db.execute('INSERT INTO support_messages(ticket_id,sender_id,message) VALUES (?,?,?)',(tid,user['id'],message))
            status='in_progress' if can_manage else 'open'
            if can_manage:db.execute('UPDATE support_tickets SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(status,tid))
            else:db.execute("UPDATE support_tickets SET status='open',updated_at=CURRENT_TIMESTAMP WHERE id=?",(tid,))
            if can_manage:db.execute('INSERT INTO notifications(id,user_id,title,body,kind,target_id) VALUES (?,?,?,?,?,?)',(secrets.token_urlsafe(16),ticket['user_id'],'Destek talebine yanıt geldi',ticket['subject'],'support',tid))
            self.audit(db,user['id'],'reply','support_ticket',tid)
        self.json_response(201,{'ok':True})

    def update_ticket(self,user,tid,data):
        if not self.has_permission(user,'support.manage'):self.json_response(403,{'error':'Destek kayıtlarını yönetme yetkin yok.'});return
        status=data.get('status')
        if status not in ('open','in_progress','answered','closed'):raise ValueError('Destek durumu geçersiz.')
        with connect() as db:
            db.execute('UPDATE support_tickets SET status=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(status,tid));self.audit(db,user['id'],'status','support_ticket',tid)
        self.json_response(200,{'ok':True})

    def static_file(self,path):
        if path=='/':path='/index.html'
        try:
            relative=urllib.parse.unquote(path).lstrip('/')
            if relative=='admin.html':
                user,_=self.current_user()
                if not user:
                    self.send_response(302);self.send_header('Location','/giris.html?next=admin.html');self.end_headers();return
                if not self.is_root_admin(user):
                    not_found=(ROOT/'404.html').read_bytes()
                    self.send_response(404);self._headers('text/html; charset=utf-8',len(not_found));self.end_headers();self.wfile.write(not_found);return
            target=(ROOT/relative).resolve()
            if not target.is_relative_to(ROOT) or not target.is_file():
                not_found=(ROOT/'404.html').read_bytes()
                self.send_response(404);self._headers('text/html; charset=utf-8',len(not_found));self.end_headers();self.wfile.write(not_found);return
            if target.suffix.lower() in ('.sqlite','.sqlite3','.db','.py','.sql') or 'data' in target.relative_to(ROOT).parts:
                self.send_error(404,'Dosya bulunamadı');return
            body=target.read_bytes();content_type=mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
            if content_type.startswith('text/') or content_type in ('application/javascript','application/json'):
                content_type+='; charset=utf-8'
            self.send_response(200);self._headers(content_type,len(body));self.end_headers();self.wfile.write(body)
        except (OSError,ValueError):self.send_error(404,'Sayfa bulunamadı')


def main():
    if os.environ.get('UNIAK_BACKGROUND') == '1':
        DATA_DIR.mkdir(exist_ok=True)
        log = open(DATA_DIR / 'server.log', 'a', encoding='utf-8', buffering=1)
        sys.stdout = log
        sys.stderr = log
    init_db()
    httpd=ThreadingHTTPServer((HOST,PORT),Handler)
    print(f'ÜniAK Yönetim Merkezi: http://{HOST}:{PORT}/')
    print(f'SQLite veritabanı: {DB_PATH}')
    print('Sunucuyu kapatmak için bu pencereyi kapat veya Ctrl+C kullan.')
    if os.environ.get('UNIAK_NO_BROWSER') != '1':
        import threading
        threading.Timer(1.0,webbrowser.open_new_tab,args=(f'http://{HOST}:{PORT}/',)).start()
    try:httpd.serve_forever()
    except KeyboardInterrupt:pass
    finally:httpd.server_close()


if __name__=='__main__':
    main()
