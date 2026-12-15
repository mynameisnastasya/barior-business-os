"""Fictional 30-day fixtures; refuses any database except an explicitly marked demo."""
from contextlib import closing
from datetime import datetime,timedelta,timezone


def seed_history(db):
    with closing(db.connect()) as c,c:
        c.execute('BEGIN IMMEDIATE')
        marker=c.execute("SELECT value FROM settings WHERE key='barior_mode'").fetchone()
        if not marker or marker[0]!='demo':
            raise RuntimeError('Тестовые продажи разрешены только в отдельной демо-базе.')
        if not c.execute("INSERT OR IGNORE INTO settings VALUES('history_v1','1')").rowcount:return
        stores=c.execute('SELECT id FROM stores ORDER BY id LIMIT 3').fetchall()
        for number,(sid,) in enumerate(stores):
            c.execute("""INSERT OR IGNORE INTO store_meta(store_id,address,timezone,opens,closes,strict,active)
                VALUES(?,?,'Asia/Novokuznetsk','10:00','21:00',1,1)""",(sid,'ул. 50 лет Октября, 14' if number==0 else ''))
            uid=c.execute("""SELECT u.id FROM users u JOIN assignments a ON a.user_id=u.id
                WHERE a.store_id=? AND u.role='seller' ORDER BY u.id LIMIT 1""",(sid,)).fetchone()[0]
            variants=c.execute("""SELECT v.id,v.price,v.cost FROM variants v JOIN inventory i ON i.variant_id=v.id
                  WHERE i.store_id=? AND v.sku NOT LIKE 'DEMO-S' ORDER BY v.id""",(sid,)).fetchall()
            c.execute("INSERT INTO audit(user_id,store_id,action,details) VALUES(?,?,'demo-history','{}')",(uid,sid))
            now=datetime.now(timezone.utc)
            for days_ago in range(30,0,-1):
                dt=(now-timedelta(days=days_ago)).replace(hour=6,minute=0,second=0,microsecond=0)
                when=dt.strftime('%Y-%m-%d %H:%M:%S')
                opened=(dt-timedelta(hours=2)).strftime('%Y-%m-%d %H:%M:%S')
                closed=(dt+timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')
                shift=c.execute('INSERT INTO shifts(store_id,user_id,opening,opened_at,closed_at) VALUES(?,?,0,?,?)',(sid,uid,opened,closed)).lastrowid
                cash=noncash=0
                for j in range(1+(days_ago+number)%3):
                    vid,price,cost=variants[(days_ago*7+j*11+number)%len(variants)]
                    sale=c.execute('INSERT INTO sales(store_id,shift_id,user_id,total,created_at) VALUES(?,?,?,?,?)',(sid,shift,uid,price,when)).lastrowid
                    stock=c.execute('SELECT quantity FROM inventory WHERE store_id=? AND variant_id=?',(sid,vid)).fetchone()[0]
                    if stock<2: db.stock(c,sid,vid,5,uid,'demo receipt')
                    db.stock(c,sid,vid,-1,uid,'demo sale',sale)
                    c.execute('INSERT INTO sale_items VALUES(?,?,?,?,?)',(sale,vid,1,price,cost))
                    method='cash' if (days_ago+j+number)%3==0 else 'card'
                    c.execute('INSERT INTO payments(sale_id,method,amount) VALUES(?,?,?)',(sale,method,price))
                    cash+=price if method=='cash' else 0
                    noncash+=price if method!='cash' else 0
                expense=10000 if (days_ago+number)%10==0 and cash>=10000 else 0
                c.execute("""INSERT INTO shift_reports(shift_id,store_id,user_id,cash,noncash,expense,expected_cash,expected_noncash,comment,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",(shift,sid,uid,cash-expense,noncash,expense,cash-expense,noncash,'Демо: хозяйственный расход' if expense else '',closed))
