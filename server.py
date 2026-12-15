"""BARIOR HTTP adapter. Run behind an HTTPS reverse proxy outside local demo."""
from __future__ import annotations

import base64
import binascii
import hmac
import io
import json
import mimetypes
import os
import re
import sqlite3
import time
import uuid
import warnings
from collections import defaultdict, deque
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

from PIL import Image, ImageOps, UnidentifiedImageError
from ledger import DB, Error
from demo_history import seed_history
from security import Security

ROOT = Path(__file__).resolve().parent
MEDIA = re.compile(r'^/media/([a-f0-9]{32}\.webp)$')
MAX_JSON = 8 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 20_000_000
ACTIONS = frozenset('stores store-save staff staff-save catalog product-save stock shift shift-open sale report-close reports report-review dashboard'.split())


class BoundedRate:
    def __init__(self):
        self.buckets = defaultdict(deque)
        self.lock = Lock()
        self.last_cleanup = 0

    def allow(self, key, limit, period=60):
        now = time.monotonic()
        with self.lock:
            if now > self.last_cleanup + 60:
                self.last_cleanup = now
                for expired in [k for k, v in self.buckets.items() if not v or v[-1] < now - 600]:
                    del self.buckets[expired]
            if key not in self.buckets and len(self.buckets) >= 4096:
                return False
            q = self.buckets[key]
            while q and q[0] <= now - period:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


def init_database(path, demo):
    mode='demo' if demo else 'closed'
    path=Path(path)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    db=DB(str(path))
    if path.is_file() and path.stat().st_size:
        c=sqlite3.connect(path)
        try:
            try:
                row=c.execute("SELECT value FROM settings WHERE key='barior_mode'").fetchone()
            except sqlite3.Error:
                row=None
        finally:
            c.close()
        if not row or row[0]!=mode:
            raise RuntimeError('База из другого или неизвестного окружения. Выберите отдельный новый файл.')
    db.init()
    c=sqlite3.connect(path)
    try:
        with c:
            c.execute("INSERT OR IGNORE INTO settings VALUES('barior_mode',?)",(mode,))
            if c.execute("SELECT value FROM settings WHERE key='barior_mode'").fetchone()[0]!=mode:
                raise RuntimeError('База относится к другому окружению.')
        path.chmod(0o600)
    finally:
        c.close()
    return db


