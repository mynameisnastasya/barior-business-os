"""Single-replica Telegram polling worker, never run in demo or on a reused token.

Required: TELEGRAM_BOT_TOKEN, BARIOR_DB_PATH, BARIOR_WEB_URL (HTTPS).
Only authenticated active staff in their own private chat receive replies.
"""
import json
import os
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from ledger import DB, Error
from security import Security
from notifications import Notifications, rub

COMMANDS = {'/sales':'sales.list','/stock':'inventory.list','/report':'reports.sales','/dashboard':'reports.sales'}


def web_url(value):
    p=urlsplit(value)
    if p.scheme != 'https' or not p.hostname or p.username is not None or p.password is not None or p.fragment or p.query:
        raise ValueError('BARIOR_WEB_URL: требуются HTTPS и URL без credentials, query и fragment')
    return value


class Telegram:
    def __init__(self, token):
        if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]{20,}',token):
            raise ValueError('Некорректный TELEGRAM_BOT_TOKEN')
        self._token=token

    def api(self, method, **data):
        url=f'https://api.telegram.org/bot{self._token}/{method}'
        req=Request(url,data=json.dumps(data,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'})
        # URLs with credentials must never be logged, including exceptions.
        with urlopen(req,timeout=40) as response:
            answer=json.load(response)
        if not answer.get('ok'):
            raise RuntimeError('Telegram API отклонил запрос')
        return answer['result']


def route(update, db, security, url):
    m=update.get('message')
    if not isinstance(m,dict): return None
    chat,person=m.get('chat') or {},m.get('from') or {}
    tid=person.get('id')
    if chat.get('type')!='private' or type(tid) is not int or tid<=0 or chat.get('id')!=tid or person.get('is_bot'):
        return None
    actor=db.actor(str(tid))
    if not actor: return None
    args=(m.get('text') or '').split(maxsplit=2)
    if not args:return None
    cmd=args[0].split('@',1)[0].lower()
    stores=[int(store) for store in actor.get('stores',[])]
    def reply(text, **options):
        return dict(chat_id=tid,text=text,link_preview_options={'is_disabled':True},**options)
    if cmd in ('/start','/help'):
        return reply('BARIOR OS\n/app — вход\n/stores — доступные магазины\n/sales и /stock — просмотр'+ ('\n/report и /dashboard — отчёт' if actor['role'].lower()!='seller' else ''))
    if cmd=='/app':
        token=security.issue_browser_token(tid)
        return reply('Открыть BARIOR OS. Вход в браузере действует 2 минуты и только один раз. Не пересылай ссылку.',
                     reply_markup={'inline_keyboard':[[{'text':'Открыть в Telegram','web_app':{'url':url}}],[{'text':'Войти в браузере','url':url+'#login='+token}]]})
    if cmd=='/stores':
        rows=db.dispatch(actor,'stores.list',{}).get('stores',[])
        return reply(('Доступные магазины:\n'+'\n'.join(f"{r['id']}: {r['name']}" for r in rows))[:3500] if rows else 'Нет назначенных магазинов.')
    if cmd not in COMMANDS:return None
    if cmd in ('/report','/dashboard') and actor['role'].lower()=='seller':
        return reply('Отчёт доступен владельцу и менеджеру.')
    if not stores:return reply('Нет назначенных магазинов.')
    if len(args)>2 or (len(args)>1 and not re.fullmatch(r'[1-9][0-9]{0,15}',args[1])):
        return reply(f'Укажи номер магазина: {cmd} 1. Список: /stores.')
    if len(args)==1 and len(stores)!=1:
        return reply(f'Выбери магазин: {cmd} НОМЕР. Список: /stores.')
    sid=int(args[1]) if len(args)>1 else stores[0]
    if sid not in stores:return reply('Нет доступа к этому магазину.')
    result=db.dispatch(actor,COMMANDS[cmd],{'store_id':sid})
    if cmd=='/stock':
        rows=result.get('inventory',[])
        return reply(('Остатки:\n'+'\n'.join(f"{r['sku']}: {r['quantity']} шт." for r in rows[:12]))[:3500] if rows else 'Остатков нет.')
    if cmd=='/sales':
        rows=result.get('sales',[])
        return reply(('Последние продажи:\n'+'\n'.join(f"№{r['id']}: {rub(r['total'])}" for r in rows[:10]))[:3500] if rows else 'Продаж нет.')
    count=result.get('sales_count',0)
    turnover=result.get('turnover',0)
    return reply(f'Магазин №{sid}, за весь период.\nПродаж: {count}\nВыручка: {rub(turnover)}\nПодробности: /app.')


def main():
    path=os.environ['BARIOR_DB_PATH']
    url=web_url(os.environ['BARIOR_WEB_URL'])
    if os.environ.get('BARIOR_DEMO') in ('1','true') or os.environ.get('BARIOR_MODE')=='demo':
        raise SystemExit('Telegram worker disabled in demo')
    if not os.path.isfile(path):
        raise SystemExit('Initialize ledger DB before starting worker')
    api=Telegram(os.environ['TELEGRAM_BOT_TOKEN'])
    db=DB(path)
    security=Security(path)
    security.init()
    approved=[int(x) for x in os.environ.get('BARIOR_NOTIFY_ALLOWLIST','').split(',') if x.strip()]
    notifications=Notifications(db,api,approved,os.environ.get('BARIOR_REMIND_BEFORE','15'),os.environ.get('BARIOR_REMIND_AFTER','30'))
    offset=None
    while True:
        try:
            notifications.tick()
            params=dict(timeout=25,allowed_updates=['message'])
            if offset is not None:params['offset']=offset
            for update in api.api('getUpdates',**params):
                try:
                    response=route(update,db,security,url)
                    if response:api.api('sendMessage',**response)
                except Error:
                    pass
                offset=update['update_id']+1
        except Exception:
            print('Сбой получения или обработки Telegram: повтор через 5 секунд.',flush=True)
            time.sleep(5)


if __name__=='__main__':
    main()
