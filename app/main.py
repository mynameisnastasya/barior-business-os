import io, re, secrets, os, time, warnings
from pathlib import Path
from fastapi import FastAPI, Depends, Request, Response, UploadFile, File, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError, OperationalError
from PIL import Image, ImageOps, UnidentifiedImageError
from datetime import date, timedelta
from .domain import *
from . import db
app=FastAPI(title='BARIOR Business OS',docs_url=None,redoc_url=None,openapi_url=None)
STATIC=Path(__file__).resolve().parents[1]/'static'
app.mount('/static',StaticFiles(directory=STATIC),name='static')
Image.MAX_IMAGE_PIXELS=24_000_000
warnings.filterwarnings('error', category=Image.DecompressionBombWarning)
@app.middleware('http')
async def guard(req,call):
    if req.url.path.startswith('/api/') and req.method not in ('GET','HEAD','OPTIONS'):
        origin=req.headers.get('origin')
        if origin!=ORIGIN and not (MODE=='demo' and origin in ('http://127.0.0.1:8000','http://localhost:8000')):return JSONResponse({'detail':'Недопустимый источник запроса'},403)
        try: length=int(req.headers.get('content-length','0'))
        except ValueError:return JSONResponse({'detail':'Некорректный размер запроса'},400)
        if length>12*1024*1024:return JSONResponse({'detail':'Файл слишком большой'},413)
    r=await call(req);r.headers['X-Content-Type-Options']='nosniff';r.headers['Referrer-Policy']='no-referrer';r.headers['Cache-Control']='no-store' if req.url.path.startswith('/api/') or req.url.path=='/' else 'no-cache'
    r.headers['Content-Security-Policy']="default-src 'self'; script-src 'self' https://telegram.org; style-src 'self'; img-src 'self' blob: data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self' https://web.telegram.org https://*.telegram.org"
    return r
@app.exception_handler(IntegrityError)
async def integrity(_,exc):return JSONResponse({'detail':'Конфликт уникальности или целостности данных'},409)
@app.exception_handler(OperationalError)
async def db_error(_,exc):return JSONResponse({'detail':'База данных временно недоступна. Повторите запрос с тем же ключом операции.'},503)
@app.get('/')
def index():return FileResponse(STATIC/'index.html')
@app.get('/health')
def health():
    with tx() as c:c.execute(select(1))
    return {'ok':True,'mode':MODE}
class AuthIn(Strict): init_data:str=Field(max_length=12000)
class TokenIn(Strict): token:str=Field(min_length=20,max_length=100)
class DemoIn(Strict): user_id:str

def limit(req,kind):
    key=digest(kind+':'+(req.client.host if req.client else 'unknown')); window=now()//60
    with tx(True) as c:
        if engine.dialect.name=='postgresql':from sqlalchemy.dialects.postgresql import insert
        else:from sqlalchemy.dialects.sqlite import insert
        stmt=insert(rate_limits).values(key=key,window=window,hits=1)
        from sqlalchemy import case
        stmt=stmt.on_conflict_do_update(index_elements=['key'],set_={'window':window,'hits':case((rate_limits.c.window==window,rate_limits.c.hits+1),else_=1)}).returning(rate_limits.c.hits)
        hits=c.execute(stmt).scalar_one()
    if hits>30:fail(429,'Слишком много попыток, повторите через минуту')
@app.post('/api/auth/telegram')
def login(p:AuthIn,req:Request,res:Response):
    limit(req,'auth');tid=telegram_id(p.init_data)
    with tx(True) as c:
        u=one(c,users,and_(users.c.telegram_id==tid,users.c.active==True))
        if not u:fail(403,'Сотрудник не зарегистрирован. Обратитесь к владельцу.')
        session(c,u,res);return {'ok':True}
@app.post('/api/auth/link')
def link_login(p:TokenIn,req:Request,res:Response):
    limit(req,'auth')
    with tx(True) as c:
        key=redeem(c,login_links,p.token);u=one(c,users,and_(users.c.id==key,users.c.active==True))
        if not u:fail(403,'Доступ отозван')
        session(c,u,res);return {'ok':True}
