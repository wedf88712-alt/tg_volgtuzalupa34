"use strict";
const $=s=>document.querySelector(s), main=$('#main'), dlg=$('#sheet'), tg=window.Telegram?.WebApp, auth=tg?.initData||'';
const esc=x=>String(x??'').replace(/[<>"'&]/g,c=>({'<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;','&':'&amp;'}[c]));
const paths={calendar:'M4 5h16v16H4z M8 3v4 M16 3v4 M4 10h16 M8 14h2 M14 14h2 M8 17h2',exam:'M2 9l10-5 10 5-10 5z M6 12v5q6 5 12 0v-5 M22 9v8',note:'M5 4h14v16H5z M9 2v4 M15 2v4 M9 11h6 M9 15h4',search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0 M16 16l5 5',pin:'M12 22S4 14 4 10a8 8 0 1 1 16 0c0 4-8 12-8 12 M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21q0-6 8-6t8 6',prev:'M14 6l-6 6 6 6',next:'M10 6l6 6-6 6',down:'M6 9l6 6 6-6',plus:'M4 12h16 M12 4v16',check:'M4 12l5 5L20 6'};
const icon=(k,n=20)=>'<svg aria-hidden="true" width="'+n+'" height="'+n+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="'+paths[k]+'"/></svg>';
const art='<svg class="art" viewBox="0 0 176 150" fill="none" aria-hidden="true"><circle cx="117" cy="90" r="77" fill="#ffffff0b"/><circle cx="117" cy="90" r="61" stroke="#ffffff25"/><path d="M75 26h12m-6-6v12M140 47h8m-4-4v8M40 104h8m-4-4v8" stroke="#d7ccff" stroke-width="1.6"/><path d="M29 145l65-34 80 20-66 32z" fill="#392f9f"/><path d="M57 104l40-20 62 25v14l-42 23-60-26z" fill="#b9afff"/><path d="M57 104l40-20 62 25-42 22z" fill="#e1dcff"/><path d="M117 131l42-22v14l-42 23z" fill="#9184ed"/><path d="M62 112l51 22m-51-17 51 22" stroke="white" opacity=".8"/><path d="M47 86l43-22 60 22v15l-43 23-60-23z" fill="#79d6c3"/><path d="M47 86l43-22 60 22-43 23z" fill="#aff7db"/><path d="M107 109l43-23v15l-43 23z" fill="#519fa8"/><path d="M65 82l36 14v23l-6-7-7 1V92z" fill="#ffb872"/><g transform="rotate(13 108 60)"><rect x="83" y="34" width="62" height="62" rx="19" fill="#392fa9"/><rect x="78" y="30" width="62" height="62" rx="19" fill="#ffe1a4"/><circle cx="109" cy="61" r="24" fill="#fffdf3"/><path d="M109 45v16l12 5" stroke="#423693" stroke-width="4" stroke-linecap="round"/><circle cx="109" cy="61" r="3" fill="#ff916d"/></g></svg>';
let catalog,me={},group='',teacher='',sub=0,tab='calendar',day='',days=[],request=0,results=[],mode='group',timer,profileError='',examGroup='';
const tabs=[['calendar','Расписание'],['search','Поиск'],['exam','Экзамены'],['note','Заметки']];
const dayName=['Пн','Вт','Ср','Чт','Пт','Сб','Вс'];
const fmt=(d,opts)=>new Date(d+'T12:00:00Z').toLocaleDateString('ru-RU',{...opts,timeZone:'UTC'});
const shift=(d,n)=>new Date(Date.parse(d)+86400000*n).toISOString().slice(0,10);
const start=d=>shift(d,-((new Date(d).getUTCDay()+6)%7));
const title=d=>fmt(d,{day:'numeric',month:'long'});
const norm=x=>x.toLowerCase().replace(/ё/g,'е').replace(/[\s.‒–—-]/g,'');
const short=x=>x.length>7&&x===x.toUpperCase()?x[0]+x.slice(1).toLowerCase():x;
const count=n=>n+' '+(n%10===1&&n!==11?'пара':n>=2&&n<=4?'пары':'пар');
const button=(id,label,cls='')=>'<button class="'+cls+'" data-do="'+id+'">'+label+'</button>';
const blank=(name,text,extra='')=>'<div class="empty">'+icon(name,29)+'<h3>'+esc(text)+'</h3>'+extra+'</div>';
function toast(t){clearTimeout(timer);$('#toast').textContent=t;timer=setTimeout(()=>$('#toast').textContent='',3200)}
async function api(url,options){
 const r=await fetch(url,{...options,signal:AbortSignal.timeout?.(14000)});
 if(!r.ok){const t=await r.text();throw Error(t.length<130&&/[а-я]/i.test(t)?t:'Не удалось загрузить данные. Попробуй ещё раз.')}
 return r.json()
}
const user=async(data={})=>{me=await api('/api/me',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({auth,...data})});profileError=''};
function header(){
 $('#pick').innerHTML='<span>'+esc(group||'Выбрать группу')+'</span>'+icon('down',16);
 $('#nav').innerHTML=tabs.map(([id,n])=>button(id,icon(id,21)+n,id===tab?'on':'')).join('');
}
function hero(k,h,p){return '<section class="hero"><div class="kicker"><i class="dot"></i>'+esc(k)+'</div><h2>'+esc(h)+'</h2><p>'+esc(p)+'</p>'+art+'</section>'}
function card(x,active){
 const tag=/практ|физк/i.test(x.kind)?' green':/лаб|семин/i.test(x.kind)?' orange':'';
 return '<article class="entry"><div class="times"><b>'+esc(x.start)+'</b><small>'+esc(x.end)+'</small></div><div class="card'+(active?' active':'')+'"><div class="pills"><span class="tag'+tag+'">'+esc(x.kind)+'</span>'+(x.sub?'<small>'+x.sub+' подгр.</small>':'')+(active?'<b class="tag green">Сейчас</b>':'')+'</div><h3>'+esc(short(x.title))+'</h3>'+(x.room?'<div class="meta">'+icon('pin',16)+esc(x.room)+'</div>':'')+'<div class="meta">'+icon('user',16)+esc(teacher?x.groups.join(', '):x.teacher||'Преподаватель не указан')+'</div></div></article>'
}
function schedule(){
 const current=days.find(x=>x.day===day);if(!current)return;
 const list=current.items.filter(x=>teacher||!sub||!x.sub||x.sub===sub);
 const today=catalog.today===day, time=new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Volgograd'});
 const selected=today?list.find(x=>time<x.end):null;
 let banner;
 if(selected)banner=hero(time>=selected.start?'Идёт сейчас · до '+selected.end:'Следующая пара · '+selected.start,short(selected.title),selected.room||selected.kind);
 else if(list.length)banner=hero(today?'На сегодня всё':fmt(day,{weekday:'long'}),count(list.length),list[0].start+' – '+list.reduce((v,x)=>v>x.end?v:x.end,''));
 else banner=hero(current.label?'Свободный день':'Расписание',current.label?'Пар нет':'Нет данных',title(day));
 const dates=days.map((x,i)=>'<button data-do="d'+i+'" class="'+(x.day===day?'sel ':'')+(x.day===catalog.today?'today':'')+'" aria-label="'+title(x.day)+'" aria-pressed="'+(x.day===day)+'"><span>'+dayName[i]+'</span>'+Number(x.day.slice(-2))+'</button>').join('');
 const subject=teacher?'<div class="row"><h2>'+esc(teacher)+'</h2>'+button('mine','Моя группа','link')+'</div>':'';
 const subgroup=teacher?'':'<div class="tabs">'+['Обе','1 подгр.','2 подгр.'].map((l,i)=>button('s'+i,l,i===sub?'on':'')).join('')+'</div>';
 const save=auth&&!profileError&&!teacher&&(group!==me.group||sub!==(me.sub||0))?button('save','Сохранить для бота','link prompt'):'';
 main.innerHTML=subject+'<div class="datebar"><h1>'+title(day)+'</h1><div class="inline"><button class="square" aria-label="Предыдущая неделя" data-do="prev">'+icon('prev')+'</button>'+button('today','Сегодня','link')+'<button class="square" aria-label="Следующая неделя" data-do="next">'+icon('next')+'</button></div></div><div class="days">'+dates+'</div><div class="content"><div>'+banner+subgroup+save+'</div><div><div class="row caption"><h2>Занятия</h2><small>'+esc(current.label||'')+'</small></div>'+(list.length?list.map(x=>card(x,x===selected&&x.start<=time)).join(''):blank('calendar',current.label?'Можно отдохнуть':'В таблице нет этой даты',button('tomorrow','К следующему дню →','link')))+'</div></div><p class="foot">Время Волгограда · обновлено '+esc(catalog.loaded)+'</p>'
}
function options(){
 const pool=mode==='teacher'?catalog.teachers:mode==='exam'?catalog.exams:catalog.groups;
 const q=norm($('#q').value);
 results=pool.filter(x=>norm(x).includes(q)).sort((a,b)=>Number(norm(b).startsWith(q))-Number(norm(a).startsWith(q))).slice(0,60);
 $('#results').innerHTML=results.map((x,i)=>button('r'+i,esc(x)+icon('next',16),'listbutton')).join('')||'<p class="muted">Совпадений нет. Попробуй часть названия.</p>'
}
function picker(m){
 mode=m;$('#modalTitle').textContent=m==='teacher'?'Преподаватели':m==='exam'?'Группы на сессии':'Выбери группу';
 $('#body').innerHTML='<div class="stack"><input id="q" autocomplete="off" placeholder="'+(m==='teacher'?'Фамилия':'Например, М-333')+'" aria-label="Поиск"><div id="results" class="stack"></div></div>';
 dlg.showModal();options();$('#q').addEventListener('input',options);$('#q').focus()
}
function notes(){
 if(!auth||profileError)return blank('note','Личные заметки','<p>'+esc(profileError||'Открой Mini App из личного чата с ботом. Там будут доступны твои заметки и дедлайны.')+'</p>');
 if(!me.group)return blank('note','Сначала сохрани свою группу',button('calendar','К расписанию','link'));
 const all=Object.entries(me.notes||{}).flatMap(([subject,items])=>items.map(n=>({subject,...(typeof n==='string'?{text:n}:n)})));
 all.sort((a,b)=>Number(!!a.done)-Number(!!b.done)||(a.due||'9999').localeCompare(b.due||'9999'));
 return '<div class="row"><h1>Заметки</h1>'+button('add',icon('plus',17)+'Добавить','primary')+'</div><p class="muted">Моя группа · '+esc(me.group)+'</p><div class="stack">'+(all.map(n=>'<article class="card"><small>'+esc(short(n.subject))+'</small><h3>'+esc(n.text)+'</h3>'+(n.due?'<div class="row"><span class="tag '+(n.done?'green':'orange')+'">'+(n.done?'Сдано':'До '+title(n.due))+'</span>'+(n.done?'':button('done:'+esc(n.id),'Сдано ✓','link'))+'</div>':'')+'</article>').join('')||blank('note','Нет заметок','Добавь задание или срок сдачи.'))+'</div>'
}
function add(){
 $('#modalTitle').textContent='Новая заметка';$('#body').innerHTML='<form class="stack"><label>Предмет<select name="title" required>'+me.subjects.map(s=>'<option value="'+esc(s)+'">'+esc(short(s))+'</option>').join('')+'</select></label><textarea name="text" required maxlength="500" placeholder="Что нужно сделать?" aria-label="Задание"></textarea><label>Срок сдачи · необязательно<input type="date" name="due" min="'+catalog.today+'"></label><p id="warn"></p><button class="primary">Сохранить</button></form>';
 dlg.showModal();$('form').onsubmit=async e=>{e.preventDefault();const submit=e.target.querySelector('button');submit.disabled=true;
 try{await user({action:'note',group:me.group,...Object.fromEntries(new FormData(e.target))});dlg.close();await render()}catch(err){$('#warn').textContent=err.message}finally{submit.disabled=false}}
}
async function render(){
 const seq=++request;header();
 if(tab==='search'){
 main.innerHTML='<h1>Поиск</h1><p class="muted">'+catalog.groups.length+' групп · '+catalog.teachers.length+' преподавателей</p><div class="stack">'+button('pick',icon('calendar')+'Расписание группы'+icon('next'),'listbutton')+button('staff',icon('user')+'Найти преподавателя'+icon('next'),'listbutton')+button('examPick',icon('exam')+'Экзамены по группам'+icon('next'),'listbutton')+'</div>';return}
 if(tab==='note'){main.innerHTML=notes();return}
 if(tab==='calendar'&&!group&&!teacher){main.innerHTML=hero('ВолгГТУ','Твоя неделя','Пары и экзамены по группам')+'<div class="stack">'+button('pick','Выбрать группу','primary')+button('staff','Найти преподавателя')+'</div>';return}
 main.innerHTML='<div class="empty" role="status">Загружаю…</div>';
 try{
 if(tab==='exam'){
 const g=examGroup||group;if(!g){main.innerHTML=button('examPick','Выбери группу');return}
 const items=await api('/api/exams?g='+encodeURIComponent(g));if(seq!==request)return;
 main.innerHTML='<div class="row"><h1>Экзамены</h1>'+button('examPick',esc(g)+icon('down',15))+'</div><p class="muted">Зимняя сессия 2026/27</p><div class="stack">'+(items.map(([date,t,s,staff,room])=>'<article class="card"><div class="row"><span class="tag">'+title(date)+'</span><b>'+esc(t||'Время уточняется')+'</b></div><h3>'+esc(short(s))+'</h3><div class="meta">'+icon('pin',16)+esc(room||'Аудитория уточняется')+'</div><div class="meta">'+icon('user',16)+esc(staff||'Преподаватель не указан')+'</div></article>').join('')||blank('exam','Экзамены не найдены','Проверь оригинал расписания.'))+'<a class="btn" target="_blank" rel="noopener" href="https://www.vstu.ru/student/raspisaniya/exam/">Расписание ВолгГТУ ↗</a></div>';return}
 if(!teacher&&!group){main.innerHTML=button('pick','Выбрать группу');return}
 const dates=await api('/api/week?'+new URLSearchParams({g:group,t:teacher,d:start(day)}));if(seq!==request)return;days=dates;schedule()
 }catch(err){if(seq===request)main.innerHTML=blank('calendar',err.message,button('retry','Обновить','link')+button('today','Сегодня','link'))}
}
document.addEventListener('click',async e=>{
 const el=e.target.closest('button[data-do]');if(!el||!catalog)return;
 const a=el.dataset.do;
 try{
 if(a==='close')return dlg.close();
 if(a==='pick'||a==='staff'||a==='examPick')return picker(a==='pick'?'group':a==='staff'?'teacher':'exam');
 if(a==='add')return add();
 if(a==='save'||a.startsWith('done:')){
 el.disabled=true;await user(a==='save'?{action:'group',group,sub:sub||null}:{action:'done',group:me.group,id:a.slice(5)});toast('Сохранено в боте')
 }else if(/^r\d+$/.test(a)){
 const x=results[Number(a.slice(1))];dlg.close();tab=mode==='exam'?'exam':'calendar';
 if(mode==='exam')examGroup=x;
 else if(mode==='teacher')teacher=x;
 else{group=x;teacher='';examGroup='';sub=group===me.group?me.sub||0:0;try{localStorage.setItem('vstu.group',group)}catch{}}
 }else if(/^d\d$/.test(a)){day=days[Number(a[1])].day;schedule();return}
 else if(/^s\d$/.test(a)){sub=Number(a[1]);schedule();return}
 else if(a==='mine'){teacher='';group=me.group||group;sub=me.sub||0}
 else if(a==='next'||a==='prev')day=shift(day,a==='next'?7:-7);
 else if(a==='today'||a==='tomorrow'){tab='calendar';day=shift(catalog.today,a==='today'?0:1)}
 else if(tabs.some(([id])=>id===a)){tab=a;window.scrollTo(0,0);if(tab==='calendar')teacher='';if(tab==='exam')examGroup=''}
 await render()
 }catch(err){toast(err.message)}finally{el.disabled=false}
});
function theme(){document.documentElement.classList.toggle('dark',tg?.colorScheme==='dark'||(!auth&&matchMedia('(prefers-color-scheme: dark)').matches))}
theme();tg?.onEvent('themeChanged',theme);tg?.ready();tg?.expand();
async function boot(){
 try{
 catalog=await api('/api/catalog');day=catalog.today;
 if(auth)try{await user()}catch(err){profileError=err.message}
 let cached='';try{cached=localStorage.getItem('vstu.group')}catch{}
 group=catalog.groups.includes(me.group)?me.group:catalog.groups.includes(cached)?cached:'';
 sub=group===me.group?me.sub||0:0;
 await render()
 }catch(err){main.innerHTML=blank('calendar','Ошибка загрузки','<a class="btn" href="/">Повторить</a>')}
}
boot();
async function tick(){
 if(!catalog||dlg.open||document.hidden)return;
 const local=new Date(Date.now()+3*3600000).toISOString().slice(0,10);
 if(local!==catalog.today){
   try{
     const fresh=await api('/api/catalog');
     if(day===catalog.today)day=fresh.today;
     catalog=fresh;
     if(tab==='calendar')await render();
   }catch{}
 }else if(tab==='calendar'&&main.querySelector('.days'))schedule()
}
setInterval(tick,60000);
document.addEventListener('visibilitychange',tick);