class App(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, db_path, media_path, demo=False, origin=None, bot_token=None, demo_history=False):
        self.demo = demo
        self.origin = origin.rstrip('/') if origin else None
        self.bot_token = bot_token or ''
        if demo and address[0] not in ('127.0.0.1', '::1'):
            raise RuntimeError('Демо принимает соединения только с localhost.')
        if not demo and (not origin or urlsplit(origin).scheme != 'https' or not urlsplit(origin).netloc or not self.bot_token):
            raise RuntimeError('Для закрытого режима требуются APP_ORIGIN (HTTPS) и BOT_TOKEN.')
        self.media_path = Path(media_path)
        self.media_path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = init_database(db_path,demo)
        self.auth = Security(db_path)
        self.auth.init()
        if demo:
            self.db.bootstrap_demo()
            if demo_history: seed_history(self.db)
        self.rate = BoundedRate()
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = 'BARIOR'
    sys_version = ''

    def log_message(self, fmt, *args):
        # Do not log URLs, bodies, cookies, bot tokens or invitation codes.
        pass

    def respond(self, body, code=200, content_type='application/json; charset=utf-8', cookie=None):
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode()
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'")
        if not self.server.demo:
            self.send_header('Strict-Transport-Security', 'max-age=31536000')
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        self.wfile.write(body)

    def fail(self, message, status=400):
        self.respond({'error': message}, status)

    def cookie(self, value, ttl=28800):
        c = SimpleCookie()
        name = '__Host-barior' if not self.server.demo else 'barior_demo'
        c[name] = value
        c[name]['path'] = '/'
        c[name]['httponly'] = True
        c[name]['samesite'] = 'Lax'
        c[name]['max-age'] = ttl
        c[name]['secure'] = not self.server.demo
        return c[name].OutputString()

    def session(self):
        try:
            c = SimpleCookie(self.headers.get('Cookie', ''))
            name = '__Host-barior' if not self.server.demo else 'barior_demo'
            token = c[name].value if name in c else ''
        except CookieError:
            return None, None, ''
        s = self.server.auth.session(token) if token else None
        return s, self.server.db.actor(str(s['telegram_id'])) if s else None, token

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/session':
            s, actor, _ = self.session()
            return self.respond({'actor':actor,'csrf':s['csrf'] if s and actor else None,'demo':self.server.demo})
        if path == '/healthz':
            return self.respond({'ok':True})
        m = MEDIA.fullmatch(path)
        if m:
            _, actor, _ = self.session()
            if not actor:
                return self.fail('Войдите в приложение.', 401)
            # In catalog photos are shared among active employees, never publicly.
            f = self.server.media_path / m.group(1)
            if f.is_file():
                return self.respond(f.read_bytes(),content_type='image/webp')
            return self.fail('Фото не найдено.',404)
        files = {'/':'index.html','/index.html':'index.html','/app.js':'app.js','/styles.css':'styles.css'}
        name = files.get(path)
        if not name or not (ROOT/'web'/name).is_file():
            return self.fail('Страница не найдена.',404)
        return self.respond((ROOT/'web'/name).read_bytes(), content_type=(mimetypes.guess_type(name)[0] or 'text/plain')+'; charset=utf-8')

    def read_data(self):
        if self.headers.get_content_type() != 'application/json':
            raise Error('Ожидается JSON.',415)
        try:
            length = int(self.headers.get('Content-Length',''))
        except ValueError:
            raise Error('Не указан размер запроса.',411) from None
        if not 0 < length <= MAX_JSON:
            raise Error('Запрос слишком большой или пустой.',413)
        try:
            data = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeError, RecursionError):
            raise Error('Неверный JSON.',400) from None
        if not isinstance(data,dict):
            raise Error('Ожидается объект JSON.',400)
        return data

    def validate_origin(self):
        sec_fetch = self.headers.get('Sec-Fetch-Site','')
        origin = self.headers.get('Origin')
        if self.server.origin:
            expected = self.server.origin
        else:
            host = self.headers.get('Host','')
            if not re.fullmatch(r'(127\.0\.0\.1|localhost)(:\d+)?', host):
                raise Error('Запрос с другого сайта отклонён.',403)
            expected = 'http://'+host
        if (origin and origin != expected) or sec_fetch == 'cross-site':
            raise Error('Запрос с другого сайта отклонён.',403)

    def do_POST(self):
        try:
            self.validate_origin()
            action = urlsplit(self.path).path.removeprefix('/api/')
            limit = 18 if action=='login' else 120
            if not self.server.rate.allow((self.client_address[0], 'login' if action=='login' else 'api'),limit):
                raise Error('Слишком много запросов. Подождите минуту.',429)
            data = self.read_data()
            if action=='login':
                return self.login(data)
            s, actor, token = self.session()
            if not actor:
                raise Error('Войдите в приложение.',401)
            if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),s['csrf']):
                raise Error('Сессия изменилась. Обновите страницу.',403)
            if action=='logout':
                self.server.auth.revoke_session(token)
                return self.respond({'ok':True},cookie=self.cookie('',0))
            if action=='invite':
                if actor['role']!='OWNER':
                    raise Error('Приглашать сотрудников может владелец.',403)
                target=str(data.get('userId',''))
                staff=self.server.db.dispatch(actor,'staff',{}).get('staff',[])
                if not any(str(x['id'])==target and not x.get('telegramId') and x.get('active',True) for x in staff):
                    raise Error('Выберите активного сотрудника без привязки Telegram.',409)
                code=self.server.auth.issue_invitation(target,actor['id'])
                return self.respond({'code':code})
            if action=='upload':
                # Ensure store membership and creation role inside ledger as well.
                if actor['role'] not in ('OWNER','MANAGER') and not actor.get('canCreateProducts'):
                    raise Error('Нет прав для загрузки фото.',403)
                if not self.server.rate.allow((actor['id'],'media'),20,600):
                    raise Error('Слишком много фотографий. Попробуйте позже.',429)
                return self.respond({'photo':self.upload(data)})
            if action not in ACTIONS:
                raise Error('Действие не найдено.',404)
            if action=='product-save' and data.get('photo'):
                match=MEDIA.fullmatch(str(data['photo']))
                if not match or not (self.server.media_path/match.group(1)).is_file():
                    raise Error('Сначала загрузите фото из приложения.',400)
            return self.respond(self.server.db.dispatch(actor,action,data))
        except Error as exc:
            return self.fail(str(exc),getattr(exc,'status',400))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print('BARIOR request error:', type(exc).__name__, flush=True)
            return self.fail('Внутренняя ошибка. Повторите позже.',500)

    def login(self, data):
        sec=self.server.auth
        demo_role=data.get('demoRole')
        if demo_role:
            if not self.server.demo:
                raise Error('Демо-вход отключён.',403)
            login_map={'OWNER':'10001','MANAGER':'10002','SELLER':'10004'}
            if demo_role not in login_map:
                raise Error('Выберите тестовую роль.',400)
            s=sec.create_session(login_map[demo_role])
        elif data.get('token'):
            s=sec.redeem_browser_token(data['token']) if isinstance(data['token'],str) else None
            if s is None:
                raise Error('Ссылка уже использована или устарела. Запросите новую в боте.',401)
        elif isinstance(data.get('initData'),str) and self.server.bot_token:
            try:
                code=data.get('invitation')
                if code is not None and not isinstance(code,str):
                    raise Error('Неверный формат приглашения.',400)
                s=sec.login_webapp(data['initData'],self.server.bot_token,
                    invitation=code or None,bind=self.server.db.bind_invite,
                    authorize=self.authorize_existing)
            except ValueError:
                raise Error('Telegram не подтвердил вход. Закройте и снова откройте приложение.',401) from None
        else:
            raise Error('Войдите через закрытого бота BARIOR.',401)
        actor=self.server.db.actor(str(s['telegram_id']))
        if not actor:
            sec.revoke_session(s['token'])
            raise Error('Доступ не выдан. Обратитесь к владельцу.',403)
        return self.respond({'actor':actor,'csrf':s['csrf'],'demo':self.server.demo},cookie=self.cookie(s['token']))

    def authorize_existing(self, telegram_id):
        if not self.server.db.actor(str(telegram_id)):
            raise Error('Доступ не выдан. Обратитесь к владельцу.',403)
        return True

    def upload(self, data):
        raw=data.get('image')
        if not isinstance(raw,str):
            raise Error('Выберите фото.',400)
        header, sep, payload=raw.partition(',')
        if not sep or header not in ('data:image/jpeg;base64','data:image/png;base64','data:image/webp;base64'):
            raise Error('Поддерживаются JPEG, PNG и WebP.',415)
        try:
            pixels=base64.b64decode(payload,validate=True)
            if not pixels or len(pixels)>5_500_000:
                raise Error('Фото больше 5,5 МБ. Сожмите его или выберите другое.',413)
            with warnings.catch_warnings():
                warnings.simplefilter('error',Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(pixels)) as original:
                    if original.format not in ('JPEG','PNG','WEBP') or getattr(original,'is_animated',False):
                        raise Error('Нужна фотография в JPEG, PNG или WebP.',415)
                    normalized=ImageOps.exif_transpose(original).convert('RGB')
                    normalized.thumbnail((1280,1280),Image.Resampling.LANCZOS)
                    f=self.server.media_path/(uuid.uuid4().hex+'.webp')
                    normalized.save(f,'WEBP',quality=83,method=4)
                    f.chmod(0o600)
            return '/media/'+f.name
        except (binascii.Error, OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise Error('Фото повреждено или слишком большое.',400) from None


def make_app():
    demo=os.environ.get('BARIOR_DEMO')=='1'
    db_path=Path(os.environ.get('BARIOR_DB','data/barior-demo.sqlite3' if demo else 'data/barior.sqlite3'))
    db_path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    return App((os.environ.get('BARIOR_HOST','127.0.0.1'),int(os.environ.get('BARIOR_PORT','8080'))), str(db_path),
               os.environ.get('BARIOR_MEDIA','data/demo-media' if demo else 'data/media'), demo,
               os.environ.get('APP_ORIGIN'),os.environ.get('BOT_TOKEN'),demo_history=demo)


if __name__=='__main__':
    app=make_app()
    print(f'BARIOR: http://{app.server_address[0]}:{app.server_address[1]}',flush=True)
    try:
        app.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.server_close()
