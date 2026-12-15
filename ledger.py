import sqlite3, json, hashlib, hmac, secrets
from pathlib import Path
from contextlib import closing

class Error(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status

def js(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def number(x, label, minimum=0):
    if type(x) is not int or not minimum <= x <= 100_000_000_000: raise Error(f'Некорректное поле: {label}')
    return x

def word(x, label, maxlen=160):
    if not isinstance(x,str) or not x.strip() or len(x)>maxlen: raise Error(f'Некорректное поле: {label}')
    return x.strip()

class DB:
    def __init__(self,path):
        self.path=path
    def connect(self):
        c=sqlite3.connect(self.path, timeout=10)
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        return c
    def init(self):
        with closing(self.connect()) as c:
            c.executescript(Path(__file__).with_name('schema.sql').read_text())
            for t in ('sales','sale_items','payments','stock_events','audit','outbox','shift_reports','report_reviews','sale_comments'):
                for verb in ('UPDATE','DELETE'):
                    c.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{t}_{verb} BEFORE {verb} ON {t} BEGIN SELECT RAISE(ABORT,'immutable history'); END")
            c.execute("INSERT OR IGNORE INTO settings VALUES('outbox_secret',?)",(secrets.token_hex(32),))
            c.commit()
        return self
    def _actor(self,c,tid):
        u=c.execute('SELECT u.id,u.name,u.role,COALESCE(p.can_create_products,0) can_create_products FROM users u LEFT JOIN staff_meta m ON m.user_id=u.id LEFT JOIN staff_permissions p ON p.user_id=u.id WHERE u.telegram_id=? AND COALESCE(m.active,1)=1',(str(tid),)).fetchone()
        if not u: return None
        q='SELECT id FROM stores ORDER BY id' if u['role']=='owner' else 'SELECT store_id FROM assignments WHERE user_id=? ORDER BY store_id'
        return dict(u,stores=[r[0] for r in c.execute(q,() if u['role']=='owner' else (u['id'],))])
    def actor(self,telegram_id):
        with closing(self.connect()) as c:
            u=self._actor(c,telegram_id)
            return dict(id=str(u['id']),name=u['name'],role=u['role'].upper(),stores=[str(x) for x in u['stores']],canCreateProducts=bool(u['can_create_products'])) if u else None
    def bootstrap_owner(self, telegram_id, name):
        tid=str(telegram_id)
        if not tid.isascii() or not tid.isdigit() or len(tid)>20: raise Error('Некорректный Telegram ID')
        with closing(self.connect()) as c,c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM users WHERE role='owner'").fetchone(): raise Error('Владелец уже настроен',409)
            c.execute("INSERT INTO users(telegram_id,name,role) VALUES(?,?,'owner')",(tid,word(name,'name')))
        return self.actor(tid)
    def bootstrap_demo(self,telegram_id='10001'):
        with closing(self.connect()) as c,c:
            c.execute('BEGIN IMMEDIATE')
            c.execute("INSERT OR IGNORE INTO users(telegram_id,name,role) VALUES(?,'Демо владелец','owner')",(str(telegram_id),))
            c.execute("INSERT OR IGNORE INTO stores(name) VALUES('Основной магазин')")
            c.execute("INSERT OR IGNORE INTO categories(name) VALUES('Одежда')")
            c.execute("INSERT INTO products(name,category_id) SELECT 'Футболка',id FROM categories WHERE name='Одежда' AND NOT EXISTS(SELECT 1 FROM products WHERE name='Футболка')")
            c.execute("INSERT OR IGNORE INTO variants(product_id,sku,name,price,cost) SELECT id,'DEMO-S','Чёрный / S',189000,92000 FROM products WHERE name='Футболка'")
            u=self._actor(c,telegram_id)
            if c.execute("INSERT OR IGNORE INTO settings VALUES('demo_stock','1')").rowcount:
                sid=c.execute("SELECT id FROM stores WHERE name='Основной магазин'").fetchone()[0]
                vid=c.execute("SELECT id FROM variants WHERE sku='DEMO-S'").fetchone()[0]
                self.stock(c,sid,vid,18,u['id'],'demo seed')
            if c.execute("INSERT OR IGNORE INTO settings VALUES('demo_catalog_v2','1')").rowcount:
                for name in ('Северный магазин','Южный магазин'):
                    c.execute('INSERT OR IGNORE INTO stores(name) VALUES(?)',(name,))
                sids=[r[0] for r in c.execute('SELECT id FROM stores ORDER BY id LIMIT 3')]
                for idx,(role,name) in enumerate([('manager','Менеджер Анна'),('manager','Менеджер Илья')]+[('seller',f'Продавец {i}') for i in range(1,7)],10002):
                    c.execute('INSERT OR IGNORE INTO users(telegram_id,name,role) VALUES(?,?,?)',(str(idx),name,role))
                    staff=c.execute('SELECT id FROM users WHERE telegram_id=?',(str(idx),)).fetchone()[0]
                    for sid in (sids[:2] if idx==10002 else ([sids[-1]] if idx==10003 else [sids[(idx-10004)%len(sids)]])):
                        c.execute('INSERT OR IGNORE INTO assignments VALUES(?,?)',(staff,sid))
                for idx in range(2,51):
                    category=('Одежда','Аксессуары','Обувь')[(idx-2)%3]
                    c.execute('INSERT OR IGNORE INTO categories(name) VALUES(?)',(category,))
                    pid=c.execute('INSERT INTO products(name,category_id) SELECT ?,id FROM categories WHERE name=?',(f'{category} · модель {idx:02d}',category)).lastrowid
                    c.execute('INSERT INTO product_meta VALUES(?,?,?,?)',(pid,f'DEMO-{idx:02d}','BARIOR',''))
                    for size in ('S','M'):
                        vid=c.execute('INSERT INTO variants(product_id,sku,name,price,cost) VALUES(?,?,?,?,?)',(pid,f'DEMO-{idx:02d}-{size}',size+' / Чёрный',129000+idx*5000,59000+idx*2000)).lastrowid
                        c.execute('INSERT INTO variant_meta VALUES(?,?,?)',(vid,size,'Чёрный'))
                        for sid in sids:self.stock(c,sid,vid,2+idx%6,u['id'],'demo seed')
                v=c.execute("SELECT id FROM variants WHERE sku='DEMO-S'").fetchone()[0]
                c.execute("INSERT OR IGNORE INTO variant_meta VALUES(?,'S','Чёрный')",(v,))
            return u
    def audit(self,c,u,s,a,d):
        c.execute('INSERT INTO audit(user_id,store_id,action,details) VALUES(?,?,?,?)',(u['id'],s,a,js(d)))
    def out(self,c,s,kind,d):
        payload=js(d)
        key=c.execute("SELECT value FROM settings WHERE key='outbox_secret'").fetchone()[0]
        sig=hmac.new(bytes.fromhex(key),js([s,kind,d]).encode(),hashlib.sha256).hexdigest()
        c.execute('INSERT INTO outbox(store_id,kind,payload,signature) VALUES(?,?,?,?)',(s,kind,payload,sig))
    def stock(self,c,s,v,delta,u,reason,sale=None):
        if not c.execute('SELECT 1 FROM variants WHERE id=?',(v,)).fetchone(): raise Error('Вариант не найден',404)
        r=c.execute('SELECT quantity FROM inventory WHERE store_id=? AND variant_id=?',(s,v)).fetchone()
        new=(r[0] if r else 0)+delta
        if not 0<=new<=1000000: raise Error('Недостаточный или недопустимый остаток',409)
        c.execute('INSERT INTO inventory VALUES(?,?,?) ON CONFLICT(store_id,variant_id) DO UPDATE SET quantity=excluded.quantity',(s,v,new))
        c.execute('INSERT INTO stock_events(store_id,variant_id,delta,user_id,reason,sale_id) VALUES(?,?,?,?,?,?)',(s,v,delta,u,reason,sale))
        return new
    def dispatch(self, actor, action, data):
        if not isinstance(actor,dict) or not actor.get('id'): raise Error('Требуется вход',401)
        if not isinstance(data,dict): raise Error('Нужен JSON-объект')
        if action in self.canonical: return self.api(actor,action,data)
        aliases={'bootstrap':'me','catalog':'products.list','inventory':'inventory.list','report':'reports.sales','shift.open':'shifts.open','shift.close':'shifts.close','shift.current':'shifts.current','sale.create':'sales.create','stock.adjust':'inventory.adjust','products':'products.list','stores':'stores.list','users':'users.list','outbox':'outbox.list','analytics':'reports.sales','stock.transfer':'inventory.transfer'}
        action=aliases.get(action,action)
        reads={'me','stores.list','users.list','products.list','categories.list','inventory.list','shifts.current','sales.list','reports.sales','audit.list','outbox.list','inventory.history'}
        writes={'stores.create','users.create','users.assign','categories.create','products.create','variants.create','inventory.adjust','inventory.transfer','shifts.open','shifts.close','sales.create'}
        if action not in reads|writes: raise Error('Действие не найдено',404)
        d=dict(data)
        c=self.connect()
        try:
            c.execute('BEGIN IMMEDIATE' if action in writes else 'BEGIN')
            row=c.execute('SELECT telegram_id FROM users WHERE id=?',(actor['id'],)).fetchone()
            if not row: raise Error('Требуется вход',401)
            u=self._actor(c,row[0]); role=u['role']
            owner={'stores.create','users.create','users.assign','users.list','outbox.list','audit.list'}
            elevated={'categories.create','products.create','variants.create','inventory.adjust','inventory.transfer','inventory.history','reports.sales'}
            if (action in owner and role!='owner') or (action in elevated and role=='seller'): raise Error('Нет прав',403)
            s=d.get('store_id')
            if s is not None:
                s=self.store(c,u,s)
            key=None
            if action in writes:
                key=word(d.pop('idempotency_key',d.pop('request_id',None)),'idempotency_key',120)
                try: req=hashlib.sha256(js(d).encode()).hexdigest()
                except (ValueError,TypeError): raise Error('Некорректный запрос')
                p=c.execute('SELECT request_hash,result FROM idempotency WHERE user_id=? AND action=? AND key=?',(u['id'],action,key)).fetchone()
                if p:
                    if p[0]!=req: raise Error('Ключ уже использован с другими параметрами',409)
                    return json.loads(p[1])
            result=self._apply(c,u,s,action,d)
            if key is not None:
                self.audit(c,u,s,action,result)
                c.execute('INSERT INTO idempotency VALUES(?,?,?,?,?)',(u['id'],action,key,req,js(result)))
            c.commit()
            return result
        except sqlite3.IntegrityError as e:
            raise Error('Конфликт или связанная запись не найдена',409) from e
        finally: c.close()
    def store(self,c,u,s):
        s=number(s,'store_id',1)
        if s not in u['stores']: raise Error('Нет доступа к магазину',403)
        return s
    def _apply(self,c,u,s,a,d):
        def rows(q,p=()): return [dict(r) for r in c.execute(q,p)]
        def insert(q,p): return c.execute(q,p).lastrowid
        def n(k,mi=0): return number(d.get(k),k,mi)
        def w(k): return word(d.get(k),k)
        role=u['role']; uid=u['id']
        if a=='me': return {'actor':u, 'stores':[r for r in rows('SELECT * FROM stores') if r['id'] in u['stores']]}
        if a=='stores.list': return {'stores':[r for r in rows('SELECT * FROM stores') if r['id'] in u['stores']]}
        if a=='stores.create': return {'id':insert('INSERT INTO stores(name) VALUES(?)',(w('name'),))}
        if a=='users.list': return {'users':[dict(r,stores=[a[0] for a in c.execute('SELECT store_id FROM assignments WHERE user_id=?',(r['id'],))]) for r in rows('SELECT * FROM users')]}
        if a=='users.create':
            rr=w('role')
            if rr not in ('owner','manager','seller'): raise Error('Неизвестная роль')
            tid=str(d.get('telegram_id',''))
            if not tid.isascii() or not tid.isdigit() or not 1<=len(tid)<=20: raise Error('Некорректный Telegram ID')
            id=insert('INSERT INTO users(telegram_id,name,role) VALUES(?,?,?)',(tid,w('name'),rr))
            stores=d.get('store_ids',d.get('stores',[]))
            if not isinstance(stores,list): raise Error('Неверные назначения')
            for sid in set(stores): c.execute('INSERT INTO assignments VALUES(?,?)',(id,self.store(c,u,sid)))
            return {'id':id}
        if a=='users.assign':
            c.execute('INSERT OR IGNORE INTO assignments VALUES(?,?)',(n('user_id',1),self.store(c,u,s)))
            return {'assigned':True}
        if a=='categories.list': return {'categories':rows('SELECT * FROM categories ORDER BY name')}
        if a=='categories.create': return {'id':insert('INSERT INTO categories(name) VALUES(?)',(w('name'),))}
        if a=='products.create':
            cat=d.get('category_id'); cat=number(cat,'category_id',1) if cat is not None else None
            id=insert('INSERT INTO products(name,category_id) VALUES(?,?)',(w('name'),cat))
            if d.get('sku'):
                vid=insert('INSERT INTO variants(product_id,sku,name,price,cost) VALUES(?,?,?,?,?)',(id,w('sku'),d.get('variant_name') or w('name'),n('price'),n('cost')))
                return {'id':id,'variant_id':vid}
            return {'id':id}
        if a=='variants.create': return {'id':insert('INSERT INTO variants(product_id,sku,name,price,cost) VALUES(?,?,?,?,?)',(n('product_id',1),w('sku'),w('name'),n('price'),n('cost')))}
        if a=='products.list':
            cols='v.id,v.product_id,v.sku,v.name,v.price'+(',v.cost' if role!='seller' else '')
            return {'products':rows('SELECT * FROM products ORDER BY id'),'variants':rows('SELECT '+cols+' FROM variants v ORDER BY v.id'),'categories':rows('SELECT * FROM categories ORDER BY name')}
        if a=='inventory.transfer':
            s=self.store(c,u,d.get('from_store_id',s)); t=self.store(c,u,d.get('to_store_id'))
            if s==t: raise Error('Выберите разные магазины')
            v,qty=n('variant_id',1),n('quantity',1)
            src=self.stock(c,s,v,-qty,uid,'transfer out'); dst=self.stock(c,t,v,qty,uid,'transfer in')
            return {'from_store_id':s,'to_store_id':t,'variant_id':v,'source_quantity':src,'target_quantity':dst}
        if a in ('audit.list','outbox.list'):
            table='audit' if a=='audit.list' else 'outbox'
            return {table:rows(f'SELECT * FROM {table}'+(' WHERE store_id=?' if s else '')+' ORDER BY id DESC LIMIT 200',(s,) if s else ())}
        s=self.store(c,u,s)
        if a=='inventory.list':
            cols='v.id AS variant_id,v.sku,v.name AS variant_name,v.price,p.id AS product_id,p.name AS product_name,COALESCE(i.quantity,0) AS quantity'+(',v.cost' if role!='seller' else '')
            return {'inventory':rows('SELECT '+cols+' FROM variants v JOIN products p ON p.id=v.product_id LEFT JOIN inventory i ON i.variant_id=v.id AND i.store_id=? ORDER BY p.name,v.sku',(s,))}
        if a=='inventory.history': return {'events':rows('SELECT * FROM stock_events WHERE store_id=? ORDER BY id DESC LIMIT 200',(s,))}
        if a=='inventory.adjust':
            v=n('variant_id',1)
            delta=number(d.get('delta'), 'delta',-1000000)
            if not delta: raise Error('Корректировка не может быть нулевой')
            return {'variant_id':v,'quantity':self.stock(c,s,v,delta,uid,w('reason'))}
        if a=='shifts.current':
            r=c.execute('SELECT * FROM shifts WHERE store_id=? AND user_id=? AND closed_at IS NULL',(s,uid)).fetchone()
            return {'shift':dict(r) if r else None}
        if a=='shifts.open':
            op=number(d.get('opening',d.get('opening_cash',0)),'opening')
            id=insert('INSERT INTO shifts(store_id,user_id,opening) VALUES(?,?,?)',(s,uid,op))
            return {'id':id,'shift':dict(c.execute('SELECT * FROM shifts WHERE id=?',(id,)).fetchone())}
        if a in ('shifts.close','sales.create'):
            si=n('shift_id',1)
            sr=c.execute('SELECT * FROM shifts WHERE store_id=? AND id=?',(s,si)).fetchone()
            if not sr or (sr['user_id']!=uid and (a=='sales.create' or role=='seller')): raise Error('Смена не найдена',404)
            if sr['closed_at']: raise Error('Смена закрыта',409)
            if a=='shifts.close':
                counted=number(d.get('counted',d.get('counted_cash')),'counted')
                summed=c.execute("SELECT COALESCE(SUM(p.amount),0) FROM payments p JOIN sales sa ON sa.id=p.sale_id WHERE sa.shift_id=? AND p.method='cash'",(si,)).fetchone()[0]
                expected=sr['opening']+summed
                result={'id':si,'counted':counted,'expected':expected,'difference':counted-expected}
                c.execute('UPDATE shifts SET closed_at=CURRENT_TIMESTAMP,counted=?,expected=?,difference=? WHERE id=?',(counted,expected,counted-expected,si))
                self.out(c,s,'shift.closed',result)
                return result
            items=d.get('items'); pays=d.get('payments')
            if not isinstance(items,list) or not 1<=len(items)<=100 or not isinstance(pays,list) or not 1<=len(pays)<=10: raise Error('Нужны позиции и оплаты')
            variants={}
            for i in items:
                if not isinstance(i,dict): raise Error('Некорректная позиция')
                v=number(i.get('variant_id'),'variant_id',1)
                qty=number(i.get('quantity',i.get('qty')),'quantity',1)
                variants[v]=variants.get(v,0)+qty
            sale=[]; total=0
            for v,qty in variants.items():
                p=c.execute('SELECT price,cost FROM variants WHERE id=?',(v,)).fetchone()
                if not p: raise Error('Вариант не найден',404)
                total+=qty*p['price']
                sale.append((v,qty,p['price'],p['cost']))
            number(total,'total',1)
            pay=[]
            for p in pays:
                if not isinstance(p,dict) or p.get('method') not in ('cash','card','transfer','other'): raise Error('Некорректный способ оплаты')
                pay.append((p['method'],number(p.get('amount'),'amount',1)))
            if sum(x[1] for x in pay)!=total: raise Error('Оплата не совпадает с суммой продажи')
            id=insert('INSERT INTO sales(store_id,shift_id,user_id,total) VALUES(?,?,?,?)',(s,si,uid,total))
            for v,qty,price,cost in sale:
                self.stock(c,s,v,-qty,uid,'sale',id)
                c.execute('INSERT INTO sale_items VALUES(?,?,?,?,?)',(id,v,qty,price,cost))
            c.executemany('INSERT INTO payments(sale_id,method,amount) VALUES(?,?,?)',[(id,*p) for p in pay])
            result={'id':id,'sale_id':id,'total':total}
            self.out(c,s,'sale.created',result)
            return result
        if a=='sales.list':
            return {'sales':rows('SELECT * FROM sales WHERE store_id=?'+(' AND user_id=?' if role=='seller' else '')+' ORDER BY id DESC LIMIT 200',(s,uid) if role=='seller' else (s,))}
        if a=='reports.sales':
            rr=c.execute('SELECT COUNT(*) AS sales_count,COALESCE(SUM(total),0) AS turnover FROM sales WHERE store_id=?',(s,)).fetchone()
            goods=c.execute('SELECT COALESCE(SUM(i.cost*i.quantity),0) FROM sale_items i JOIN sales x ON x.id=i.sale_id WHERE x.store_id=?',(s,)).fetchone()[0]
            payments=rows('SELECT p.method,SUM(p.amount) AS amount FROM payments p JOIN sales x ON x.id=p.sale_id WHERE x.store_id=? GROUP BY p.method',(s,))
            return dict(rr,cost=goods,profit=rr['turnover']-goods,payments=payments)
        raise Error('Действие не найдено',404)
    canonical={'stores','store-save','staff','staff-save','catalog','product-save','stock','shift','shift-open','sale','report-close','reports','report-review','dashboard'}
    def link_staff(self,uid,tgid,c=None):
        if c is None:
            with closing(self.connect()) as conn,conn:
                conn.execute('BEGIN IMMEDIATE'); return self.link_staff(uid,tgid,conn)
        row=c.execute('SELECT u.telegram_id,COALESCE(m.active,1) FROM users u LEFT JOIN staff_meta m ON m.user_id=u.id WHERE u.id=?',(uid,)).fetchone()
        if not row or not row[1] or not row[0].startswith('pending:'): raise Error('Приглашение недоступно',409)
        try: c.execute('UPDATE users SET telegram_id=? WHERE id=?',(str(tgid),uid))
        except sqlite3.IntegrityError as e: raise Error('Telegram уже привязан',409) from e
        return self._actor(c,tgid)
    def bind_invite(self,c,inv,tgid):
        return self.link_staff(inv['user_id'],tgid,c)
    def api(self,actor,a,d):
        if not isinstance(actor,dict) or not actor.get('id'): raise Error('Требуется вход',401)
        if not isinstance(d,dict): raise Error('Нужен JSON')
        reads={'stores','staff','catalog','stock','shift','reports','dashboard'}
        with closing(self.connect()) as c,c:
            c.execute('BEGIN' if a in reads else 'BEGIN IMMEDIATE')
            def row(q,p=()): return c.execute(q,p).fetchone()
            def rows(q,p=()): return [dict(r) for r in c.execute(q,p)]
            def add(q,p): return c.execute(q,p).lastrowid
            def ident(x):
                if isinstance(x,str) and x.isascii() and x.isdigit(): x=int(x)
                return number(x,'id',1)
            who=row('SELECT telegram_id FROM users WHERE id=?',(ident(actor['id']),))
            u=self._actor(c,who[0]) if who else None
            if not u: raise Error('Требуется вход',401)
            uid=u['id']; role=u['role']; sid=d.get('storeId')
            if sid is not None: sid=self.store(c,u,ident(sid))
            if a in {'store-save','staff-save','staff'} and role!='owner': raise Error('Нет прав',403)
            if role=='seller' and (a in {'report-review','dashboard'} or (a=='product-save' and not u['can_create_products'])): raise Error('Нет прав',403)
            if a in {'catalog','stock','product-save','shift','shift-open','sale','report-close'}:
                if sid is None: raise Error('Выберите магазин')
                if not row('SELECT 1 FROM stores s LEFT JOIN store_meta m ON m.store_id=s.id WHERE s.id=? AND COALESCE(m.active,1)=1',(sid,)): raise Error('Магазин неактивен',409)
            key=d.get('requestId',d.get('idempotency_key'))
            if a=='sale' or key is not None:
                key=word(key,'requestId',120)
                try: digest=hashlib.sha256(js(d).encode()).hexdigest()
                except (ValueError,TypeError): raise Error('Некорректный запрос')
                prev=row('SELECT request_hash,result FROM idempotency WHERE user_id=? AND action=? AND key=?',(uid,a,key))
                if prev:
                    if digest!=prev[0]: raise Error('Ключ уже использован с другими параметрами',409)
                    return json.loads(prev[1])
            try: out=self._canonical(c,u,sid,a,d,row,rows,add,ident)
            except sqlite3.IntegrityError as e: raise Error('Конфликт записи',409) from e
            if a not in reads:
                self.audit(c,u,sid,a,{'id':out.get('id')})
                if key is not None: c.execute('INSERT INTO idempotency VALUES(?,?,?,?,?)',(uid,a,key,digest,js(out)))
            return out
    def _canonical(self,c,u,s,a,d,row,rows,add,ident):
        uid=u['id']; role=u['role']
        def text(k,maxlen=200):
            v=d.get(k,'')
            if not isinstance(v,str) or len(v)>maxlen: raise Error('Некорректное поле '+k)
            return v.strip()
        def utc(x): return x.replace(' ','T')+'Z' if x else None
        def flag(k,default):
            v=d.get(k,default)
            if type(v) is not bool: raise Error('Некорректное поле '+k)
            return int(v)
        def stores():
            rr=rows("SELECT s.id,s.name,COALESCE(m.address,'') address,COALESCE(m.timezone,'Asia/Novokuznetsk') timezone,COALESCE(m.opens,'09:00') opens,COALESCE(m.closes,'21:00') closes,COALESCE(m.strict,0) strict,COALESCE(m.active,1) active FROM stores s LEFT JOIN store_meta m ON m.store_id=s.id ORDER BY s.id")
            return [dict(x,id=str(x['id']),active=bool(x['active']),strict=bool(x['strict'])) for x in rr if x['id'] in u['stores'] and (role=='owner' or x['active'])]
        if a=='stores': return {'stores':stores()}
        if a=='store-save':
            import re
            from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
            id=ident(d['id']) if d.get('id') is not None else None
            name=word(d.get('name'),'name'); tz=d.get('timezone','Asia/Novokuznetsk')
            op=d.get('opens','09:00'); cl=d.get('closes','21:00')
            if not all(isinstance(v,str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',v) for v in (op,cl)): raise Error('Некорректное время')
            try: ZoneInfo(tz)
            except (TypeError,ValueError,ZoneInfoNotFoundError): raise Error('Некорректный часовой пояс')
            if id is None: id=add('INSERT INTO stores(name) VALUES(?)',(name,))
            elif not c.execute('UPDATE stores SET name=? WHERE id=?',(name,id)).rowcount: raise Error('Магазин не найден',404)
            c.execute('INSERT OR REPLACE INTO store_meta VALUES(?,?,?,?,?,?,?)',(id,text('address'),tz,op,cl,flag('strict',False),flag('active',True)))
            return {'id':str(id)}
        if a=='staff':
            rr=rows('SELECT u.*,COALESCE(m.active,1) active,COALESCE(p.can_create_products,0) can_create_products FROM users u LEFT JOIN staff_meta m ON m.user_id=u.id LEFT JOIN staff_permissions p ON p.user_id=u.id')
            return {'staff':[dict(id=str(x['id']),name=x['name'],role=x['role'].upper(),active=bool(x['active']),canCreateProducts=bool(x['can_create_products']),stores=[str(z[0]) for z in c.execute('SELECT store_id FROM assignments WHERE user_id=?',(x['id'],))],telegramId=None if x['telegram_id'].startswith('pending:') else x['telegram_id']) for x in rr]}
        if a=='staff-save':
            id=ident(d['id']) if d.get('id') is not None else None
            rr=str(d.get('role','')).lower(); name=word(d.get('name'),'name'); active=flag('active',True)
            if rr not in ('owner','manager','seller'): raise Error('Неизвестная роль')
            if id==uid and (not active or rr!='owner'): raise Error('Нельзя отключить собственный доступ',409)
            tids=d.get('stores',[])
            if not isinstance(tids,list): raise Error('Некорректные магазины')
            assigned={self.store(c,u,ident(x)) for x in tids}
            tid=d.get('telegramId')
            if tid is not None:
                tid=str(tid)
                if not tid.isascii() or not tid.isdigit() or len(tid)>20: raise Error('Некорректный Telegram ID')
            if id is None:
                id=add('INSERT INTO users(telegram_id,name,role) VALUES(?,?,?)',(tid or 'pending:'+secrets.token_hex(12),name,rr))
            else:
                old=row('SELECT telegram_id FROM users WHERE id=?',(id,))
                if not old: raise Error('Сотрудник не найден',404)
                if tid and tid!=old[0]: raise Error('Привязка через приглашение',409)
                c.execute('UPDATE users SET name=?,role=? WHERE id=?',(name,rr,id))
            c.execute('INSERT OR REPLACE INTO staff_meta VALUES(?,?)',(id,active))
            if 'canCreateProducts' in d: c.execute('INSERT OR REPLACE INTO staff_permissions VALUES(?,?)',(id,flag('canCreateProducts',False)))
            c.execute('DELETE FROM assignments WHERE user_id=?',(id,))
            c.executemany('INSERT INTO assignments VALUES(?,?)',[(id,x) for x in assigned])
            return {'id':str(id)}
        if a=='product-save':
            name=word(d.get('name'),'name'); cat=word(d.get('category'),'category'); brand=text('brand'); photo=text('photo',500)
            import re
            if photo and not re.fullmatch(r'/media/[A-Za-z0-9_.-]+',photo): raise Error('Некорректное фото')
            vs=d.get('variants')
            if not isinstance(vs,list) or not 1<=len(vs)<=100: raise Error('Добавьте варианты')
            c.execute('INSERT OR IGNORE INTO categories(name) VALUES(?)',(cat,))
            pro=add('INSERT INTO products(name,category_id) SELECT ?,id FROM categories WHERE name=?',(name,cat))
            article=text('article') or f'P{pro:05}'
            c.execute('INSERT INTO product_meta VALUES(?,?,?,?)',(pro,article,brand,photo))
            for index,v in enumerate(vs,1):
                if not isinstance(v,dict): raise Error('Некорректный вариант')
                size=word(v.get('size'),'size',60); color=word(v.get('color'),'color',60)
                sku=word(v.get('sku') or f'{article}-{index}','sku',80)
                pi=number(v.get('price'),'price',1); co=number(v.get('cost',0),'cost'); qty=number(v.get('qty',0),'qty')
                vid=add('INSERT INTO variants(product_id,sku,name,price,cost) VALUES(?,?,?,?,?)',(pro,sku,size+' / '+color,pi,co))
                c.execute('INSERT INTO variant_meta VALUES(?,?,?)',(vid,size,color))
                if role=='seller' and co: raise Error('Себестоимость может добавить управляющий или владелец',403)
                if qty:self.stock(c,s,vid,qty,uid,'initial')
            return {'id':str(pro)}
        if a in ('catalog','stock'):
            q=text('q').casefold()
            cats=[r[0] for r in c.execute('SELECT name FROM categories ORDER BY name')]
            prod=rows("SELECT p.id,p.name,COALESCE(c.name,'') category,COALESCE(m.article,'') article,COALESCE(m.brand,'') brand,COALESCE(m.photo,'') photo FROM products p LEFT JOIN categories c ON c.id=p.category_id LEFT JOIN product_meta m ON m.product_id=p.id ORDER BY p.name")
            allv=rows("SELECT v.id,v.product_id,v.sku,v.price,v.cost,COALESCE(m.size,'') size,COALESCE(m.color,'') color,COALESCE(i.quantity,0) available FROM variants v LEFT JOIN variant_meta m ON m.variant_id=v.id LEFT JOIN inventory i ON i.variant_id=v.id AND i.store_id=?",(s,))
            for p in prod:
                pid=p['id']; p['id']=str(pid); p['variants']=[]
                for v in [x for x in allv if x['product_id']==pid]:
                    v=dict(v,id=str(v['id']));v.pop('product_id')
                    if role=='seller':v.pop('cost')
                    p['variants'].append(v)
            return {'products':[p for p in prod if not q or q in ' '.join([p['name'],p['article'],p['category'],p['brand']]+[v['sku'] for v in p['variants']]).casefold()], 'categories':cats}
        def totals(where,p):
            rr=dict(row('SELECT COALESCE(SUM(total),0) revenue,COUNT(*) sales FROM sales x WHERE '+where,p))
            gg=row('SELECT COALESCE(SUM(i.quantity),0),COALESCE(SUM(i.cost*i.quantity),0) FROM sale_items i JOIN sales x ON x.id=i.sale_id WHERE '+where,p)
            cash,noncash=row("SELECT COALESCE(SUM(CASE WHEN pp.method='cash' THEN pp.amount ELSE 0 END),0),COALESCE(SUM(CASE WHEN pp.method!='cash' THEN pp.amount ELSE 0 END),0) FROM payments pp JOIN sales x ON x.id=pp.sale_id WHERE "+where,p)
            rr.update(units=gg[0],average=rr['revenue']//rr['sales'] if rr['sales'] else 0,cash=cash,noncash=noncash)
            if role!='seller' and a=='dashboard':rr.update(cost=gg[1],gross=rr['revenue']-gg[1])
            return rr
        def reportlist():
            allowed=[s] if s else u['stores']
            if not allowed:return []
            where='r.store_id IN ('+','.join('?' for _ in allowed)+')'
            pp=list(allowed)
            if role=='seller': where+=' AND r.user_id=?'; pp.append(uid)
            rr=rows("SELECT r.*,t.name store_name,COALESCE((SELECT status FROM report_reviews WHERE report_id=r.id ORDER BY id DESC LIMIT 1),'SUBMITTED') status,(SELECT comment FROM report_reviews WHERE report_id=r.id ORDER BY id DESC LIMIT 1) review_comment FROM shift_reports r JOIN stores t ON t.id=r.store_id WHERE "+where+' ORDER BY r.id DESC LIMIT 200',pp)
            return [dict(id=str(x['id']),shiftId=str(x['shift_id']),storeId=str(x['store_id']),storeName=x['store_name'],openedBy=str(x['user_id']),cash=x['cash'],noncash=x['noncash'],expense=x['expense'],expectedCash=x['expected_cash'],expectedNoncash=x['expected_noncash'],difference=x['cash']-x['expected_cash']+x['noncash']-x['expected_noncash'],comment=x['comment'],reviewComment=x['review_comment'],createdAt=utc(x['created_at']),status=x['status']) for x in rr]
        if a=='reports': return {'reports':reportlist()}
        if a=='report-review':
            id=ident(d.get('id')); r=row('SELECT store_id FROM shift_reports WHERE id=?',(id,))
            if not r or r[0] not in u['stores']: raise Error('Отчёт не найден',404)
            status=str(d.get('status','')).upper()
            if status not in ('APPROVED','REJECTED','NEEDS_REVIEW','RETURNED'): raise Error('Некорректный статус')
            c.execute('INSERT INTO report_reviews(report_id,user_id,status,comment) VALUES(?,?,?,?)',(id,uid,status,text('comment',2000)))
            return {'id':str(id),'status':status}
        if a=='dashboard':
            from datetime import date,datetime,timezone
            from zoneinfo import ZoneInfo
            tzs={int(x['id']):x['timezone'] for x in stores()}
            def business_date(stamp,sid):
                return datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tzs.get(sid,'Asia/Novokuznetsk'))).date().isoformat()
            c.create_function('business_date',2,business_date)
            params=[s] if s is not None else u['stores']
            cond='x.store_id IN ('+(','.join('?' for _ in params) or 'NULL')+')'
            for k,operator in [('from','>='),('to','<=')]:
                if d.get(k):
                    try: day=date.fromisoformat(d[k]).isoformat()
                    except (TypeError,ValueError): raise Error('Некорректная дата')
                    cond+=' AND business_date(x.created_at,x.store_id)'+operator+'?';params.append(day)
            places=[]
            for st in stores():
                if s and str(s)!=st['id']:continue
                t=totals(cond+' AND x.store_id=?',params+[int(st['id'])]); places.append(dict(id=st['id'],name=st['name'],revenue=t['revenue'],sales=t['sales'],units=t['units']))
            return {'totals':totals(cond,params),'stores':places,'days':rows('SELECT business_date(x.created_at,x.store_id) date,SUM(x.total) revenue FROM sales x WHERE '+cond+' GROUP BY business_date(x.created_at,x.store_id) ORDER BY business_date(x.created_at,x.store_id)',params),'reports':reportlist()}
        current=row('SELECT * FROM shifts WHERE store_id=? AND user_id=? AND closed_at IS NULL',(s,uid))
        if a=='shift':
            shift=None if not current else {'id':str(current['id']),'openedAt':utc(current['opened_at']),'status':'OPEN'}
            p=(current['id'],) if current else (-1,)
            sale=rows('SELECT x.id,x.total,COALESCE(SUM(i.quantity),0) units FROM sales x LEFT JOIN sale_items i ON i.sale_id=x.id WHERE x.shift_id=? GROUP BY x.id ORDER BY x.id DESC',p)
            return {'shift':shift,'sales':[dict(x,id=str(x['id'])) for x in sale],'totals':totals('x.shift_id=?',p)}
        if a=='shift-open':
            if current: return {'id':str(current['id']),'shift':{'id':str(current['id']),'openedAt':utc(current['opened_at']),'status':'OPEN'}}
            op=number(d.get('opening',0),'opening')
            id=add('INSERT INTO shifts(store_id,user_id,opening) VALUES(?,?,?)',(s,uid,op))
            stamp=row('SELECT opened_at FROM shifts WHERE id=?',(id,))[0]
            return {'id':str(id),'shift':{'id':str(id),'openedAt':utc(stamp),'status':'OPEN'}}
        if not current: raise Error('Сначала откройте смену',409)
        shift_id=current['id']
        if a=='report-close':
            cash=number(d.get('cash'),'cash'); noncash=number(d.get('noncash'),'noncash'); expense=number(d.get('expense',0),'expense')
            ts=totals('x.shift_id=?',(shift_id,))
            expected_cash=ts['cash']+current['opening']-expense
            expected_noncash=ts['noncash']; diff=cash-expected_cash+noncash-expected_noncash
            comment=text('comment',2000)
            if (cash!=expected_cash or noncash!=expected_noncash or expense) and not comment: raise Error('Объясните расхождение или расход')
            id=add('INSERT INTO shift_reports(shift_id,store_id,user_id,cash,noncash,expense,expected_cash,expected_noncash,comment) VALUES(?,?,?,?,?,?,?,?,?)',(shift_id,s,uid,cash,noncash,expense,expected_cash,expected_noncash,comment))
            c.execute('UPDATE shifts SET closed_at=CURRENT_TIMESTAMP,counted=?,expected=?,difference=? WHERE id=?',(cash,expected_cash,cash-expected_cash,shift_id))
            out={'id':str(id),'status':'SUBMITTED','cash':cash,'noncash':noncash,'expectedCash':expected_cash,'expectedNoncash':expected_noncash,'difference':diff}
            self.out(c,s,'shift.closed',out);return out
        if a=='sale':
            items=d.get('items'); pays=d.get('payments')
            if not isinstance(items,list) or not 1<=len(items)<=100 or not isinstance(pays,list) or not 1<=len(pays)<=10: raise Error('Нужны позиции и оплаты')
            result={}; total=0
            for i in items:
                if not isinstance(i,dict): raise Error('Некорректная позиция')
                v=ident(i.get('variantId')); qty=number(i.get('qty'),'qty',1); disc=number(i.get('discount',0),'discount')
                p=row('SELECT price,cost FROM variants WHERE id=?',(v,))
                if not p: raise Error('Вариант не найден',404)
                if i.get('price') is not None and number(i['price'],'price')!=p[0]: raise Error('Цена изменилась, обновите каталог',409)
                if disc and role=='seller': raise Error('Нет права на скидку',403)
                price=number(p[0]-disc,'price',1)
                if v in result:
                    if result[v][1]!=price:raise Error('Один вариант с разными скидками')
                    qty+=result[v][0]
                result[v]=(qty,price,p[1])
            total=number(sum(q*p for q,p,_ in result.values()),'total',1); pp=[]
            for pay in pays:
                if not isinstance(pay,dict): raise Error('Некорректная оплата')
                m=str(pay.get('method','')).lower()
                if m not in ('cash','card','transfer','other'): raise Error('Некорректный способ оплаты')
                pp.append((m,number(pay.get('amount'),'amount',1)))
            if sum(x[1] for x in pp)!=total:raise Error('Оплата не совпадает с суммой продажи')
            id=add('INSERT INTO sales(store_id,shift_id,user_id,total) VALUES(?,?,?,?)',(s,shift_id,uid,total))
            for v,(qty,price,cost) in result.items():
                self.stock(c,s,v,-qty,uid,'sale',id)
                c.execute('INSERT INTO sale_items VALUES(?,?,?,?,?)',(id,v,qty,price,cost))
            c.executemany('INSERT INTO payments(sale_id,method,amount) VALUES(?,?,?)',[(id,*x) for x in pp])
            c.execute('INSERT INTO sale_comments VALUES(?,?)',(id,text('comment',2000)))
            out={'id':str(id),'saleId':str(id),'total':total,'units':sum(x[0] for x in result.values())}
            self.out(c,s,'sale.created',out);return out
        raise Error('Действие не найдено',404)