@app.get('/api/auth/config')
def config():
    data={'demo':MODE=='demo','bot':os.getenv('TELEGRAM_BOT_USERNAME','')}
    if MODE=='demo':
        with tx() as c:data['accounts']=rows(c,select(users.c.id,users.c.name,users.c.role).where(users.c.active==True).order_by(users.c.role,users.c.name))
    return data
@app.post('/api/auth/demo')
def demo_login(p:DemoIn,req:Request,res:Response):
    if MODE!='demo':fail(404,'Не найдено')
    limit(req,'auth')
    with tx(True) as c:
        u=one(c,users,and_(users.c.id==p.user_id,users.c.active==True))
        if not u:fail(403,'Недоступно')
        session(c,u,res);return {'ok':True}
@app.post('/api/auth/logout')
def logout(req:Request,res:Response):
    with tx(True) as c:c.execute(sessions.delete().where(sessions.c.token_hash==digest(req.cookies.get('barior_session',''))))
    res.delete_cookie('barior_session');return {'ok':True}
@app.get('/api/me')
def me(u=Depends(get_user)):
    with tx() as c:return {'id':u['id'],'name':u['name'],'role':u['role'],'permissions':sorted(PERMISSIONS if u['role']=='owner' else u['permissions']),'stores':scope(c,u),'demo':MODE=='demo'}
class StoreIn(Strict):
    name:str=Field(min_length=2,max_length=200);address:str|None=Field(default=None,max_length=300);opens:str|None=None;closes:str|None=None;timezone:str='Asia/Novokuznetsk';strict_stock:bool=True;active:bool=True
    @model_validator(mode='after')
    def validate_time(self):
        if (self.opens is None)!=(self.closes is None):raise ValueError('Укажите оба времени')
        for t in (self.opens,self.closes):
            if t and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',t):raise ValueError('Время HH:MM')
        if self.opens and self.opens>=self.closes:raise ValueError('Ночные смены не поддерживаются в MVP')
        try:ZoneInfo(self.timezone)
        except Exception:raise ValueError('Некорректный часовой пояс')
        return self
@app.get('/api/stores')
def get_stores(u=Depends(get_user)):
    with tx() as c:return scope(c,u,True)
@app.post('/api/stores')
def new_store(p:StoreIn,u=Depends(get_user)):
    with tx(True) as c:
        u=live(c,u);require(u,'manage_stores');key=add(c,stores,**p.model_dump());log(c,u,'store_create',key);return {'id':key}
@app.put('/api/stores/{key}')
def edit_store(key:str,p:StoreIn,u=Depends(get_user)):
    with tx(True) as c:
        u=live(c,u);require(u,'manage_stores');access(c,u,key,True,include_archived=True)
        if not p.active and one(c,shifts,and_(shifts.c.store_id==key,shifts.c.closed==None)):fail(409,'Сначала закройте смены')
        if p.strict_stock and one(c,inventory,and_(inventory.c.store_id==key,inventory.c.qty<inventory.c.reserved)):fail(409,'Сначала устраните отрицательные остатки')
        c.execute(stores.update().where(stores.c.id==key).values(**p.model_dump()));log(c,u,'store_update',key,**p.model_dump());return {'ok':True}
class UserIn(Strict):
    name:str=Field(min_length=2,max_length=200);role:Literal['manager','seller'];store_ids:list[str]=Field(min_length=1,max_length=100);permissions:list[str]=Field(default_factory=list,max_length=30);active:bool=True
    @model_validator(mode='after')
    def perms(self):
        if not set(self.permissions)<=PERMISSIONS-{'manage_users','manage_stores'}:raise ValueError('Неизвестное или запрещённое право')
        return self

