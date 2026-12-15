import hashlib, hmac, json, os, secrets
from urllib.parse import parse_qsl
from fastapi import HTTPException, Request, Response
from sqlalchemy import select, and_
from .db import *
TOKEN=os.getenv('TELEGRAM_BOT_TOKEN','')
ORIGIN=os.getenv('APP_ORIGIN','http://localhost:8000').rstrip('/')
if MODE=='production' and not ORIGIN.startswith('https://'):raise RuntimeError('Production requires HTTPS APP_ORIGIN')
PERMISSIONS={'catalog_create','receive','price_edit','stock_network','report_review','discount','finance','manage_users','manage_stores'}
ROLE_DEFAULT={'owner':PERMISSIONS,'manager':{'catalog_create','receive','price_edit','report_review','discount'},'seller':set()}
def fail(status,msg): raise HTTPException(status,msg)
def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def telegram_id(data, token=TOKEN, at=None):
    if not token: fail(503,'Telegram не настроен')
    if len(data)>12000: fail(400,'Некорректные данные Telegram')
    try:
        pairs=parse_qsl(data,keep_blank_values=True,strict_parsing=True)
        d=dict(pairs)
        if len(d)!=len(pairs): raise ValueError()
        received=d.pop('hash'); stamp=int(d['auth_date']); current=now() if at is None else at
        if stamp>current+30 or current-stamp>300: raise ValueError()
        key=hmac.new(b'WebAppData',token.encode(),hashlib.sha256).digest()
        check='\n'.join(f'{k}={v}' for k,v in sorted(d.items()))
        if not hmac.compare_digest(received,hmac.new(key,check.encode(),hashlib.sha256).hexdigest()): raise ValueError()
        identity=json.loads(d['user'])['id']
        if type(identity) is not int or identity<=0: raise ValueError()
        return str(identity)
    except (ValueError,KeyError,TypeError,AttributeError): fail(401,'Не удалось подтвердить Telegram. Откройте приложение заново.')
def allowed(u,p): return u['role']=='owner' or p in u['permissions']
def require(u,p):
    if not allowed(u,p): fail(403,'Недостаточно прав')
def get_user(request:Request):
    token=request.cookies.get('barior_session','')
    if not token: fail(401,'Требуется вход')
    with tx() as c:
        q=select(users).join(sessions,sessions.c.user_id==users.c.id).where(sessions.c.token_hash==digest(token),sessions.c.expires>now(),users.c.active==True)
        u=c.execute(q).mappings().first()
        if not u: fail(401,'Сессия недействительна')
        return dict(u)
def live(c,u):
    current=one(c,users,users.c.id==u['id'])
    if not current or not current['active']: fail(401,'Доступ отозван')
    return current
def access(c,u,store_id,lock=False,network=False,include_archived=False):
    u=live(c,u)
    store=one(c,stores,stores.c.id==store_id,lock)
    if not store or (not include_archived and not store['active']): fail(404,'Магазин недоступен')
    if u['role']!='owner' and not (network and allowed(u,'stock_network')) and not one(c,user_stores,and_(user_stores.c.user_id==u['id'],user_stores.c.store_id==store_id)): fail(403,'Нет доступа к магазину')
    return store
def scope(c,u,include_archived=False):
    u=live(c,u); q=select(stores)
    if not include_archived: q=q.where(stores.c.active==True)
    if u['role']!='owner': q=q.join(user_stores,user_stores.c.store_id==stores.c.id).where(user_stores.c.user_id==u['id'])
    return rows(c,q.order_by(stores.c.name))
def session(c,u,response:Response):
    token=secrets.token_urlsafe(32)
    c.execute(sessions.insert().values(token_hash=digest(token),user_id=u['id'],expires=now()+43200))
    response.set_cookie('barior_session',token,httponly=True,secure=MODE!='demo',samesite='lax',max_age=43200,path='/')
def log(c,u,action,target,**details): add(c,audit,user_id=u['id'],action=action,target=target,details=details,created=now())
def redeem(c,table,token):
    row=one(c,table,table.c.token_hash==digest(token),True)
    if not row or row['used'] is not None or row['expires']<now(): fail(401,'Ссылка недействительна или истекла')
    c.execute(table.update().where(table.c.token_hash==digest(token)).values(used=now()))
    return row['user_id']
def bind_invite(c,token,tid):
    user_id=redeem(c,invitations,token)
    u=one(c,users,users.c.id==user_id,True)
    if not u or not u['active'] or u['telegram_id'] is not None or one(c,users,users.c.telegram_id==tid): fail(409,'Приглашение не может быть использовано')
    c.execute(users.update().where(users.c.id==user_id).values(telegram_id=tid)); log(c,u,'invite_redeemed',user_id)
    return one(c,users,users.c.id==user_id)
