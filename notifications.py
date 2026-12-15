"""Explicit opt-in, private only. Timeout quarantines delivery to avoid auto-duplicates."""
import hashlib
import hmac
import json
from contextlib import closing
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from ledger import js


def rub(amount):
    whole,cent=divmod(abs(int(amount)),100)
    return ('−' if int(amount)<0 else '')+format(whole,',').replace(',',' ')+f',{cent:02d} ₽'


class Notifications:
    def __init__(self, db, telegram, approved=(), before=15, after=30):
        self.db,self.telegram=db,telegram
        self.approved=frozenset(int(x) for x in approved)
        self.before=max(1,min(120,int(before)))
        self.after=max(5,min(1440,int(after)))
        with closing(db.connect()) as c,c:
            marker=c.execute("SELECT value FROM settings WHERE key='barior_mode'").fetchone()
            if not marker or marker[0]!='closed':
                raise RuntimeError('Уведомления работают только с закрытой базой.')
            c.execute("""CREATE TABLE IF NOT EXISTS telegram_delivery(
                message_key TEXT NOT NULL, telegram_id INTEGER NOT NULL, state TEXT NOT NULL
                CHECK(state IN ('pending','sent','uncertain')), message_id INTEGER,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(message_key,telegram_id))""")

    def _send_once(self, key, tid, message, store_id, financial):
        if tid not in self.approved:
            return False
        actor=self.db.actor(str(tid))
        if not actor or str(store_id) not in actor['stores'] or (financial and actor['role'] not in ('OWNER','MANAGER')):
            return False
        with closing(self.db.connect()) as c,c:
            if not c.execute("INSERT OR IGNORE INTO telegram_delivery(message_key,telegram_id,state) VALUES(?,?,'pending')",(key,tid)).rowcount:
                return False
        try:
            answer=self.telegram.api('sendMessage',chat_id=tid,text=message,link_preview_options={'is_disabled':True})
            msg=answer['message_id']
        except Exception:
            with closing(self.db.connect()) as c,c:
                c.execute("UPDATE telegram_delivery SET state='uncertain',updated_at=CURRENT_TIMESTAMP WHERE message_key=? AND telegram_id=?",(key,tid))
            return False
        with closing(self.db.connect()) as c,c:
            c.execute("UPDATE telegram_delivery SET state='sent',message_id=?,updated_at=CURRENT_TIMESTAMP WHERE message_key=? AND telegram_id=?",(msg,key,tid))
        return True

    def tick(self, now=None):
        if not self.approved:
            return 0
        now=now or datetime.now(timezone.utc)
        with closing(self.db.connect()) as c:
            secret=c.execute("SELECT value FROM settings WHERE key='outbox_secret'").fetchone()[0]
            events=c.execute("""SELECT o.*,s.name,COALESCE(m.timezone,'Asia/Novokuznetsk') timezone
                FROM outbox o JOIN stores s ON s.id=o.store_id LEFT JOIN store_meta m ON m.store_id=s.id
                WHERE o.kind='shift.closed' AND o.created_at>=? ORDER BY o.id DESC LIMIT 200""",
                ((now-timedelta(days=2)).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),)).fetchall()
            shifts=c.execute("""SELECT h.id,h.store_id,h.opened_at,u.telegram_id,s.name,
                m.closes,m.timezone FROM shifts h JOIN stores s ON s.id=h.store_id
                JOIN store_meta m ON m.store_id=s.id AND m.active=1 JOIN users u ON u.id=h.user_id
                LEFT JOIN staff_meta um ON um.user_id=u.id
                WHERE h.closed_at IS NULL AND COALESCE(um.active,1)=1""").fetchall()
        sent=0
        for e in events:
            payload=json.loads(e['payload'])
            expected=hmac.new(bytes.fromhex(secret),js([e['store_id'],e['kind'],payload]).encode(),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected,e['signature']):
                continue
            when=datetime.fromisoformat(e['created_at']).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(e['timezone']))
            msg=(f"BARIOR | Смена закрыта\n{e['name']} · {when:%d.%m.%Y %H:%M}\n"
                 f"Наличные фактически: {rub(payload['cash'])}\nБезналичные фактически: {rub(payload['noncash'])}\n"
                 f"Расхождение: {rub(payload['difference'])}\nПодробности: /app")
            for tid in self.approved:
                sent+=self._send_once(f"event:{e['id']}",tid,msg,e['store_id'],True)
        for x in shifts:
            if not x['telegram_id'].isdigit():
                continue
            local=now.astimezone(ZoneInfo(x['timezone']))
            opened=datetime.fromisoformat(x['opened_at']).replace(tzinfo=timezone.utc).astimezone(local.tzinfo)
            hour,minute=map(int,x['closes'].split(':'))
            close=opened.replace(hour=hour,minute=minute,second=0,microsecond=0)
            if close<=opened:
                close+=timedelta(days=1)
            gap=(local-close).total_seconds()
            phase='overdue' if self.after*60<=gap<(self.after+60)*60 else 'soon' if -self.before*60<=gap<0 else None
            if phase:
                msg=(f"BARIOR | {x['name']}. "
                     + ("Отчёт за смену ещё не отправлен." if phase=='overdue' else "Когда закончите работу, не забудьте закрыть смену.")
                     + " Открыть учёт: /app")
                sent+=self._send_once(f"shift:{x['id']}:{phase}",int(x['telegram_id']),msg,x['store_id'],False)
        return sent