def employee_fields(c,u,p,key=None):
    if u['role']!='owner':fail(403,'Только владелец')
    for sid in set(p.store_ids):access(c,u,sid)
    if key:
        old=one(c,users,users.c.id==key,True)
        if not old or old['role']=='owner':fail(404,'Сотрудник не найден')
        c.execute(users.update().where(users.c.id==key).values(name=p.name,role=p.role,permissions=p.permissions,active=p.active));c.execute(user_stores.delete().where(user_stores.c.user_id==key));c.execute(sessions.delete().where(sessions.c.user_id==key))
    else:key=add(c,users,name=p.name,role=p.role,permissions=p.permissions,active=p.active,telegram_id=None)
    for sid in set(p.store_ids):c.execute(user_stores.insert().values(user_id=key,store_id=sid))
    log(c,u,'employee_update',key,role=p.role,active=p.active,store_ids=p.store_ids,permissions=p.permissions);return key
@app.get('/api/users')
def get_employees(u=Depends(get_user)):
    if u['role']!='owner':fail(403,'Только владелец')
    with tx() as c:
        data=rows(c,select(users).order_by(users.c.name));links=rows(c,select(user_stores));return [{**x,'store_ids':[l['store_id'] for l in links if l['user_id']==x['id']]} for x in data]
@app.post('/api/users')
def create_employee(p:UserIn,u=Depends(get_user)):
    with tx(True) as c:return {'id':employee_fields(c,live(c,u),p)}
@app.put('/api/users/{key}')
def edit_employee(key:str,p:UserIn,u=Depends(get_user)):
    with tx(True) as c:return {'id':employee_fields(c,live(c,u),p,key)}
@app.post('/api/invitations/{key}')
def invitation(key:str,u=Depends(get_user)):
    with tx(True) as c:
        u=live(c,u)
        if u['role']!='owner':fail(403,'Только владелец')
        target=one(c,users,users.c.id==key,True)
        if not target or not target['active'] or target['telegram_id']:fail(409,'Приглашение невозможно')
        c.execute(invitations.update().where(invitations.c.user_id==key,invitations.c.used==None).values(used=now()))
        token=secrets.token_urlsafe(24);c.execute(invitations.insert().values(token_hash=digest(token),user_id=key,expires=now()+86400,used=None));log(c,u,'invitation',key)
        bot=os.getenv('TELEGRAM_BOT_USERNAME','');return {'command':'/start invite_'+token,'url':f'https://t.me/{bot}?start=invite_{token}' if bot else None,'expires_in':86400}
class CategoryIn(Strict):name:str=Field(min_length=2,max_length=100);active:bool=True
@app.get('/api/categories')
def cats(u=Depends(get_user)):
    with tx() as c:return rows(c,select(categories).order_by(categories.c.name))
@app.post('/api/categories')
def new_category(p:CategoryIn,u=Depends(get_user)):
    with tx(True) as c:
        if live(c,u)['role']!='owner':fail(403,'Только владелец')
        key=add(c,categories,**p.model_dump());log(c,u,'category_create',key);return {'id':key}
@app.put('/api/categories/{key}')
def edit_category(key:str,p:CategoryIn,u=Depends(get_user)):
    with tx(True) as c:
        if live(c,u)['role']!='owner':fail(403,'Только владелец')
        if not one(c,categories,categories.c.id==key):fail(404,'Категория не найдена')
        c.execute(categories.update().where(categories.c.id==key).values(**p.model_dump()));log(c,u,'category_update',key);return {'ok':True}
