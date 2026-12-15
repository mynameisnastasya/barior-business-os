from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from notifications import Notifications
from server import init_database


class FakeBot:
    def __init__(self):
        self.out=[]
        self.fail=False
    def api(self,method,**kw):
        self.out.append((method,kw))
        if self.fail: raise TimeoutError()
        return {'message_id':123}


class NotificationsTest(unittest.TestCase):
    def test_scope_dedupe_and_uncertain(self):
        with TemporaryDirectory() as root:
            db=init_database(Path(root)/'closed.sqlite',False)
            owner=db.bootstrap_owner('7770001','Тестовый владелец')
            sid=db.dispatch(owner,'store-save',{'name':'Тестовый магазин'})['id']
            db.dispatch(owner,'staff-save',{'name':'Тестовый продавец','role':'SELLER','stores':[sid],'telegramId':'7770002'})
            seller=db.actor('7770002')
            db.dispatch(seller,'shift-open',{'storeId':sid})
            db.dispatch(seller,'report-close',{'storeId':sid,'cash':0,'noncash':0})
            bot=FakeBot()
            daemon=Notifications(db,bot,[7770001,7770002,7770003])
            self.assertEqual(daemon.tick(),1)
            self.assertEqual(daemon.tick(),0)
            self.assertEqual(len(bot.out),1)
            self.assertEqual(bot.out[0][1]['chat_id'],7770001)
            bot.fail=True
            self.assertFalse(daemon._send_once('timeout',7770001,'тест',sid,True))
            self.assertFalse(daemon._send_once('timeout',7770001,'тест',sid,True))
            self.assertEqual(len(bot.out),2)
            with db.connect() as c:
                self.assertEqual(c.execute("SELECT state FROM telegram_delivery WHERE message_key='timeout'").fetchone()[0],'uncertain')

    def test_demo_blocked(self):
        with TemporaryDirectory() as root:
            db=init_database(Path(root)/'demo.sqlite',True)
            with self.assertRaises(RuntimeError):
                Notifications(db,FakeBot(),[1234567])
