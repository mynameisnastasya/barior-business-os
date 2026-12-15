"""Telegram Mini Apps authentication. No raw credentials are persisted."""
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from urllib.parse import parse_qsl


def _tgid(value):
    if isinstance(value, bool) or not re.fullmatch(r'[1-9][0-9]{0,15}', str(value)):
        raise ValueError('Invalid Telegram identity')
    value = int(value)
    if value >= 2**52:
        raise ValueError('Invalid Telegram identity')
    return value


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError('Duplicate field')
        result[k] = v
    return result


def _validate(raw, bot_token, max_age=300, now=None):
    now = int(time.time() if now is None else now)
    if not isinstance(raw, str) or not 1 <= len(raw) <= 16384 or not bot_token:
        raise ValueError('Invalid initData')
    if re.search(r'%(?![a-fA-F0-9]{2})', raw):
        raise ValueError('Invalid percent encoding')
    fields = _unique(parse_qsl(raw, keep_blank_values=True, strict_parsing=True, max_num_fields=32, errors='strict'))
    digest = fields.pop('hash', '')
    if not re.fullmatch(r'[0-9a-f]{64}', digest) or any(not re.fullmatch(r'[a-z_][a-z0-9_]*', k) or '\n' in v or '\r' in v for k,v in fields.items()):
        raise ValueError('Invalid initData')
    check = '\n'.join(k + '=' + fields[k] for k in sorted(fields))
    secret = hmac.digest(b'WebAppData', bot_token.encode(), 'sha256')
    if not hmac.compare_digest(digest, hmac.new(secret, check.encode(), 'sha256').hexdigest()):
        raise ValueError('Invalid initData signature')
    date = fields.get('auth_date', '')
    if not re.fullmatch(r'[0-9]{1,12}', date) or not -15 <= now-int(date) <= max_age:
        raise ValueError('Expired initData')
    obj = json.loads(fields.get('user', '{}'), object_pairs_hook=_unique)
    if not isinstance(obj, dict) or type(obj.get('id')) is not int or obj.get('is_bot'):
        raise ValueError('Invalid user')
    return _tgid(obj['id']), digest, int(date)+max_age+1


def verify_init_data(raw, bot_token, max_age=300, now=None):
    return _validate(raw, bot_token, max_age, now)[0]


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Security:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def _db(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            c.execute('PRAGMA foreign_keys=ON')
            with c:
                yield c
        finally:
            c.close()

    def init(self):
        with self._db() as c:
            for table, cols in {
                'sessions':'telegram_id INTEGER NOT NULL, csrf TEXT NOT NULL',
                'browser':'telegram_id INTEGER NOT NULL',
                'invites':'user_id TEXT NOT NULL, issuer_id TEXT NOT NULL',
                'replay':'telegram_id INTEGER NOT NULL',
            }.items():
                c.execute(f'CREATE TABLE IF NOT EXISTS auth_{table} (digest TEXT PRIMARY KEY, expires_at INTEGER NOT NULL, {cols})')

    def _session(self, c, tid, ttl=43200):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        exp = int(time.time())+ttl
        c.execute('DELETE FROM auth_sessions WHERE expires_at<=?', (int(time.time()),))
        c.execute('INSERT INTO auth_sessions VALUES (?,?,?,?)', (_hash(token),exp,tid,csrf))
        return dict(token=token, telegram_id=tid, csrf=csrf, expires_at=exp)

    def create_session(self, telegram_id):
        with self._db() as c:
            return self._session(c, _tgid(telegram_id))

    def session(self, token):
        with self._db() as c:
            r = self._get(c,'sessions',token)
            return dict(r) if r else None

    def revoke_session(self, token):
        if not isinstance(token,str) or len(token)>128:
            return
        with self._db() as c:
            c.execute('DELETE FROM auth_sessions WHERE digest=?', (_hash(token),))

    def login_webapp(self, raw, bot_token, invitation=None, bind=None, authorize=None):
        tid, digest, exp = _validate(raw,bot_token)
        if authorize and not invitation:
            authorize(tid)
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('DELETE FROM auth_replay WHERE expires_at<=?', (int(time.time()),))
            if not c.execute('INSERT OR IGNORE INTO auth_replay VALUES (?,?,?)', (_hash(digest),exp,tid)).rowcount:
                raise ValueError('Replayed initData')
            if invitation and (not bind or not self._consume_invite(c,invitation,tid,bind)):
                raise ValueError('Invalid invitation')
            return self._session(c,tid)

    @staticmethod
    def _get(c, table, token):
        if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):
            return None
        return c.execute(f'SELECT * FROM auth_{table} WHERE digest=? AND expires_at>?',(_hash(token),int(time.time()))).fetchone()

    def issue_browser_token(self, telegram_id):
        tid,token,now = _tgid(telegram_id),secrets.token_urlsafe(32),int(time.time())
        with self._db() as c:
            c.execute('DELETE FROM auth_browser WHERE expires_at<=? OR telegram_id=?',(now,tid))
            c.execute('INSERT INTO auth_browser VALUES (?,?,?)',(_hash(token),now+120,tid))
        return token

    def redeem_browser_token(self, token):
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            r=self._get(c,'browser',token)
            if not r:return None
            c.execute('DELETE FROM auth_browser WHERE digest=?',(r['digest'],))
            return self._session(c,r['telegram_id'])

    def issue_invitation(self, user_id, issuer_id):
        token,now=secrets.token_urlsafe(32),int(time.time())
        with self._db() as c:
            c.execute('DELETE FROM auth_invites WHERE expires_at<=? OR user_id=?',(now,str(user_id)))
            c.execute('INSERT INTO auth_invites VALUES (?,?,?,?)',(_hash(token),now+3600,str(user_id),str(issuer_id)))
        return token

    def _consume_invite(self,c,token,tid,bind):
        r=self._get(c,'invites',token)
        if not r:return False
        invitation={k:r[k] for k in ('user_id','issuer_id','expires_at')}
        if bind(c,invitation,tid) is False:
            raise ValueError('Invalid invite binding')
        c.execute('DELETE FROM auth_invites WHERE digest=?',(r['digest'],))
        return True

    def consume_invitation(self, token, telegram_id, bind):
        with self._db() as c:
            c.execute('BEGIN IMMEDIATE')
            return self._consume_invite(c,token,_tgid(telegram_id),bind)