@app.get('/api/catalog')
def catalog(store_id:str,q:str='',category_id:str='',network:bool=False,u=Depends(get_user)):
    with tx() as c:
        access(c,u,store_id,network=network);u=live(c,u)
        query=select(products,categories.c.name.label('category')).join(categories).where(products.c.active==True)
        if category_id:query=query.where(products.c.category_id==category_id)
        if q:
            pattern='%'+q[:100]+'%';query=query.where(products.c.name.ilike(pattern)|products.c.article.ilike(pattern)|products.c.id.in_(select(variants.c.product_id).where(variants.c.sku.ilike(pattern)|variants.c.barcode.ilike(pattern))))
        data=rows(c,query.order_by(products.c.name).limit(250));ids=[x['id'] for x in data]
        vs=rows(c,select(variants,inventory.c.qty,inventory.c.reserved,inventory.c.min_qty,inventory.c.cost).outerjoin(inventory,and_(inventory.c.variant_id==variants.c.id,inventory.c.store_id==store_id)).where(variants.c.product_id.in_(ids)).order_by(variants.c.sku))
        imgs=rows(c,select(photos.c.id,photos.c.product_id).where(photos.c.product_id.in_(ids)))
        result=[]
        for p in data:
            vv=[]
            for v in vs:
                if v['product_id']!=p['id']:continue
                v['available']=(v['qty'] or 0)-(v['reserved'] or 0);v['qty']=v['qty'] or 0
                if not allowed(u,'finance'):v.pop('cost',None)
                vv.append(v)
            if not allowed(u,'finance'):p.pop('supplier',None)
            result.append({**p,'variants':vv,'photos':[i['id'] for i in imgs if i['product_id']==p['id']]})
        return result
@app.post('/api/products')
def new_product(p:ProductIn,u=Depends(get_user)):
    with tx(True) as c:return {'id':create_product(c,u,p)}
@app.post('/api/photos/{key}')
def upload_photo(key:str,store_id:str,file:UploadFile=File(...),u=Depends(get_user)):
    with tx() as c:access(c,u,store_id);require(u,'catalog_create')
    raw=file.file.read(10*1024*1024+1)
    if len(raw)>10*1024*1024:fail(413,'Максимум 10 МБ')
    try:
        img=Image.open(io.BytesIO(raw));img=ImageOps.exif_transpose(img);img.thumbnail((1400,1400));out=io.BytesIO();img.convert('RGB').save(out,'JPEG',quality=85,optimize=True)
    except (OSError,ValueError,Image.DecompressionBombError,Image.DecompressionBombWarning):fail(400,'Не удалось прочитать фотографию')
    with tx(True) as c:
        access(c,u,store_id,True);require(live(c,u),'catalog_create')
        if not one(c,products,products.c.id==key):fail(404,'Товар не найден')
        if c.execute(select(func.count()).select_from(photos).where(photos.c.product_id==key)).scalar_one()>=6:fail(409,'Максимум 6 фотографий')
        pid=add(c,photos,product_id=key,data=out.getvalue());log(c,u,'photo_upload',key);return {'id':pid}
@app.get('/api/photos/{key}')
def get_photo(key:str,u=Depends(get_user)):
    with tx() as c:
        p=one(c,photos,photos.c.id==key)
        if not p:fail(404,'Фото не найдено')
        return Response(p['data'],media_type='image/jpeg')
@app.post('/api/stock/receipt')
def receipt(p:ReceiptIn,u=Depends(get_user)):
    with tx(True) as c:return {'id':receive(c,u,p)}
@app.get('/api/stock/movements')
def stock_history(store_id:str,u=Depends(get_user)):
    with tx() as c:
        access(c,u,store_id);return rows(c,select(movements,variants.c.sku,products.c.name.label('product'),users.c.name.label('employee')).join(variants,movements.c.variant_id==variants.c.id).join(products,variants.c.product_id==products.c.id).join(users,movements.c.user_id==users.c.id).where(movements.c.store_id==store_id).order_by(movements.c.created.desc()).limit(100))
class StoreRef(Strict):store_id:str
@app.post('/api/shifts/open')
def open_shift(p:StoreRef,u=Depends(get_user)):
    with tx(True) as c:return shift_open(c,live(c,u),access(c,u,p.store_id,True))
