import base64
import hashlib
import hmac
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from PIL import Image

from server import App, init_database


def call(base, path, body=None, cookie=None, csrf=None, origin=None):
    headers={}
    if cookie: headers['Cookie']=cookie
    if csrf: headers['X-CSRF-Token']=csrf
    if origin: headers['Origin']=origin
    if body is not None: headers['Content-Type']='application/json'
    q=urllib.request.Request(base+path, None if body is None else json.dumps(body).encode(),headers)
    try:
        r=urllib.request.urlopen(q,timeout=10)
    except urllib.error.HTTPError as exc:
        r=exc
    with r:
        raw=r.read()
        parsed=json.loads(raw) if r.headers.get_content_type()=='application/json' else raw
        return r.status,parsed,(r.headers.get('Set-Cookie') or '').split(';')[0]


class HTTP(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)
        self.serve(True)

    def serve(self,demo,path='demo.sqlite',origin=None,token=None):
        self.app=App(('127.0.0.1',0),self.path/path,self.path/('media-'+path),demo,origin,token)
        self.th=threading.Thread(target=self.app.serve_forever,daemon=True)
        self.th.start()
        self.base='http://127.0.0.1:'+str(self.app.server_address[1])

    def stop(self):
        self.app.shutdown()
        self.th.join()
        self.app.server_close()

    def tearDown(self):
        self.stop()
        self.tmp.cleanup()

    def request(self,path,body=None,cookie=None,csrf=None,origin=None):
        return call(self.base,path,body,cookie,csrf,origin)

    def req(self,action,body,auth,code=200):
        c,t=auth
        status,d,_=self.request('/api/'+action,body,c,t)
        self.assertEqual(status,code,d)
        return d

    def login(self,role):
        status,d,c=self.request('/api/login',{'demoRole':role})
        self.assertEqual(status,200,d)
        return c,d['csrf']

    def test_vertical_flow_replay_restart_roles_and_private_photo(self):
        owner=self.login('OWNER')
        seller=self.login('SELLER')
        sid=self.req('stores',{},seller)['stores'][0]['id']
        outside=next(x['id'] for x in self.req('stores',{},owner)['stores'] if x['id']!=sid)
        img=io.BytesIO()
        Image.new('RGB',(32,35),'#731f32').save(img,'PNG')
        photo=self.req('upload',{'image':'data:image/png;base64,'+base64.b64encode(img.getvalue()).decode()},owner)['photo']
        self.assertEqual(self.request(photo)[0],401)
        self.assertEqual(self.request(photo,cookie=seller[0])[0],200)
        self.req('product-save',{'storeId':sid,'name':'Пальто для сквозного теста','category':'Пальто','photo':photo,
          'variants':[{'size':'46','color':'Графит','price':1249900,'cost':500000,'qty':2}]},owner)
        v=self.req('catalog',{'storeId':sid,'q':'сквозного теста'},seller)['products'][0]['variants'][0]
        self.assertNotIn('cost',v)
        self.req('catalog',{'storeId':outside},seller,403)
        self.req('shift-open',{'storeId':sid},seller)
        sale={'storeId':sid,'requestId':'vertical-test-0001','items':[{'variantId':v['id'],'qty':1}],
              'payments':[{'method':'CASH','amount':300000},{'method':'CARD','amount':949900}]}
        first=self.req('sale',sale,seller)
        self.assertEqual(first,self.req('sale',sale,seller))
        self.assertEqual(self.req('dashboard',{'storeId':sid},owner)['totals']['revenue'],1249900)
        self.req('report-close',{'storeId':sid,'cash':300000,'noncash':949900},seller)
        after=self.req('catalog',{'storeId':sid,'q':'сквозного теста'},seller)['products'][0]['variants'][0]
        self.assertEqual(after['available'],1)
        self.stop()
        self.serve(True)
        self.assertEqual(self.req('dashboard',{'storeId':sid},owner)['totals']['revenue'],1249900)

    def test_no_auth_bad_csrf_and_cross_origin(self):
        self.assertEqual(self.request('/api/stores',{})[0],401)
        owner=self.login('OWNER')
        self.assertEqual(self.request('/api/staff',{},owner[0],csrf='bad')[0],403)
        self.assertEqual(self.request('/api/staff',{},*owner,origin='https://elsewhere.example')[0],403)
        self.req('logout',{},owner)
        self.assertEqual(self.request('/api/staff',{},*owner)[0],401)

    def test_unknown_deny_signed_invitation_one_time_and_revocation(self):
        self.stop()
        token='12345:local-synthetic-test'
        db=init_database(self.path/'closed.sqlite',False)
        db.bootstrap_owner('1234567','Проверочный владелец')
        self.serve(False,'closed.sqlite','https://barior.example',token)
        def signed(tid):
            fields={'auth_date':str(int(time.time())), 'user':json.dumps({'id':tid},separators=(',',':'))}
            check='\n'.join(k+'='+fields[k] for k in sorted(fields))
            fields['hash']=hmac.new(hmac.digest(b'WebAppData',token.encode(),'sha256'),check.encode(),'sha256').hexdigest()
            return urllib.parse.urlencode(fields)
        self.assertEqual(self.request('/api/login',{'demoRole':'OWNER'})[0],403)
        so,do,co=self.request('/api/login',{'initData':signed(1234567)})
        self.assertEqual(so,200,do)
        owner=co,do['csrf']
        st=self.req('store-save',{'name':'Точка теста'},owner)['id']
        u=self.req('staff-save',{'name':'Сотрудник','role':'SELLER','stores':[st]},owner)['id']
        code=self.req('invite',{'userId':u},owner)['code']
        raw=signed(2345678)
        self.assertEqual(self.request('/api/login',{'initData':raw})[0],403)
        s,d,c=self.request('/api/login',{'initData':raw,'invitation':code})
        self.assertEqual(s,200,d)
        self.assertEqual(self.request('/api/login',{'initData':raw,'invitation':code})[0],401)
        self.req('staff-save',{'id':u,'name':'Сотрудник','role':'SELLER','stores':[st],'active':False},owner)
        self.assertEqual(self.request('/api/stores',{},c,d['csrf'])[0],401)

    def test_demo_history_idempotent(self):
        from demo_history import seed_history
        seed_history(self.app.db)
        seed_history(self.app.db)
        c=self.app.db.connect()
        try:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM shift_reports').fetchone()[0],90)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM products').fetchone()[0],50)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM users').fetchone()[0],9)
        finally:
            c.close()

    def test_seller_product_permission(self):
        owner=self.login('OWNER')
        seller=self.login('SELLER')
        sid=self.req('stores',{},seller)['stores'][0]['id']
        target=next(x for x in self.req('staff',{},owner)['staff'] if x['telegramId']=='10004')
        entry={'storeId':sid,'name':'Тест разрешения','category':'Куртки',
               'variants':[{'color':'Чёрный','size':'L','price':20000,'qty':4}]}
        self.req('product-save',entry,seller,403)
        self.req('staff-save',{'id':target['id'],'name':target['name'],'role':target['role'],
                    'stores':target['stores'],'active':True,'canCreateProducts':True},owner)
        self.req('product-save',entry,seller)
        self.assertTrue(self.request('/api/session',cookie=seller[0])[1]['actor']['canCreateProducts'])

    def test_no_cross_environment_database(self):
        with self.assertRaises(RuntimeError):
            init_database(self.path/'demo.sqlite',False)


if __name__=='__main__':
    unittest.main()
