import os, time, uuid
from contextlib import contextmanager
from sqlalchemy import (create_engine, MetaData, Table, Column, String, Text, Integer, BigInteger, Boolean, LargeBinary, ForeignKey, UniqueConstraint, CheckConstraint, Index, JSON, event, select)
from sqlalchemy.engine import make_url

MODE = os.getenv('APP_MODE','production')
if MODE not in ('demo','production'):raise RuntimeError('APP_MODE must be demo or production')
URL = os.getenv('DATABASE_URL','sqlite:///./barior.db')
if MODE == 'demo' and 'demo' not in (make_url(URL).database or ''):
    raise RuntimeError('Demo requires a separate database with demo in its name')
if MODE == 'production' and make_url(URL).get_backend_name() != 'postgresql':
    raise RuntimeError('Production requires PostgreSQL; use APP_MODE=demo for local SQLite')
engine = create_engine(URL, pool_pre_ping=True, connect_args={'check_same_thread':False,'timeout':30} if URL.startswith('sqlite') else {})
if engine.dialect.name == 'sqlite':
    @event.listens_for(engine,'connect')
    def sqlite_setup(conn, _):
        conn.execute('PRAGMA foreign_keys=ON'); conn.execute('PRAGMA busy_timeout=30000')
md=MetaData()
def idc(): return Column('id',String(36),primary_key=True)
def fk(name, target, nullable=False): return Column(name,String(36),ForeignKey(target),nullable=nullable)
def s(name, n=200, nullable=False, **kw): return Column(name,String(n),nullable=nullable,**kw)
def i(name, nullable=False, **kw): return Column(name,BigInteger,nullable=nullable,**kw)
def b(name, default=False): return Column(name,Boolean,nullable=False,default=default)
def j(name): return Column(name,JSON,nullable=False)
def table(name,*cols): return Table(name,md,*cols)
users=table('users',idc(),s('name'),s('telegram_id',40,True,unique=True),s('role',20),b('active',True),j('permissions'),CheckConstraint("role in ('owner','manager','seller')"))
stores=table('stores',idc(),s('name'),s('address',300,True),s('opens',5,True),s('closes',5,True),s('timezone',60),b('active',True),b('strict_stock',True))
user_stores=table('user_stores',fk('user_id','users.id'),fk('store_id','stores.id'),UniqueConstraint('user_id','store_id'))
categories=table('categories',idc(),s('name',100,unique=True),b('active',True))
products=table('products',idc(),s('article',50,unique=True),s('name'),s('brand',100,True),fk('category_id','categories.id'),s('description',2000,True),s('material',100,True),s('season',100,True),s('supplier',200,True),i('price'),i('promo',True),i('created'),b('active',True),CheckConstraint('price >= 0 and (promo is null or (promo >= 0 and promo <= price))'))
variants=table('variants',idc(),fk('product_id','products.id'),s('sku',100,unique=True),s('color',80),s('size',40),s('barcode',100,True,unique=True),UniqueConstraint('product_id','color','size'))
photos=table('photos',idc(),fk('product_id','products.id'),Column('data',LargeBinary,nullable=False))
inventory=table('inventory',fk('store_id','stores.id'),fk('variant_id','variants.id'),i('qty'),i('reserved',default=0),i('in_transit',default=0),i('min_qty',default=1),i('cost',True),UniqueConstraint('store_id','variant_id'),CheckConstraint('reserved >= 0 and in_transit >= 0 and min_qty >= 0 and (cost is null or cost >= 0)'))
shifts=table('shifts',idc(),fk('store_id','stores.id'),fk('user_id','users.id'),s('business_date',10),i('opened'),i('closed',True),UniqueConstraint('store_id','user_id','business_date'))
sales=table('sales',idc(),fk('store_id','stores.id'),fk('user_id','users.id'),fk('shift_id','shifts.id'),s('idem',100),s('request_hash',64),i('created'),i('gross'),i('discount'),i('total'),b('needs_reconciliation'),s('comment',1000,True),UniqueConstraint('store_id','user_id','idem'),CheckConstraint('gross >= 0 and discount >= 0 and total = gross - discount and total >= 0'))
sale_items=table('sale_items',idc(),fk('sale_id','sales.id'),fk('variant_id','variants.id'),i('qty'),i('price'),i('discount'),i('cost',True),CheckConstraint('qty > 0 and price >= 0 and discount >= 0 and discount <= qty * price'))
payments=table('payments',idc(),fk('sale_id','sales.id'),s('method',20),i('amount'),CheckConstraint('amount > 0'))
movements=table('inventory_movements',idc(),fk('store_id','stores.id'),fk('variant_id','variants.id'),fk('user_id','users.id'),s('kind',30),i('delta'),i('created'),s('document_id',36,True),s('comment',1000,True))
reports=table('daily_reports',idc(),fk('shift_id','shifts.id'),fk('store_id','stores.id'),fk('user_id','users.id'),s('status',30),i('created'),i('cash_expected'),i('noncash_expected'),i('cash_actual'),i('noncash_actual'),i('expenses'),i('revenue'),i('units'),i('count'),s('comment',2000,True),s('discrepancy_reason',1000,True),UniqueConstraint('shift_id'))
expenses=table('expenses',idc(),fk('store_id','stores.id'),fk('user_id','users.id'),s('category',100),i('amount'),i('created'),s('comment',1000,True),fk('shift_id','shifts.id',True),CheckConstraint('amount >= 0'))
receipts=table('stock_receipts',idc(),fk('store_id','stores.id'),fk('user_id','users.id'),i('created'),s('comment',1000,True))
receipt_items=table('stock_receipt_items',idc(),fk('receipt_id','stock_receipts.id'),fk('variant_id','variants.id'),i('qty'),i('cost',True),CheckConstraint('qty > 0'))
sessions=table('sessions',s('token_hash',64,primary_key=True),fk('user_id','users.id'),i('expires'))
invitations=table('invitations',s('token_hash',64,primary_key=True),fk('user_id','users.id'),i('expires'),i('used',True))
login_links=table('login_links',s('token_hash',64,primary_key=True),fk('user_id','users.id'),i('expires'),i('used',True))
audit=table('audit_log',idc(),fk('user_id','users.id'),s('action',100),s('target',100),j('details'),i('created'))
notifications=table('notifications',idc(),fk('user_id','users.id'),s('dedupe',200,unique=True),s('text',3500),i('created'),i('sent',True),i('attempts',default=0),i('next_attempt',default=0))
rate_limits=table('rate_limits',s('key',100,primary_key=True),i('window'),i('hits'))
for t,cols in [(sales,('store_id','created')),(sale_items,('sale_id',)),(movements,('store_id','created')),(shifts,('business_date','store_id')),(notifications,('sent','next_attempt')),(sessions,('expires',)),(reports,('store_id','created'))]: Index('ix_'+t.name+'_'+ '_'.join(cols),*[t.c[c] for c in cols])
def uid(): return str(uuid.uuid4())
def now(): return int(time.time())
@contextmanager
def tx(write=False):
    with engine.connect() as c:
        try:
            if write and engine.dialect.name=='sqlite': c.exec_driver_sql('BEGIN IMMEDIATE')
            yield c
            if write: c.commit()
            else: c.rollback()
        except BaseException:
            c.rollback(); raise

def one(c,t,where,lock=False):
    q=select(t).where(where)
    if lock: q=q.with_for_update()
    return c.execute(q).mappings().first()
def rows(c,q): return [dict(x) for x in c.execute(q).mappings()]
def add(c,t,**data):
    k=data.pop('id',uid()); c.execute(t.insert().values(id=k,**data)); return k
# Migration 002: persistent evening sales drafts; no movement until close.
evening_drafts=table('evening_drafts',idc(),fk('shift_id','shifts.id'),s('idem',100),j('payload'),i('created'),UniqueConstraint('shift_id','idem'))