@app.get('/api/shifts/current')
def current_shift(store_id:str,u=Depends(get_user)):
    with tx() as c:
        store=access(c,u,store_id);sh=one(c,shifts,and_(shifts.c.store_id==store_id,shifts.c.user_id==u['id'],shifts.c.closed==None))
        if not sh:sh=one(c,shifts,and_(shifts.c.store_id==store_id,shifts.c.user_id==u['id'],shifts.c.business_date==date_for(store)))
        return {'shift':dict(sh) if sh else None,'summary':shift_summary(c,sh['id']) if sh else None,'date':date_for(store),'evening':[x['payload'] for x in rows(c,select(evening_drafts).where(evening_drafts.c.shift_id==sh['id']).order_by(evening_drafts.c.created))] if sh and sh['closed'] is None else []}
@app.post('/api/sales')
def post_sale(p:SaleIn,u=Depends(get_user)):
    with tx(True) as c:return sale(c,u,p)
@app.get('/api/sales')
def sales_history(store_id:str,u=Depends(get_user)):
    with tx() as c:
        access(c,u,store_id);query=select(sales,users.c.name.label('employee')).join(users,sales.c.user_id==users.c.id).where(sales.c.store_id==store_id)
        if u['role']=='seller':query=query.where(sales.c.user_id==u['id'])
        return rows(c,query.order_by(sales.c.created.desc()).limit(100))
@app.post('/api/reports/close')
def close(p:CloseIn,u=Depends(get_user)):
    with tx(True) as c:return close_shift(c,u,p)
@app.get('/api/reports')
def list_reports(store_id:str,u=Depends(get_user)):
    with tx() as c:
        access(c,u,store_id,include_archived=True);query=select(reports,users.c.name.label('employee'),shifts.c.business_date).join(users,reports.c.user_id==users.c.id).join(shifts,reports.c.shift_id==shifts.c.id).where(reports.c.store_id==store_id)
        if not allowed(u,'report_review'):query=query.where(reports.c.user_id==u['id'])
        return rows(c,query.order_by(reports.c.created.desc()).limit(100))
class ReviewIn(Strict):status:Literal['reviewed','needs_correction'];reason:str=Field(default='',max_length=1000)
@app.post('/api/reports/{key}/review')
def review(key:str,p:ReviewIn,u=Depends(get_user)):
    with tx(True) as c:
        u=live(c,u);require(u,'report_review');r=one(c,reports,reports.c.id==key,True)
        if not r:fail(404,'Отчёт не найден')
        access(c,u,r['store_id'],include_archived=True)
        if p.status=='needs_correction' and not p.reason:fail(400,'Укажите причину')
        c.execute(reports.update().where(reports.c.id==key).values(status=p.status));log(c,u,'report_review',key,previous=r['status'],status=p.status,reason=p.reason);return {'ok':True}
