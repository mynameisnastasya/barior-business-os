import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode, parse_qsl

from security import Security, verify_init_data
from telegram_worker import route, web_url

SECRET='42:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'

def sign(d):
    content='\n'.join(f'{k}={v}' for k,v in sorted(d.items()))
    key=hmac.digest(b'WebAppData',SECRET.encode(),'sha256')
    return urlencode(dict(d,hash=hmac.new(key,content.encode(),hashlib.sha256).hexdigest()))

class SecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sec=Security(str(Path(self.tmp.name)/'test.db'))
        self.sec.init()

    def test_init_integrity_expiry_duplicates(self):
        d={'user':'{"id":22}','auth_date':'1500','signature':'test-value'}
        a=sign(d)
        self.assertEqual(verify_init_data(a,SECRET,now=1510),22)
        for bad in (a+'&auth_date=1500', a.replace('test-value','changed'), sign(dict(d,user='{"id":true}')), sign(dict(d,user='{"id":1,"id":2}'))):
            with self.assertRaises(ValueError):verify_init_data(bad,SECRET,now=1510)
        for now in (1400,1900):
            with self.assertRaises(ValueError):verify_init_data(a,SECRET,now=now)

    def test_session_and_replay(self):
        import time
        raw=sign(dict(user=json.dumps(dict(id=22)),auth_date=int(time.time())))
        s=self.sec.login_webapp(raw,SECRET)
        self.assertEqual(self.sec.session(s['token'])['csrf'],s['csrf'])
        reversed_raw=urlencode(list(reversed(parse_qsl(raw))))
        with self.assertRaises(ValueError):self.sec.login_webapp(reversed_raw,SECRET)
        self.sec.revoke_session(s['token'])
        self.assertIsNone(self.sec.session(s['token']))

    def test_browser_single_use(self):
        a=self.sec.issue_browser_token(22)
        b=self.sec.issue_browser_token(22)
        self.assertIsNone(self.sec.redeem_browser_token(a))
        self.assertEqual(self.sec.redeem_browser_token(b)['telegram_id'],22)
        self.assertIsNone(self.sec.redeem_browser_token(b))

    def test_invite_atomic(self):
        import time
        raw=sign(dict(user='{"id":22}',auth_date=int(time.time())))
        inv=self.sec.issue_invitation('staff-id',1)
        with self.assertRaises(ValueError):self.sec.login_webapp(raw,SECRET,invitation=inv,bind=lambda *x:False)
        def bind(c,context,ident):
            self.assertEqual(context['user_id'],'staff-id')
            self.assertEqual(ident,22)
            c.execute('CREATE TABLE linked(id INT)')
        self.assertEqual(self.sec.login_webapp(raw,SECRET,invitation=inv,bind=bind)['telegram_id'],22)
        self.assertFalse(self.sec.consume_invitation(inv,22,bind))

    def test_worker_acl(self):
        from types import SimpleNamespace
        actor=lambda ident: {'id':1,'role':'seller','stores':[1]} if ident=='22' else None
        db=SimpleNamespace(actor=actor)
        update={'message':{'from':{'id':22},'chat':{'type':'private','id':22},'text':'/app'}}
        self.assertIn('#login=',route(update,db,self.sec,web_url('https://example.com/'))['reply_markup']['inline_keyboard'][1][0]['url'])
        update['message']['text']='/report'
        self.assertIn('владельцу',route(update,db,self.sec,'https://example.com/')['text'])
        for kind,ident in [('group',22),('private',23)]:
            update['message']['chat'].update(type=kind,id=ident)
            self.assertIsNone(route(update,db,self.sec,'https://example.com/'))

if __name__=='__main__':
    unittest.main()
