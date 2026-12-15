"""Initial installation and isolated demonstration fixtures."""
import argparse, random, os
from datetime import datetime, timedelta, timezone
from .domain import *
CATEGORIES='Куртки|Пуховики|Пальто|Костюмы|Пиджаки|Рубашки|Поло|Футболки|Свитеры|Джемперы|Кардиганы|Джинсы|Брюки|Спортивная одежда|Обувь|Сумки|Рюкзаки|Часы|Ремни|Кошельки|Головные уборы|Аксессуары'.split('|')
def base(c):
    cats={r['name']:r['id'] for r in rows(c,select(categories))}
    for name in CATEGORIES:
        if name not in cats:cats[name]=add(c,categories,name=name)
    ss=rows(c,select(stores));ids=[x['id'] for x in ss]
    if not ids:
        for n in range(1,4):ids.append(add(c,stores,name=f'Магазин № {n}',address='Кемерово, ул. 50 лет Октября, 14' if n==1 else None,opens='10:00' if n==1 else None,closes='21:00' if n==1 else None,timezone='Asia/Novokuznetsk',strict_stock=False))
    return cats,ids

def seed():
    if MODE!='demo':raise RuntimeError('Demo seed forbidden in production')
    with tx(True) as c:
        if one(c,users,users.c.role=='owner'):return
        cats,ids=base(c);rng=random.Random(2718)
        owner_id=add(c,users,name='Демо · Владелец',telegram_id=None,role='owner',permissions=[]);owner=one(c,users,users.c.id==owner_id)
        seller_ids=[]
        for n in range(2):
            u=add(c,users,name=f'Демо · Управляющий {n+1}',telegram_id=None,role='manager',permissions=sorted(ROLE_DEFAULT['manager']|{'stock_network'}));
            for sid in ids[n:n+2]:c.execute(user_stores.insert().values(user_id=u,store_id=sid))
        for n in range(6):
            u=add(c,users,name=f'Демо · Продавец {n+1}',telegram_id=None,role='seller',permissions=['catalog_create','receive','price_edit','discount'] if n%2==0 else []);seller_ids.append(u);c.execute(user_stores.insert().values(user_id=u,store_id=ids[n//2]))
        names={'Куртки':['Стёганая куртка','Куртка-бомбер','Куртка с воротником'],'Пуховики':['Удлинённый пуховик','Пуховик с капюшоном'],'Пальто':['Шерстяное пальто','Пальто прямого кроя'],'Костюмы':['Костюм классический','Костюм свободного кроя'],'Пиджаки':['Пиджак фактурный','Пиджак двубортный'],'Рубашки':['Рубашка Oxford','Рубашка из хлопка','Рубашка в полоску'],'Поло':['Поло трикотажное','Поло с длинным рукавом'],'Футболки':['Футболка базовая','Футболка плотная','Футболка свободная'],'Свитеры':['Свитер шерстяной','Свитер с высоким воротником'],'Джемперы':['Джемпер с молнией','Джемпер из хлопка'],'Кардиганы':['Кардиган на пуговицах','Кардиган фактурный'],'Джинсы':['Джинсы прямые','Джинсы tapered','Джинсы relaxed'],'Брюки':['Брюки со стрелками','Брюки чинос','Брюки карго'],'Спортивная одежда':['Костюм спортивный','Худи базовое'],'Обувь':['Кожаные лоферы','Кеды минималистичные','Ботинки Chelsea'],'Сумки':['Сумка через плечо','Сумка дорожная'],'Рюкзаки':['Рюкзак городской','Рюкзак минималистичный'],'Часы':['Часы классические','Часы с кожаным ремешком'],'Ремни':['Ремень кожаный','Ремень фактурный'],'Кошельки':['Кошелёк компактный','Картхолдер'],'Головные уборы':['Бейсболка','Шапка вязаная'],'Аксессуары':['Шарф шерстяной','Перчатки кожаные','Галстук']}
        by_store={sid:[] for sid in ids};n=0
        for cat,products_names in names.items():
            for name in products_names:
                n+=1;price=rng.choice([3900,4900,5900,6900,7900,9900,12900,15900,19900])*100;cost=price*45//100;article=f'BR-DEMO-{n:03}';pid=add(c,products,article=article,name=name,category_id=cats[cat],brand='Демо-ассортимент',description='Демонстрационная модель. Не является фактическим ассортиментом магазина.',material='Демо',season='Всесезонный',supplier=None,price=price,promo=None,created=now()-40*86400)
                sizes=['Универсальный'] if cat in ['Сумки','Рюкзаки','Часы','Кошельки','Аксессуары','Головные уборы'] else ['40','41','42','43','44'] if cat=='Обувь' else ['30','32','34','36'] if cat=='Джинсы' else ['90','100','110'] if cat=='Ремни' else ['46','48','50','52'] if cat in ['Куртки','Пуховики','Пальто','Костюмы','Пиджаки','Брюки'] else ['S','M','L','XL']
                for j,(color,size) in enumerate((x,y) for x in rng.sample(['Чёрный','Графитовый','Тёмно-синий','Молочный','Песочный','Коричневый'],2) for y in sizes):
                    vid=add(c,variants,product_id=pid,sku=f'{article}-{j+1:02}',color=color,size=size,barcode=None)
                    for sid in ids:
                        st=one(c,stores,stores.c.id==sid);qty=rng.randint(1,8);stock_delta(c,owner,st,vid,qty,'initial',pid,cost);by_store[sid].append((vid,price,cost))
        # Historical transactions use same movement logic; timestamps explicitly backdated in demo only.
        for days in range(30,0,-1):
            for index,sid in enumerate(ids):
                st=one(c,stores,stores.c.id==sid);day=datetime.now(ZoneInfo(st['timezone'])).date()-timedelta(days=days);stamp=int(datetime.combine(day,datetime.min.time(),ZoneInfo(st['timezone'])).timestamp())+12*3600;u=one(c,users,users.c.id==seller_ids[index*2+days%2]);sh=add(c,shifts,store_id=sid,user_id=u['id'],business_date=day.isoformat(),opened=stamp-7200,closed=None)
                # Direct fixture inserts preserve all relationships and use stock_delta for ledger.
                for k in range(rng.randint(2,6)):
                    eligible=[x for x in by_store[sid] if one(c,inventory,and_(inventory.c.store_id==sid,inventory.c.variant_id==x[0]))['qty']>0]
                    if not eligible:break
                    vid,price,cost=rng.choice(eligible);key=add(c,sales,store_id=sid,user_id=u['id'],shift_id=sh,idem=f'demo-{days}-{index}-{k}',request_hash='demo',created=stamp+k*60,gross=price,discount=0,total=price,needs_reconciliation=False,comment='Демо')
                    actual_cost,_=stock_delta(c,u,st,vid,-1,'sale',key);c.execute(movements.update().where(movements.c.document_id==key).values(created=stamp+k*60));add(c,sale_items,sale_id=key,variant_id=vid,qty=1,price=price,discount=0,cost=actual_cost);add(c,payments,sale_id=key,method=rng.choice(['cash','card','card','transfer']),amount=price)
                m=shift_summary(c,sh);exp=rng.choice([0,0,50000,120000]);add(c,reports,shift_id=sh,store_id=sid,user_id=u['id'],status=rng.choice(['submitted','reviewed','reviewed']),created=stamp+9*3600,cash_expected=m['cash'],noncash_expected=m['noncash'],cash_actual=m['cash'],noncash_actual=m['noncash'],expenses=exp,revenue=m['revenue'],units=m['units'],count=m['count'],comment='Демо',discrepancy_reason='');c.execute(shifts.update().where(shifts.c.id==sh).values(closed=stamp+9*3600))
                if exp:add(c,expenses,store_id=sid,user_id=u['id'],category='Хозяйственные расходы',amount=exp,created=stamp,comment='Демо',shift_id=sh)
        for sid in ids:
            st=one(c,stores,stores.c.id==sid);vid,price,cost=by_store[sid][0];rec=add(c,receipts,store_id=sid,user_id=owner_id,created=now(),comment='Демо-поступление');add(c,receipt_items,receipt_id=rec,variant_id=vid,qty=5,cost=cost);stock_delta(c,owner,st,vid,5,'receipt',rec,cost);c.execute(stores.update().where(stores.c.id==sid).values(strict_stock=True))

def main():
    p=argparse.ArgumentParser();p.add_argument('--demo',action='store_true');args=p.parse_args()
    from .migrate import migrate
    migrate()
    if args.demo:seed();return
    if MODE!='production':raise RuntimeError('Use --demo for demo')
    tid=os.environ.get('OWNER_TELEGRAM_ID','')
    if not tid.isdecimal() or int(tid)<=0:raise RuntimeError('Set OWNER_TELEGRAM_ID')
    with tx(True) as c:
        base(c)
        if not one(c,users,users.c.role=='owner'):add(c,users,name=os.getenv('OWNER_NAME','Владелец'),telegram_id=tid,role='owner',permissions=[])
if __name__=='__main__':main()