@app.get('/api/dashboard')
def dashboard(start:str,end:str,store_id:str='',u=Depends(get_user)):
    try:
        a=date.fromisoformat(start);z=date.fromisoformat(end)
        if z<a or (z-a).days>366:raise ValueError()
    except ValueError:fail(400,'Период не более 367 дней')
    with tx() as c:
        u=live(c,u);require(u,'finance');ss=scope(c,u,True)
        if store_id:access(c,u,store_id,include_archived=True);ss=[x for x in ss if x['id']==store_id]
        ids=[x['id'] for x in ss];q=select(sales,shifts.c.business_date).join(shifts).where(sales.c.store_id.in_(ids),shifts.c.business_date>=start,shifts.c.business_date<=end);data=rows(c,q);sale_ids=[x['id'] for x in data]
        lines=rows(c,select(sale_items).where(sale_items.c.sale_id.in_(sale_ids)));pays=rows(c,select(payments.c.method,func.sum(payments.c.amount).label('amount')).where(payments.c.sale_id.in_(sale_ids)).group_by(payments.c.method))
        rev=sum(x['total'] for x in data);missing=sum(x['qty'] for x in lines if x['cost'] is None);cost=sum(x['qty']*x['cost'] for x in lines if x['cost'] is not None) if not missing else None
        exp=c.execute(select(func.coalesce(func.sum(expenses.c.amount),0)).join(shifts,expenses.c.shift_id==shifts.c.id).where(expenses.c.store_id.in_(ids),shifts.c.business_date>=start,shifts.c.business_date<=end)).scalar_one();days={}; by_store={x['id']:0 for x in ss}
        for x in data:days[x['business_date']]=days.get(x['business_date'],0)+x['total'];by_store[x['store_id']]+=x['total']
        rr=rows(c,select(reports.c.id,reports.c.store_id,reports.c.status,shifts.c.business_date).join(shifts).where(reports.c.store_id.in_(ids),shifts.c.business_date>=start,shifts.c.business_date<=end))
        return {'revenue':rev,'count':len(data),'units':sum(x['qty'] for x in lines),'average':rev//len(data) if data else 0,'discount':sum(x['discount'] for x in data),'cost':cost,'profit':None if cost is None else rev-cost,'expenses':exp,'result':None if cost is None else rev-cost-exp,'missing_cost_units':missing,'daily':[{'date':d.isoformat(),'total':days.get(d.isoformat(),0)} for d in (a+timedelta(days=i) for i in range((z-a).days+1))],'stores':[{'name':x['name'],'revenue':by_store[x['id']]} for x in ss],'payments':pays,'reports':rr,'reconciliation':sum(x['needs_reconciliation'] for x in data)}

@app.get('/api/stock/network')
def stock_network(u=Depends(get_user)):
    with tx() as c:
        require(live(c,u),'stock_network')
        return rows(c,select(stores.c.id,stores.c.name).where(stores.c.active==True).order_by(stores.c.name))

@app.post('/api/reports/draft')
def add_evening(p:SaleIn,u=Depends(get_user)):
    with tx(True) as c:
        access(c,u,p.store_id,True);u=live(c,u)
        sh=one(c,shifts,and_(shifts.c.store_id==p.store_id,shifts.c.user_id==u['id'],shifts.c.closed==None))
        if not sh:fail(409,'Откройте смену')
        prior=one(c,evening_drafts,and_(evening_drafts.c.shift_id==sh['id'],evening_drafts.c.idem==p.idem))
        if prior:
            if prior['payload']!=p.model_dump():fail(409,'Ключ черновика уже использован')
            return {'id':prior['id']}
        if c.execute(select(func.count()).select_from(evening_drafts).where(evening_drafts.c.shift_id==sh['id'])).scalar_one()>=100:fail(409,'Не более 100 вечерних продаж за смену')
        key=add(c,evening_drafts,shift_id=sh['id'],idem=p.idem,payload=p.model_dump(),created=now());log(c,u,'evening_draft',key);return {'id':key}
@app.delete('/api/reports/draft/{idem}')
def delete_evening(idem:str,store_id:str,u=Depends(get_user)):
    with tx(True) as c:
        access(c,u,store_id,True);u=live(c,u)
        sh=one(c,shifts,and_(shifts.c.store_id==store_id,shifts.c.user_id==u['id'],shifts.c.closed==None))
        if not sh:fail(409,'Смена закрыта')
        row=one(c,evening_drafts,and_(evening_drafts.c.shift_id==sh['id'],evening_drafts.c.idem==idem))
        if row:c.execute(evening_drafts.delete().where(evening_drafts.c.id==row['id']));log(c,u,'evening_draft_delete',row['id'])
        return {'ok':True}
class PriceIn(Strict):
    store_id:str;price:int=Field(ge=0,le=100000000);promo:int|None=Field(default=None,ge=0,le=100000000)
@app.put('/api/products/{key}/price')
def product_price(key:str,p:PriceIn,u=Depends(get_user)):
    with tx(True) as c:
        access(c,u,p.store_id,True);u=live(c,u);require(u,'price_edit')
        old=one(c,products,products.c.id==key,True)
        if not old:fail(404,'Товар не найден')
        if p.promo is not None and p.promo>p.price:fail(400,'Акционная цена выше розничной')
        c.execute(products.update().where(products.c.id==key).values(price=p.price,promo=p.promo));log(c,u,'price_update',key,previous=old['price'],price=p.price,promo=p.promo);return {'ok':True}
