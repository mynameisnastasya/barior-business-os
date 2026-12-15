import os, tempfile, json, hashlib, hmac, concurrent.futures
from urllib.parse import urlencode
from pathlib import Path
os.environ['APP_MODE']='demo'
os.environ['DATABASE_URL']='sqlite:///'+str(Path(tempfile.mkdtemp())/'test-demo.db')
os.environ['APP_ORIGIN']='http://testserver'
os.environ['TELEGRAM_BOT_TOKEN']='test-token'
from fastapi.testclient import TestClient
from app.main import app
from app.domain import *
from app.migrate import migrate
from app.setup import base
from app.security import telegram_id, bind_invite, digest
from sqlalchemy import func
import pytest
migrate()
with tx(True) as c:
    cats,store_ids=base(c); A,B=store_ids[:2]
    owner=add(c,users,name='Owner',telegram_id='42',role='owner',permissions=[])
    seller=add(c,users,name='Seller',telegram_id='43',role='seller',permissions=['catalog_create','receive','price_edit','discount'])
    outsider=add(c,users,name='Other',telegram_id='44',role='seller',permissions=[])
    for u,st in [(seller,A),(outsider,B)]:c.execute(user_stores.insert().values(user_id=u,store_id=st))
    c.execute(stores.update().values(strict_stock=True))
    cat=cats['Куртки']

def client(user):
    cl=TestClient(app,headers={'Origin':'http://testserver'});assert cl.post('/api/auth/demo',json={'user_id':user}).status_code==200;return cl

def product(cl,qty=3,name=None):
    res=cl.post('/api/products',json={'store_id':A,'name':name or 'Куртка '+uid(),'category_id':cat,'price':1200000,'variants':[{'color':'Синий','size':'50','qty':qty}]});assert res.status_code==200,res.text;pid=res.json()['id'];data=cl.get('/api/catalog',params={'store_id':A}).json();p=next(x for x in data if x['id']==pid);return p,p['variants'][0]['id']
def payload(vid,qty=1,idem=None):return {'store_id':A,'idem':idem or uid(),'items':[{'variant_id':vid,'qty':qty}],'payments':[{'method':'card','amount':qty*1200000}]}
def test_flow():
    s=client(seller);o=client(owner);other=client(outsider)
    assert other.get('/api/catalog',params={'store_id':A}).status_code==403
    assert other.get('/api/dashboard',params={'start':'2026-01-01','end':'2026-01-02'}).status_code==403
    assert s.post('/api/stores',json={'name':'Новая точка'}).status_code==403
    assert s.post('/api/shifts/open',json={'store_id':A}).status_code==200
    p,vid=product(s);assert 'cost' not in p['variants'][0];assert 'supplier' not in p
    from PIL import Image
    import io
    image=io.BytesIO();Image.new('RGB',(64,64),'navy').save(image,format='PNG');img=s.post('/api/photos/'+p['id'],params={'store_id':A},files={'file':('test.png',image.getvalue(),'image/png')});assert img.status_code==200,img.text
    assert s.get('/api/photos/'+img.json()['id']).headers['content-type']=='image/jpeg'
    a=payload(vid);r=s.post('/api/sales',json=a);assert r.status_code==200,r.text
    replay=s.post('/api/sales',json=a);assert replay.json()['id']==r.json()['id'] and replay.json()['replayed']
    changed={**a,'comment':'different'};assert s.post('/api/sales',json=changed).status_code==409
    assert s.post('/api/sales',json=payload(vid,3)).status_code==409
    current=s.get('/api/shifts/current',params={'store_id':A}).json();assert current['summary']['revenue']==1200000
    bad={'store_id':A,'shift_id':current['shift']['id'],'cash_actual':0,'noncash_actual':1,'evening':[payload(vid)]};assert s.post('/api/reports/close',json=bad).status_code==400
    assert s.get('/api/shifts/current',params={'store_id':A}).json()['summary']['count']==1
    report={**bad,'noncash_actual':2400000};rr=s.post('/api/reports/close',json=report);assert rr.status_code==200,rr.text
    assert s.post('/api/reports/close',json=report).json()['id']==rr.json()['id']
    with tx() as c:
        row=one(c,inventory,and_(inventory.c.store_id==A,inventory.c.variant_id==vid));assert row['qty']==1
        assert c.execute(select(func.sum(movements.c.delta)).where(movements.c.store_id==A,movements.c.variant_id==vid)).scalar()==1
        assert c.execute(select(func.count()).select_from(notifications).where(notifications.c.dedupe.like('report:%'))).scalar()==1
    day=current['date'];dash=o.get('/api/dashboard',params={'start':day,'end':day}).json();assert dash['revenue']==2400000 and dash['profit'] is None
    assert o.post('/api/reports/'+rr.json()['id']+'/review',json={'status':'reviewed'}).status_code==200
    assert s.post('/api/sales',json=payload(vid)).status_code==409

