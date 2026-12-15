import json, hashlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import func, and_, select
from pydantic import BaseModel, Field, ConfigDict, model_validator
from typing import Literal
from .security import *
Money=int
class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True,strict=True)
class Line(Strict):
    variant_id:str; qty:int=Field(ge=1,le=10000); price:int|None=Field(default=None,ge=0,le=100000000); discount:int=Field(default=0,ge=0,le=1000000000)
class Pay(Strict):
    method:Literal['cash','card','transfer','other']; amount:int=Field(gt=0,le=10000000000)
class SaleIn(Strict):
    store_id:str; idem:str=Field(min_length=12,max_length=100); items:list[Line]=Field(min_length=1,max_length=100); payments:list[Pay]=Field(max_length=20); comment:str=Field(default='',max_length=1000)
class CloseIn(Strict):
    store_id:str; shift_id:str; cash_actual:int=Field(ge=0,le=10000000000); noncash_actual:int=Field(ge=0,le=10000000000); expenses:int=Field(default=0,ge=0,le=1000000000); comment:str=Field(default='',max_length=2000); discrepancy_reason:str=Field(default='',max_length=1000); evening:list[SaleIn]=Field(default_factory=list,max_length=100)
class VariantIn(Strict):
    color:str=Field(min_length=1,max_length=80); size:str=Field(min_length=1,max_length=40); qty:int=Field(ge=0,le=100000); cost:int|None=Field(default=None,ge=0,le=100000000); barcode:str|None=Field(default=None,max_length=100)
class ProductIn(Strict):
    store_id:str; name:str=Field(min_length=2,max_length=200); category_id:str; brand:str=Field(default='',max_length=100); description:str=Field(default='',max_length=2000); material:str=Field(default='',max_length=100); season:str=Field(default='',max_length=100); supplier:str=Field(default='',max_length=200); price:int=Field(ge=0,le=100000000); promo:int|None=Field(default=None,ge=0,le=100000000); variants:list[VariantIn]=Field(min_length=1,max_length=100); allow_duplicate:bool=False
class ReceiptIn(Strict):
    store_id:str; variant_id:str; qty:int=Field(gt=0,le=100000); cost:int|None=Field(default=None,ge=0,le=100000000); comment:str=Field(default='',max_length=1000)
def date_for(store,stamp=None): return datetime.fromtimestamp(now() if stamp is None else stamp,timezone.utc).astimezone(ZoneInfo(store['timezone'])).date().isoformat()
def shift_open(c,u,store):
    old=one(c,shifts,and_(shifts.c.store_id==store['id'],shifts.c.user_id==u['id'],shifts.c.closed==None))
    if old:return dict(old)
    day=date_for(store); old=one(c,shifts,and_(shifts.c.store_id==store['id'],shifts.c.user_id==u['id'],shifts.c.business_date==day))
    if old:fail(409,'Смена за этот день уже закрыта')
    key=add(c,shifts,store_id=store['id'],user_id=u['id'],business_date=day,opened=now(),closed=None)
    log(c,u,'shift_open',key); return dict(one(c,shifts,shifts.c.id==key))
def notify(c,u,dedupe,text):
    if not one(c,notifications,notifications.c.dedupe==dedupe): add(c,notifications,user_id=u['id'],dedupe=dedupe,text=text,created=now(),sent=None)
