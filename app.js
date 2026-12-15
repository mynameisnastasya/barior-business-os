'use strict';
const $=(s,r=document)=>r.querySelector(s),main=$('#main'),notice=$('#notice');
const shops=[{id:'studio',name:'Бутик «Линия»'},{id:'corner',name:'Корнер «Север»'}];
const items=[
 {id:'JK-01-M',name:'Жакет «Силуэт»',color:'Графит',size:'M',price:1480000,symbol:'I',stock:{studio:6,corner:2}},
 {id:'JK-01-L',name:'Жакет «Силуэт»',color:'Графит',size:'L',price:1480000,symbol:'I',stock:{studio:3,corner:5}},
 {id:'TR-02-S',name:'Брюки «Контур»',color:'Песок',size:'S',price:920000,symbol:'II',stock:{studio:8,corner:4}},
 {id:'SH-03-M',name:'Рубашка «Ритм»',color:'Молочный',size:'M',price:680000,symbol:'III',stock:{studio:4,corner:7}}
];
const methods={cash:'Наличные',card:'Карта',transfer:'Перевод'};
const clean=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const currency=n=>new Intl.NumberFormat('ru-RU',{style:'currency',currency:'RUB',maximumFractionDigits:0}).format(n/100);
const day=(d=new Date())=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
const offset=n=>{const d=new Date();d.setDate(d.getDate()+n);return day(d);};
const formatDay=d=>d.split('-').reverse().join('.');
const seed=()=>[
 ['studio',-3,'JK-01-M',1,'card'],['corner',-3,'TR-02-S',2,'cash'],['studio',-2,'SH-03-M',2,'transfer'],['corner',-1,'JK-01-L',1,'card'],['studio',-1,'TR-02-S',1,'card']
].map(([store,delta,sku,qty,method],i)=>({id:i+1,store,date:offset(delta),lines:[{sku,qty}],method,total:items.find(p=>p.id===sku).price*qty,sim:false}));
const initial=()=>({sales:seed(),store:'',from:offset(-6),to:day(),q:'',saleStore:shops[0].id,cart:{}});
let s=initial();
const item=id=>items.find(p=>p.id===id);
const shop=id=>shops.find(p=>p.id===id);
function remaining(id,store){
 const p=item(id);if(!p||!shop(store))return 0;
 return p.stock[store]-s.sales.filter(r=>r.sim&&r.store===store).flatMap(r=>r.lines).filter(x=>x.sku===id).reduce((a,b)=>a+b.qty,0);
}
function add(id,qty){
 if(!item(id)||!Number.isInteger(qty)||qty<1)return 'Выберите товар и целое количество.';
 const next=(s.cart[id]||0)+qty;if(next>remaining(id,s.saleStore))return 'Количество превышает доступный остаток.';
 s.cart[id]=next;return '';
}
function commit(method){
 const lines=Object.entries(s.cart).map(([sku,qty])=>({sku,qty}));
 if(!lines.length)return {error:'Добавьте товары в корзину.'};
 if(!Object.hasOwn(methods,method))return {error:'Выберите способ оплаты.'};
 if(lines.some(x=>x.qty>remaining(x.sku,s.saleStore)))return {error:'Недостаточно товара в наличии.'};
 const r={id:Math.max(0,...s.sales.map(x=>x.id))+1,store:s.saleStore,date:day(),lines,method,total:total(),sim:true};
 s.sales.push(r);s.cart={};return {r};
}
function filtered(){return s.sales.filter(x=>(!s.store||x.store===s.store)&&(!s.from||x.date>=s.from)&&(!s.to||x.date<=s.to));}
function total(){return Object.entries(s.cart).reduce((a,[sku,n])=>a+item(sku).price*n,0);}
function msg(text,err=false){notice.textContent=text;notice.hidden=!text;notice.classList.toggle('err',err);}
const options=(a,v)=>a.map(([k,l])=>`<option value="${clean(k)}" ${k===v?'selected':''}>${clean(l)}</option>`).join('');
const shopOpts=shops.map(x=>[x.id,x.name]);
const hero=(tag,title,body)=>`<section class="hero"><div><p class="kicker">${tag}</p><h1>${title}</h1><p class="callout">${body}</p></div></section>`;
const tile=(l,v)=>`<div class="tile"><span class="kicker">${l}</span><strong>${v}</strong></div>`;
const empty=t=>`<p class="empty">${t}</p>`;
const panel=(label,inside)=>`<section class="panel"><h2>${label}</h2>${inside}</section>`;
function boards(){
 const sales=filtered(),rev=sales.reduce((a,b)=>a+b.total,0),units=sales.flatMap(r=>r.lines).reduce((a,b)=>a+b.qty,0);
 return hero('Кабинет владельца','Обзор','Изучите вымышленные продажи по магазинам. Проведите тестовый чек и посмотрите, как обновятся показатели.')+
 `<form class="panel form-grid pad-bottom" data-form="filters"><label>Магазин<select name="store">${options([['','Все магазины'],...shopOpts],s.store)}</select></label><label>С даты<input name="from" type="date" value="${s.from}"></label><label>По дату<input name="to" type="date" value="${s.to}"></label><button class="primary">Применить</button></form><div class="stats-grid">${tile('Выручка',currency(rev))}${tile('Чеки',sales.length)}${tile('Товары',units)}${tile('Средний чек',currency(sales.length?Math.round(rev/sales.length):0))}</div><br><div class="layout">${panel('Продажи по магазинам',`<ul class="list">${shops.filter(x=>!s.store||s.store===x.id).map(t=>{const a=sales.filter(x=>x.store===t.id);return `<li><div><strong>${t.name}</strong><small>${a.length} чек(а)</small></div><strong class="money">${currency(a.reduce((n,r)=>n+r.total,0))}</strong></li>`;}).join('')}</ul>`)}${panel('Последние чеки',sales.length?`<ul class="list">${sales.slice().reverse().map(r=>`<li><div><strong>№ ${r.id} · ${shop(r.store).name}</strong><small>${formatDay(r.date)} · ${methods[r.method]}${r.sim?' · добавлен в демо':''}</small></div><strong class="money">${currency(r.total)}</strong></li>`).join('')}</ul>`:empty('За выбранный период продаж нет.'))}</div>`;
}
function catalog(){
 const q=s.q.trim().toLowerCase(),list=items.filter(p=>[p.name,p.id,p.size,p.color].join(' ').toLowerCase().includes(q));
 return hero('Товары','Каталог','Вымышленные позиции и остатки по двум магазинам. Тестовая продажа уменьшит остаток в выбранном магазине.')+
 `<form data-form="search" class="filters"><label>Найти по названию или SKU<input type="search" name="q" value="${clean(s.q)}"></label><button class="outline">Найти</button></form>`+
 (list.length?`<div class="grid">${list.map(p=>`<article class="item"><div class="placeholder swatch" aria-hidden="true"><span>${p.symbol}</span></div><div class="inner"><span class="kicker">${p.id}</span><h3>${p.name}</h3><p class="muted">${p.color} · ${p.size}</p><strong class="money">${currency(p.price)}</strong><ul class="sku-list">${shops.map(x=>`<li><span>${x.name}</span><strong>${remaining(p.id,x.id)} шт.</strong></li>`).join('')}</ul></div></article>`).join('')}</div>`:empty('Подходящих позиций нет.'));
}
function pos(){
 const contents=Object.entries(s.cart);
 return hero('Касса в браузере','Тестовая продажа','Данные не отправляются. Чек, остатки и показатели меняются только в этой вкладке.')+`<form data-form="pick-store" class="panel form-grid pad-bottom"><label>Магазин<select name="saleStore">${options(shopOpts,s.saleStore)}</select></label><button class="outline">Выбрать</button></form><div class="layout">${panel('Товары',`<div class="grid pos-grid">${items.map(p=>`<article class="item"><div class="inner"><span class="kicker">${p.id}</span><h3>${p.name}</h3><p class="note">${p.color} · ${p.size} · ${remaining(p.id,s.saleStore)} шт.</p><p class="money">${currency(p.price)}</p><button class="outline" data-add="${p.id}" ${remaining(p.id,s.saleStore)<=Number(s.cart[p.id]||0)?'disabled':''}>В корзину</button></div></article>`).join('')}</div>`)}${panel('Корзина',contents.length?`<ul class="list">${contents.map(([id,n])=>`<li><div><strong>${item(id).name}</strong><small>${id} · ${n} шт.</small></div><button class="quiet" data-remove="${id}" aria-label="Убрать одну позицию ${id}">Убрать</button></li>`).join('')}</ul><div class="total label-row"><span>Итого</span><strong class="money">${currency(total())}</strong></div><form data-form="commit" class="fields"><label>Способ оплаты<select name="method">${options(Object.entries(methods),'card')}</select></label><button class="primary">Провести тестовый чек</button></form>`:empty('Выберите товар, чтобы добавить его в корзину.'))}</div>`;
}
function render(){const v=['home','sale','catalog'].includes(location.hash.slice(1))?location.hash.slice(1):'home';main.innerHTML=({home:boards,catalog,sale:pos})[v]();document.querySelectorAll('nav a').forEach(a=>{if(a.getAttribute('href')==='#'+v)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});}
function setTheme(x){document.documentElement.dataset.theme=x;try{localStorage.setItem('barior-pages-theme',x)}catch{}$('#theme').setAttribute('aria-label',x==='dark'?'Светлая тема':'Тёмная тема');}
let prev;try{prev=localStorage.getItem('barior-pages-theme')}catch{}setTheme(prev||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'));
$('#theme').onclick=()=>setTheme(document.documentElement.dataset.theme==='dark'?'light':'dark');
$('#reset').onclick=()=>{s=initial();render();msg('Исходные вымышленные данные восстановлены.');};
document.addEventListener('click',e=>{const a=e.target.closest('button[data-add],button[data-remove]');if(!a)return;const id=a.dataset.add||a.dataset.remove;const x=a.dataset.add?add(id,1):(s.cart[id]>1?(s.cart[id]--,''):(delete s.cart[id],''));render();msg(x||'Корзина обновлена.',!!x);const same=document.querySelector(a.dataset.add?`[data-add="${id}"]`:`[data-remove="${id}"]`);(same&&!same.disabled?same:main).focus();});
document.addEventListener('submit',e=>{const f=e.target;if(!f.dataset.form)return;e.preventDefault();const d=Object.fromEntries(new FormData(f));msg('');
 switch(f.dataset.form){
 case 'filters':if(d.from&&d.to&&d.from>d.to)return msg('Начальная дата не может быть позже конечной.',true);s.store=d.store;s.from=d.from;s.to=d.to;break;
 case 'search':s.q=d.q;break;
 case 'pick-store':if(s.saleStore!==d.saleStore&&Object.keys(s.cart).length)return msg('Сначала проведите чек или уберите товары из корзины.',true);s.saleStore=d.saleStore;break;
 case 'commit':{const out=commit(d.method);if(out.error)return msg(out.error,true);render();msg('Тестовый чек № '+out.r.id+' проведён. Остатки и обзор обновлены.');main.focus();return;}
 }render();
});
window.addEventListener('hashchange',()=>{msg('');render();main.focus();});
render();