def test_invitation_telegram_revoke():
    o=client(owner);r=o.post('/api/users',json={'name':'Invited','role':'seller','store_ids':[B],'permissions':[]});assert r.status_code==200,r.text;key=r.json()['id'];inv=o.post('/api/invitations/'+key,json={}).json();token=inv['command'].split('invite_')[1]
    with tx(True) as c:u=bind_invite(c,token,'777');assert u['id']==key
    def init(tid,stamp):
        d={'auth_date':str(stamp),'user':json.dumps({'id':tid})};secret=hmac.new(b'WebAppData',b'test-token',hashlib.sha256).digest();d['hash']=hmac.new(secret,'\n'.join(f'{k}={v}' for k,v in sorted(d.items())).encode(),hashlib.sha256).hexdigest();return urlencode(d)
    cl=TestClient(app,headers={'Origin':'http://testserver'});assert cl.post('/api/auth/telegram',json={'init_data':init(777,now())}).status_code==200
    assert cl.get('/api/me').json()['id']==key
    assert cl.post('/api/auth/telegram',json={'init_data':init(999,now())}).status_code==403
    assert cl.post('/api/auth/telegram',json={'init_data':init(777,now()-301)}).status_code==401
    assert cl.post('/api/auth/telegram',json={'init_data':init(777,now()).replace('777','778')}).status_code==401
    assert o.put('/api/users/'+key,json={'name':'Invited','role':'seller','store_ids':[B],'permissions':[],'active':False}).status_code==200
    assert cl.get('/api/me').status_code==401

def test_concurrent_and_zero():
    s=client(seller);o=client(owner);p,vid=product(o,1)
    # New employee has independent shift after prior seller closed his shift.
    with tx(True) as c:
        u=add(c,users,name='Concurrent',role='seller',telegram_id=None,permissions=[]);c.execute(user_stores.insert().values(user_id=u,store_id=A))
    cl=client(u);assert cl.post('/api/shifts/open',json={'store_id':A}).status_code==200
    def post(_):return cl.post('/api/sales',json=payload(vid)).status_code
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(post,range(2)))
    assert sorted(results)==[200,409],results
    other=client(outsider);sh=other.post('/api/shifts/open',json={'store_id':B}).json();r=other.post('/api/reports/close',json={'store_id':B,'shift_id':sh['id'],'cash_actual':0,'noncash_actual':0});assert r.status_code==200 and r.json()['revenue']==0
    assert cl.post('/api/shifts/open',json={'store_id':A},headers={'Origin':'https://evil.example'}).status_code==403

def test_persistent_evening_and_cost_snapshot():
    o=client(owner)
    with tx(True) as c:
        u=add(c,users,name='Evening',role='seller',telegram_id=None,permissions=['discount']);c.execute(user_stores.insert().values(user_id=u,store_id=A))
    cl=client(u);sh=cl.post('/api/shifts/open',json={'store_id':A}).json();p=ProductIn(store_id=A,name='Costed '+uid(),category_id=cat,price=1200000,variants=[VariantIn(color='Синий',size='48',qty=2,cost=400000)])
    res=o.post('/api/products',json=p.model_dump());assert res.status_code==200,res.text
    with tx() as c:vid=one(c,variants,variants.c.product_id==res.json()['id'])['id']
    a=payload(vid);a['payments']=[{'method':'card','amount':700000},{'method':'cash','amount':500000}]
    d=cl.post('/api/reports/draft',json=a);assert d.status_code==200,d.text
    assert cl.post('/api/reports/draft',json=a).json()['id']==d.json()['id']
    assert cl.get('/api/shifts/current',params={'store_id':A}).json()['evening'][0]['idem']==a['idem']
    # Draft does not debit. Over-limit discount fails atomically.
    with tx() as c:assert one(c,inventory,and_(inventory.c.store_id==A,inventory.c.variant_id==vid))['qty']==2
    invalid=payload(vid);invalid['items'][0]['discount']=200000;invalid['payments']=[{'method':'card','amount':1000000}];assert cl.post('/api/sales',json=invalid).status_code==403
    result=cl.post('/api/reports/close',json={'store_id':A,'shift_id':sh['id'],'cash_actual':500000,'noncash_actual':700000});assert result.status_code==200,result.text
    # Price edits do not change sale item price. Draft removed and ledger conserved.
    assert o.put('/api/products/'+res.json()['id']+'/price',json={'store_id':A,'price':1500000}).status_code==200
    with tx() as c:
        row=one(c,sales,sales.c.idem==a['idem']);line=one(c,sale_items,sale_items.c.sale_id==row['id']);assert (line['price'],line['cost'])==(1200000,400000)
        assert not one(c,evening_drafts,evening_drafts.c.shift_id==sh['id']);assert one(c,inventory,and_(inventory.c.store_id==A,inventory.c.variant_id==vid))['qty']==1

def test_non_strict_and_reconciliation():
    o=client(owner)
    with tx(True) as c:
        u=add(c,users,name='Incomplete',role='seller',telegram_id=None,permissions=[]);c.execute(user_stores.insert().values(user_id=u,store_id=B))
        st=one(c,stores,stores.c.id==B);c.execute(stores.update().where(stores.c.id==B).values(strict_stock=False))
    cl=client(u);assert cl.post('/api/shifts/open',json={'store_id':B}).status_code==200
    p,vid=product(o,0);a=payload(vid);a['store_id']=B;r=cl.post('/api/sales',json=a);assert r.status_code==200,r.text;assert r.json()['needs_reconciliation']
    with tx() as c:assert one(c,inventory,and_(inventory.c.store_id==B,inventory.c.variant_id==vid))['qty']==-1
    settings={k:st[k] for k in ('name','address','opens','closes','timezone','active')};settings['strict_stock']=True;assert o.put('/api/stores/'+B,json=settings).status_code==409