def owners(c):return rows(c,select(users).where(users.c.role=='owner',users.c.active==True))
def stock_delta(c,u,store,variant,delta,kind,doc,cost=None,comment=''):
    cond=and_(inventory.c.store_id==store['id'],inventory.c.variant_id==variant)
    row=one(c,inventory,cond,True); old=row['qty'] if row else 0; reserved=row['reserved'] if row else 0; old_cost=row['cost'] if row else None
    if delta<0 and store['strict_stock'] and old+delta<reserved:fail(409,'Недостаточно доступного остатка')
    new=old+delta; new_cost=old_cost
    if delta>0:
        if old<0: new_cost=None
        elif old==0:new_cost=cost
        elif old_cost is None or cost is None:new_cost=None
        else:new_cost=(old*old_cost+delta*cost+(old+delta)//2)//(old+delta)
    if new<0:new_cost=None
    if row:c.execute(inventory.update().where(cond).values(qty=new,cost=new_cost))
    else:c.execute(inventory.insert().values(store_id=store['id'],variant_id=variant,qty=new,cost=new_cost))
    add(c,movements,store_id=store['id'],variant_id=variant,user_id=u['id'],kind=kind,delta=delta,created=now(),document_id=doc,comment=comment)
    return old_cost,old-reserved< -delta if delta<0 else False

def create_product(c,u,p):
    store=access(c,u,p.store_id,True); u=live(c,u); require(u,'catalog_create')
    if p.price or p.promo is not None:require(u,'price_edit')
    if any(v.qty for v in p.variants):require(u,'receive')
    if any(v.cost is not None for v in p.variants):require(u,'finance')
    if not one(c,categories,and_(categories.c.id==p.category_id,categories.c.active==True)):fail(400,'Категория не найдена')
    if p.promo is not None and p.promo>p.price:fail(400,'Акционная цена выше розничной')
    if len({(v.color.casefold(),v.size.casefold()) for v in p.variants})!=len(p.variants):fail(400,'Повтор цвета и размера')
    dup=c.execute(select(products.c.id).where(func.lower(products.c.name)==p.name.lower(),products.c.category_id==p.category_id,products.c.active==True)).first()
    if dup and not p.allow_duplicate:fail(409,'Возможный дубликат модели. Проверьте каталог или подтвердите создание.')
    article='BR-'+uid().replace('-','')[:16].upper(); key=add(c,products,article=article,name=p.name,category_id=p.category_id,brand=p.brand,description=p.description,material=p.material,season=p.season,supplier=p.supplier,price=p.price,promo=p.promo,created=now())
    receipt=add(c,receipts,store_id=store['id'],user_id=u['id'],created=now(),comment='Начальный остаток') if any(v.qty for v in p.variants) else None
    for idx,v in enumerate(p.variants,1):
        vid=add(c,variants,product_id=key,sku=f'{article}-{idx:03}',color=v.color,size=v.size,barcode=v.barcode or None)
        if v.qty:
            add(c,receipt_items,receipt_id=receipt,variant_id=vid,qty=v.qty,cost=v.cost);stock_delta(c,u,store,vid,v.qty,'initial',receipt,v.cost)
    log(c,u,'product_create',key,article=article,store_id=store['id']);return key

def receive(c,u,p):
    store=access(c,u,p.store_id,True);u=live(c,u);require(u,'receive')
    if p.cost is not None:require(u,'finance')
    if not one(c,variants,variants.c.id==p.variant_id):fail(404,'SKU не найден')
    key=add(c,receipts,store_id=store['id'],user_id=u['id'],created=now(),comment=p.comment)
    add(c,receipt_items,receipt_id=key,variant_id=p.variant_id,qty=p.qty,cost=p.cost);stock_delta(c,u,store,p.variant_id,p.qty,'receipt',key,p.cost,p.comment)
    log(c,u,'receipt',key,qty=p.qty)
    for owner in owners(c):notify(c,owner,'receipt:'+key+':'+owner['id'],f"BARIOR | Поступление\n{store['name']} · {p.qty} ед.")
    return key

def sale(c,u,p):
    store=access(c,u,p.store_id,True);u=live(c,u)
    fingerprint=hashlib.sha256(json.dumps(p.model_dump(),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    old=one(c,sales,and_(sales.c.store_id==p.store_id,sales.c.user_id==u['id'],sales.c.idem==p.idem))
    if old:
        if old['request_hash']!=fingerprint:fail(409,'Ключ операции уже использован для другой продажи')
        return {'id':old['id'],'total':old['total'],'replayed':True}
    sh=one(c,shifts,and_(shifts.c.store_id==p.store_id,shifts.c.user_id==u['id'],shifts.c.closed==None))
    if not sh:fail(409,'Откройте смену')
    if len({x.variant_id for x in p.items})!=len(p.items):fail(400,'Объедините одинаковые SKU')
    total=gross=discount=0; lines=[]
    for line in p.items:
        v=one(c,variants,variants.c.id==line.variant_id)
        if not v:fail(404,'SKU не найден')
        product=one(c,products,and_(products.c.id==v['product_id'],products.c.active==True))
        if not product:fail(409,'Товар недоступен')
        base=product['promo'] if product['promo'] is not None else product['price']; price=base if line.price is None else line.price
        if price!=base:require(u,'price_edit' if price>base else 'discount')
        if line.discount:require(u,'discount')
        # Markdown from listed price plus explicit discount, checked per line.
        cap={'owner':100,'manager':20,'seller':10}[u['role']]
        effective_discount=max(0,base-price)*line.qty+line.discount
        if base>0 and effective_discount*100>base*line.qty*cap:fail(403,f'Скидка превышает лимит роли ({cap}%)')
        if price<=0 or line.discount>price*line.qty:fail(400,'Некорректная цена или скидка')
        gross+=price*line.qty; discount+=line.discount;lines.append((line,price))
    total=gross-discount
    if sum(x.amount for x in p.payments)!=total:fail(400,'Сумма оплат должна совпадать с итогом')
    key=add(c,sales,store_id=p.store_id,user_id=u['id'],shift_id=sh['id'],idem=p.idem,request_hash=fingerprint,created=now(),gross=gross,discount=discount,total=total,needs_reconciliation=False,comment=p.comment)
    reconcile=False
    for line,price in lines:
        cost,missing=stock_delta(c,u,store,line.variant_id,-line.qty,'sale',key);reconcile|=missing
        add(c,sale_items,sale_id=key,variant_id=line.variant_id,qty=line.qty,price=price,discount=line.discount,cost=None if missing else cost)
        row=one(c,inventory,and_(inventory.c.store_id==p.store_id,inventory.c.variant_id==line.variant_id))
        if row['qty']-row['reserved']<=row['min_qty']<row['qty']-row['reserved']+line.qty:
            v=one(c,variants,variants.c.id==line.variant_id)
            for owner in owners(c):notify(c,owner,'low:'+key+':'+line.variant_id+':'+owner['id'],f"BARIOR | Низкий остаток\n{store['name']} · {v['sku']} · доступно {row['qty']-row['reserved']} ед.")
    c.execute(sales.update().where(sales.c.id==key).values(needs_reconciliation=reconcile))
    for pay in p.payments:add(c,payments,sale_id=key,method=pay.method,amount=pay.amount)
    log(c,u,'sale',key,total=total,reconciliation=reconcile)
    if reconcile or (gross and discount*100>=gross*20):
        for owner in owners(c):notify(c,owner,'sale:'+key+':'+owner['id'],f"BARIOR | Продажа требует внимания\n{store['name']} · {'неполный складской учёт' if reconcile else 'скидка от 20%'}")
    return {'id':key,'total':total,'replayed':False,'needs_reconciliation':reconcile}
def shift_summary(c,shift_id):
    q=select(sales).where(sales.c.shift_id==shift_id); data=rows(c,q.order_by(sales.c.created.desc())); ids=[x['id'] for x in data]
    pay=rows(c,select(payments.c.method,func.sum(payments.c.amount).label('amount')).where(payments.c.sale_id.in_(ids)).group_by(payments.c.method)); cash=sum(x['amount'] for x in pay if x['method']=='cash'); noncash=sum(x['amount'] for x in pay if x['method']!='cash'); units=c.execute(select(func.coalesce(func.sum(sale_items.c.qty),0)).where(sale_items.c.sale_id.in_(ids))).scalar_one()
    return dict(revenue=sum(x['total'] for x in data),count=len(data),units=units,cash=cash,noncash=noncash,sales=data)
def close_shift(c,u,p):
    store=access(c,u,p.store_id,True);u=live(c,u);sh=one(c,shifts,and_(shifts.c.id==p.shift_id,shifts.c.user_id==u['id'],shifts.c.store_id==store['id']))
    if not sh:fail(404,'Смена не найдена')
    prior=one(c,reports,reports.c.shift_id==sh['id'])
    if prior:
        if (prior['cash_actual'],prior['noncash_actual'],prior['expenses'],prior['comment'],prior['discrepancy_reason'])!=(p.cash_actual,p.noncash_actual,p.expenses,p.comment,p.discrepancy_reason):fail(409,'Отчёт уже отправлен с другими данными')
        for item in p.evening:
            if item.store_id!=store['id'] or not one(c,sales,and_(sales.c.shift_id==sh['id'],sales.c.idem==item.idem)):fail(409,'Отчёт закрыт: нельзя добавить продажи')
            sale(c,u,item)
        return dict(prior)
    if sh['closed'] is not None:fail(409,'Смена закрыта')
    saved=[SaleIn.model_validate(x['payload']) for x in rows(c,select(evening_drafts).where(evening_drafts.c.shift_id==sh['id']))]
    combined={x.idem:x for x in saved}
    for x in p.evening:
        if x.idem in combined and combined[x.idem].model_dump()!=x.model_dump():fail(409,'Черновик изменён. Обновите отчёт.')
        combined[x.idem]=x
    for item in combined.values():
        if item.store_id!=store['id']:fail(400,'Продажа другого магазина')
        sale(c,u,item)
        if not one(c,sales,and_(sales.c.shift_id==sh['id'],sales.c.idem==item.idem)):fail(409,'Продажа относится к другой смене')
    m=shift_summary(c,sh['id']);diff=p.cash_actual-m['cash']+p.noncash_actual-m['noncash']
    if (p.cash_actual!=m['cash'] or p.noncash_actual!=m['noncash']) and not p.discrepancy_reason:fail(400,'Укажите причину расхождения')
    key=add(c,reports,shift_id=sh['id'],store_id=store['id'],user_id=u['id'],status='submitted',created=now(),cash_expected=m['cash'],noncash_expected=m['noncash'],cash_actual=p.cash_actual,noncash_actual=p.noncash_actual,expenses=p.expenses,revenue=m['revenue'],units=m['units'],count=m['count'],comment=p.comment,discrepancy_reason=p.discrepancy_reason)
    c.execute(shifts.update().where(shifts.c.id==sh['id']).values(closed=now()))
    c.execute(evening_drafts.delete().where(evening_drafts.c.shift_id==sh['id']))
    if p.expenses:add(c,expenses,store_id=store['id'],user_id=u['id'],category='Расходы за смену',amount=p.expenses,created=now(),comment=p.comment,shift_id=sh['id'])
    log(c,u,'report_submit',key,discrepancy=diff)
    for owner in owners(c):notify(c,owner,'report:'+key+':'+owner['id'],f"BARIOR | Отчёт смены\n{sh['business_date']} · {store['name']}\n{u['name']}\nВыручка: {m['revenue']/100:,.2f} ₽\nНаличные: {m['cash']/100:,.2f} ₽\nБезналичные: {m['noncash']/100:,.2f} ₽\nПродаж: {m['count']} · Товаров: {m['units']}\nРасхождение наличных: {(p.cash_actual-m['cash'])/100:,.2f} ₽\nРасхождение безналичных: {(p.noncash_actual-m['noncash'])/100:,.2f} ₽\nСводка по сети предварительная: откройте аналитику.")
    return dict(one(c,reports,reports.c.id==key))
