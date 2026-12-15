import tempfile, unittest, sqlite3
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from ledger import DB,Error

class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=DB(Path(self.tmp.name)/'test.db').init()
        self.db.bootstrap_demo()
        self.owner=self.db.actor(10001)
        self.store=self.db.dispatch(self.owner,'stores',{})['stores'][0]['id']
        self.other=self.db.dispatch(self.owner,'store-save',{'name':'Другой'})['id']
        self.vid=next(v['id'] for p in self.db.dispatch(self.owner,'catalog',{'storeId':self.store})['products'] for v in p['variants'] if v['sku']=='DEMO-S')
        self.db.dispatch(self.owner,'staff-save',{'name':'Продавец','role':'SELLER','stores':[self.store],'telegramId':10102})
        self.seller=self.db.actor(10102)
    def tearDown(self):self.tmp.cleanup()
    def call(self,a,**kw):return self.db.dispatch(self.seller,a,dict(storeId=self.store,**kw))
    def sale(self,request='1',qty=1):
        return self.call('sale',requestId=request,items=[{'variantId':self.vid,'qty':qty}],payments=[{'method':'CASH','amount':189000*qty}])
    def test_sale_atomic_idempotent(self):
        self.call('shift-open')
        with ThreadPoolExecutor(max_workers=2) as ex:
            r=list(ex.map(lambda _:self.sale(),range(2)))
        self.assertEqual(r[0],r[1])
        with self.assertRaises(Error):self.sale(qty=2)
        with self.assertRaises(Error):self.sale('extra',99)
        self.assertEqual(self.call('shift')['totals']['revenue'],189000)
        self.assertEqual(next(v['available'] for p in self.call('stock')['products'] for v in p['variants'] if v['sku']=='DEMO-S'),17)
    def test_role_and_isolation(self):
        self.assertNotIn('cost',self.call('catalog')['products'][0]['variants'][0])
        for a,d in [('stock',{'storeId':self.other}),('dashboard',{}),('staff',{}),('outbox.list',{})]:
            with self.subTest(a=a),self.assertRaises(Error): self.db.dispatch(self.seller,a,d)
    def test_close_and_outbox(self):
        self.call('shift-open');self.sale()
        with self.assertRaises(Error):self.call('report-close',cash=0,noncash=0)
        r=self.call('report-close',cash=188900,noncash=0,comment='Проверка расхождения')
        self.assertEqual(r['difference'],-100)
        self.assertIsNone(self.call('shift')['shift'])
        with self.assertRaises(Error):self.sale('after-close')
        self.assertEqual(len(self.db.dispatch(self.owner,'outbox.list',{})['outbox']),2)
        with self.db.connect() as c,self.assertRaises(sqlite3.IntegrityError):c.execute('DELETE FROM sales')
    def test_bind(self):
        uid=self.db.dispatch(self.owner,'staff-save',{'name':'Менеджер','role':'MANAGER','stores':[self.store]})['id']
        with self.db.connect() as c:
            c.execute('BEGIN IMMEDIATE');self.db.bind_invite(c,{'user_id':uid},333);c.rollback()
        self.assertIsNone(self.db.actor(333))
        self.db.link_staff(uid,333)
        self.assertEqual(self.db.actor(333)['role'],'MANAGER')
    def test_demo_data_and_pilot_separation(self):
        self.assertEqual(len(self.db.dispatch(self.owner,'catalog',{'storeId':self.store})['products']),50)
        self.assertEqual(len(self.db.dispatch(self.owner,'stores',{})['stores']),4) # three demo shops and isolation fixture
        self.assertEqual(self.db.actor(10002)['role'],'MANAGER')
        self.assertEqual(self.db.actor(10004)['role'],'SELLER')
        pilot=DB(Path(self.tmp.name)/'pilot.db').init()
        own=pilot.bootstrap_owner(19999,'Пилот')
        self.assertEqual(own['role'],'OWNER')
        self.assertEqual(pilot.dispatch(own,'stores',{})['stores'],[])
        with self.assertRaises(Error):pilot.bootstrap_owner(18888,'Другой')
    def test_costs_and_net_cash(self):
        self.call('shift-open')
        self.sale()
        r=self.call('report-close',cash=188000,noncash=0,expense=1000,comment='Кассовый расход')
        self.assertEqual(r['difference'],0)
        d=self.db.dispatch(self.owner,'dashboard',{'storeId':self.store})
        self.assertEqual(d['totals']['gross'],97000)
        self.assertEqual(len(d['days']),1)
        self.assertEqual(d['reports'][0]['expectedCash'],188000)
