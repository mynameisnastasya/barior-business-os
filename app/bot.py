"""Single-replica bot worker. Production only; private chat and authorized users."""
import logging, os, time, urllib.request, json, secrets
from datetime import datetime, timedelta
from .domain import *
logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
logger=logging.getLogger('barior.bot')
REMIND=int(os.getenv('REMIND_BEFORE_MINUTES','15'));LATE=int(os.getenv('REPORT_LATE_MINUTES','30'))

def tg(method,**data):
    url=f'https://api.telegram.org/bot{TOKEN}/{method}'
    request=urllib.request.Request(url,data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=35) as r:result=json.load(r)
        if not result.get('ok'):raise RuntimeError('Telegram API rejected request')
        return result['result']
    except Exception as e:raise RuntimeError('Telegram request failed: '+type(e).__name__) from None

def send(tid,text,button=True,page='home'):
    data={'chat_id':tid,'text':text}
    if button:data['reply_markup']={'inline_keyboard':[[{'text':'Открыть BARIOR Business','web_app':{'url':ORIGIN+'/?page='+page}}]]}
    return tg('sendMessage',**data)

def handle(update):
    message=update.get('message',{});chat=message.get('chat',{});sender=message.get('from',{})
    if chat.get('type')!='private' or chat.get('id')!=sender.get('id'):return
    tid=str(sender['id']);words=message.get('text','').split(maxsplit=1)
    if not words:return
    cmd=words[0].split('@')[0];text=None;button=True
    with tx(True) as c:
        u=one(c,users,and_(users.c.telegram_id==tid,users.c.active==True))
        if cmd=='/start' and len(words)>1 and words[1].startswith('invite_') and not u:
            try:
                with c.begin_nested():u=bind_invite(c,words[1][7:],tid)
            except Exception:text='Приглашение недействительно. Обратитесь к владельцу.';button=False
        if not u:text=text or 'Доступ закрыт. Получите приглашение у владельца.';button=False
        elif cmd=='/login':
            token=secrets.token_urlsafe(32);c.execute(login_links.insert().values(token_hash=digest(token),user_id=u['id'],expires=now()+300,used=None));text=f'Одноразовая ссылка для браузера (5 минут):\n{ORIGIN}/#login={token}';button=False
        elif cmd in ('/dashboard','/stores'):
            if u['role']!='owner':text='Команда доступна только владельцу.';button=False
            else:
                totals=[];completed=0;ss=scope(c,u)
                for st in ss:
                    day=date_for(st);sr=rows(c,select(shifts).where(shifts.c.store_id==st['id'],shifts.c.business_date==day));keys=[x['id'] for x in sr];r=rows(c,select(reports).where(reports.c.shift_id.in_(keys)));all_sales=rows(c,select(sales).where(sales.c.shift_id.in_(keys)));total=sum(x['total'] for x in all_sales);done=bool(sr) and all(x['closed'] is not None for x in sr) and len(r)==len(sr);completed+=int(done);totals.append((st['name'],total,done))
                text='BARIOR | Сводка за сегодня\n'+'\n'.join(f'{n}: {v/100:,.2f} ₽ · '+('все открытые смены закрыты' if d else 'ожидаются отчёты') for n,v,d in totals)+f'\nОбщая выручка: {sum(x[1] for x in totals)/100:,.2f} ₽\nТочек с закрытыми зарегистрированными сменами: {completed}/{len(ss)}\nСводка предварительная: график выхода сотрудников не ведётся.'
        elif cmd in ('/start','/app','/sales','/stock','/report','/help'):text='BARIOR Business\nРабочее пространство доступно по кнопке ниже.\n/app — приложение · /login — вход в браузере\n/sales — продажи · /stock — склад · /report — отчёт'
        else:text='Используйте /help.'
    if text:send(tid,text,button,{'/sales':'sale','/stock':'stock','/report':'report'}.get(cmd,'home'))

def reminders():
    with tx(True) as c:
        for st in rows(c,select(stores).where(stores.c.active==True)):
            if not st['closes']:continue
            local=datetime.now(ZoneInfo(st['timezone']));h,m=map(int,st['closes'].split(':'));closing=local.replace(hour=h,minute=m,second=0,microsecond=0);day=local.date().isoformat()
            if local<closing-timedelta(minutes=REMIND):continue
            kind='late' if local>=closing+timedelta(minutes=LATE) else 'remind'
            if kind=='remind' and local>=closing:continue
            sh=rows(c,select(shifts).where(shifts.c.store_id==st['id'],shifts.c.closed==None))
            for shift in sh:
                u=one(c,users,and_(users.c.id==shift['user_id'],users.c.active==True));
                if not u or not u['telegram_id']:continue
                try:access(c,u,st['id'])
                except Exception:continue
                notify(c,u,f'{kind}:{shift["id"]}',f'BARIOR | {st["name"]}\n'+('Отчёт просрочен. Закройте смену.' if kind=='late' else f'До закрытия магазина не более {REMIND} мин. Подготовьте отчёт.'))
                if kind=='late':
                    for owner in owners(c):notify(c,owner,f'late:{shift["id"]}:{owner["id"]}',f'BARIOR | Просрочен отчёт\n{st["name"]} · {u["name"]} · {shift["business_date"]}')

def outbox():
    with tx() as c:data=rows(c,select(notifications).where(notifications.c.sent==None,notifications.c.next_attempt<=now()).order_by(notifications.c.created).limit(40))
    for n in data:
        with tx(True) as c:
            u=one(c,users,users.c.id==n['user_id']);active=bool(u and u['active'] and u['telegram_id']);financial=n['dedupe'].startswith(('report:','receipt:','sale:','low:','late:'))
            # Financial notifications created for owners only; check permission again before delivery.
            if not active or (financial and n['dedupe'].startswith(('report:','receipt:','sale:','low:')) and u['role']!='owner'):
                c.execute(notifications.update().where(notifications.c.id==n['id']).values(sent=now()));continue
            try:send(u['telegram_id'],n['text']);c.execute(notifications.update().where(notifications.c.id==n['id']).values(sent=now()))
            except RuntimeError:logger.warning('Delivery failed for notification %s',n['id']);c.execute(notifications.update().where(notifications.c.id==n['id']).values(attempts=n['attempts']+1,next_attempt=now()+min(3600,30*2**min(n['attempts'],7))))

def main():
    if MODE!='production' or not TOKEN or not ORIGIN.startswith('https://'):raise RuntimeError('Bot requires production, HTTPS APP_ORIGIN, TELEGRAM_BOT_TOKEN')
    offset=0
    while True:
        try:
            for u in tg('getUpdates',offset=offset,timeout=15,allowed_updates=['message']):
                try:handle(u)
                except Exception:logger.exception('Update processing failed (no content logged)')
                offset=u['update_id']+1
            reminders();outbox()
        except Exception as e:logger.warning('Bot loop failure: %s',type(e).__name__);time.sleep(5)
if __name__=='__main__':main()
