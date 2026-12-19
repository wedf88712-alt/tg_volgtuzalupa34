"use strict";
const $=s=>document.querySelector(s), main=$('#main'), dlg=$('#sheet'), tg=window.Telegram?.WebApp, auth=tg?.initData||'';
const esc=x=>String(x??'').replace(/[<>"'&]/g,c=>({'<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;','&':'&amp;'}[c]));
const paths={trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',calendar:'M4 5h16v16H4z M8 3v4 M16 3v4 M4 10h16 M8 14h2 M14 14h2 M8 17h2',exam:'M2 9l10-5 10 5-10 5z M6 12v5q6 5 12 0v-5 M22 9v8',note:'M5 4h14v16H5z M9 2v4 M15 2v4 M9 11h6 M9 15h4',search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0 M16 16l5 5',pin:'M12 22S4 14 4 10a8 8 0 1 1 16 0c0 4-8 12-8 12 M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21q0-6 8-6t8 6',prev:'M14 6l-6 6 6 6',next:'M10 6l6 6-6 6',down:'M6 9l6 6 6-6',plus:'M4 12h16 M12 4v16',check:'M4 12l5 5L20 6'};
const icon=(k,n=20)=>'<svg aria-hidden="true" width="'+n+'" height="'+n+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="'+paths[k]+'"/></svg>';
const art='<svg class="art" viewBox="0 0 170 110" aria-hidden="true"><circle cx="111" cy="48" r="43" fill="#94e9de" opacity=".09"/><circle cx="111" cy="48" r="31" fill="#94e9de" opacity=".12"/><circle cx="111" cy="48" r="21" fill="#ffd69b"/><path d="M0 104Q50 52 96 65T170 41V110H0" fill="#36878d"/><path d="M4 110Q47 75 82 78T170 57V110" fill="#64c8bc"/><path d="M30 110Q93 76 170 88V110" fill="#195464"/><path d="M59 37q5 -3 9 2 3 -6 9 -5 M79 21q4 -2 6 1 2 -4 6 -4" fill="none" stroke="#dcfff7" stroke-width="1.7" stroke-linecap="round"/></svg>';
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
let upcoming=[],limit=60;
function schedule(){
 const current=days.find(x=>x.day===day);if(!current)return;
 const list=current.items.filter(x=>teacher||!sub||!x.sub||x.sub===sub);
 const today=catalog.today===day, time=new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Volgograd'});
 const selected=today?list.find(x=>time<x.end):null;
 let banner;
 if(selected)banner=hero(time>=selected.start?'Идёт сейчас · до '+selected.end:'Следующая пара · '+selected.start,short(selected.title),selected.room||selected.kind);
 else if(list.length)banner=hero(today?'На сегодня всё':fmt(day,{weekday:'long'}),count(list.length),list[0].start+' – '+list.reduce((v,x)=>v>x.end?v:x.end,''));
 else {
  const next=days.find(d=>d.day>day&&d.items.some(x=>teacher||!sub||!x.sub||x.sub===sub));
  banner=hero(fmt(day,{weekday:'long'}),current.label?'День без пар':'Нет данных',next?'Дальше · '+title(next.day):current.label?'Время для себя':'Проверь оригинал');
 }
 const dates=days.map((x,i)=>'<button data-do="d'+i+'" class="'+(x.day===day?'sel ':'')+(x.day===catalog.today?'today':'')+'" aria-label="'+title(x.day)+'" aria-pressed="'+(x.day===day)+'"><span>'+dayName[i]+'</span>'+Number(x.day.slice(-2))+'</button>').join('');
 const subject=teacher?'<div class="row"><h2>'+esc(teacher)+'</h2>'+button('mine','Моя группа','link')+'</div>':'';
 const subgroup=teacher?'':'<div class="tabs">'+['Обе','1 подгр.','2 подгр.'].map((l,i)=>button('s'+i,l,i===sub?'on':'')).join('')+'</div>';
 const save=auth&&!profileError&&!teacher&&(group!==me.group||sub!==(me.sub||0))?button('save','Сохранить для бота','link prompt'):'';
 const session=teacher&&upcoming.length?'<div class="stack session"><h2>Экзамены</h2>'+upcoming.map(([date,t,s,r,gs])=>'<article class="card"><span class="tag">'+title(date)+' · '+esc(t)+'</span><h3>'+esc(short(s))+'</h3><div class="meta">'+esc([gs,r].filter(Boolean).join(' · '))+'</div></article>').join('')+'</div>':'';
 const refs=teacher&&catalog.unlinked[teacher];
 if(refs||catalog.examOnly.includes(teacher)){
  main.innerHTML=subject+session+(refs?'<p class="card">Указан в таблицах групп '+esc(refs.join(', '))+'. Даты и время пар уточни в оригинале расписания.</p>':'')+button('staff','Другой преподаватель','prompt');
  return
 }
 main.innerHTML=subject+'<div class="datebar"><h1>'+title(day)+'</h1><div class="inline"><button class="square" aria-label="Предыдущая неделя" data-do="prev">'+icon('prev')+'</button>'+button('today','Сегодня','link')+'<button class="square" aria-label="Следующая неделя" data-do="next">'+icon('next')+'</button></div></div><div class="days">'+dates+'</div><div class="content"><div>'+banner+subgroup+save+'</div><div><div class="row caption"><h2>Занятия</h2><small>'+esc(current.label||'')+'</small></div>'+(list.length?list.map(x=>card(x,x===selected&&x.start<=time)).join(''):button('tomorrow','Следующий день '+icon('next',16),'nextday'))+'</div></div>'+session+'<p class="foot">Время Волгограда · обновлено '+esc(catalog.loaded)+'</p>'
}
function options(more=false){
 limit=more===true?limit+60:60;
 const pool=mode==='teacher'?catalog.teachers:mode==='exam'?catalog.exams:catalog.groups;
 const q=norm($('#q').value);
 results=pool.filter(x=>norm(x).includes(q)).sort((a,b)=>Number(norm(b).startsWith(q))-Number(norm(a).startsWith(q)));
 const hasMore=results.length>limit;results=results.slice(0,limit);
 $('#results').innerHTML=results.map((x,i)=>button('r'+i,esc(x)+(mode==='teacher'&&catalog.unlinked[x]?'<small>По таблице</small>':mode==='teacher'&&catalog.examOnly.includes(x)?'<small>Экзамены</small>':'')+icon('next',16),'listbutton')).join('')||'<p class="muted">Совпадений нет. Попробуй часть названия.</p>'
 if(hasMore)$('#results').insertAdjacentHTML('beforeend',button('more','Показать ещё','primary'))
}
function picker(m){

 mode=m;$('#modalTitle').textContent=m==='teacher'?'Преподаватели':m==='exam'?'Группы на сессии':'Выбери группу';
 $('#body').innerHTML='<div class="stack"><input id="q" autocomplete="off" placeholder="'+(m==='teacher'?'Фамилия':'Например, М-333')+'" aria-label="Поиск"><div id="results" class="stack"></div></div>';
 dlg.showModal();options();$('#q').addEventListener('input',options);$('#q').focus()
}
let visibleNotes=[],pendingDelete=null;
function confirmDelete(index){
 const n=visibleNotes[index];
 if(!n)return;
 pendingDelete={action:'delete',group:me.group,title:n.subject,position:n.position,expected:n.raw};
 $('#modalTitle').textContent='Удалить заметку?';
 $('#body').innerHTML='<div class="stack"><article class="card"><small>'+esc(short(n.subject))+'</small><h3 class="excerpt">'+esc(n.text)+'</h3></article><p>Заметка исчезнет из списка в приложении и в боте. Отменить удаление нельзя.</p><p id="warn" role="alert"></p><div class="confirm">'+button('close','Отмена')+button('delete-confirm','Удалить','danger')+'</div></div>';
 dlg.showModal()
}
function notes(){
 if(!auth||profileError)return blank('note','Личные заметки','<p>'+esc(profileError||'Открой Mini App из личного чата с ботом. Там будут доступны твои заметки и дедлайны.')+'</p>');
 if(!me.group)return blank('note','Сначала сохрани свою группу',button('calendar','К расписанию','link'));
 const all=Object.entries(me.notes||{}).flatMap(([subject,items])=>items.map((n,position)=>({...((typeof n==='string')?{text:n}:n),subject,position,raw:n})));
 all.sort((a,b)=>Number(!!a.done)-Number(!!b.done)||(a.due||'9999').localeCompare(b.due||'9999'));
 visibleNotes=all;
 const tasks=all.filter(n=>n.due&&!n.done),done=all.filter(n=>n.due&&n.done),plain=all.filter(n=>!n.due);
 function section(label,rows){
   if(!rows.length)return '';
   return '<section class="tasks stack"><h2>'+label+' · '+rows.length+'</h2>'+rows.map(n=>{
    const overdue=n.due&&n.due<catalog.today;
    const badge=n.done?'<span class="tag green">'+icon('check',15)+' Сдано</span>':n.due?'<span class="tag orange">'+(overdue?'Просрочено':'Не сдано')+'</span>':'';
    const action=n.id&&n.due?button((n.done?'undo:':'done:')+esc(n.id),n.done?'Вернуть в работу':'Отметить как сданное',n.done?'restore':'complete'):'';
    return '<article class="card task '+(n.done?'finished':'')+'"><div class="row">'+badge+(n.due?'<small>Срок · '+title(n.due)+'</small>':'')+'</div><h3>'+esc(n.text)+'</h3><small>'+esc(short(n.subject))+'</small><div class="taskbuttons">'+action+button('delete:'+visibleNotes.indexOf(n),icon('trash',17)+'Удалить','remove')+'</div></article>'
   }).join('')+'</section>'
 }
 return '<div class="row"><h1>Заметки</h1>'+button('add',icon('plus',17)+'Добавить','primary')+'</div><p class="muted">Моя группа · '+esc(me.group)+'</p>'+(all.length?section('В работе',tasks)+section('Заметки без срока',plain)+section('Сдано',done):blank('note','Нет заметок','Добавь задание или срок сдачи.'))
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
 const [dates,events]=await Promise.all([api('/api/week?'+new URLSearchParams({g:group,t:teacher,d:start(day)})),teacher?api('/api/staff-exams?t='+encodeURIComponent(teacher)):[]]);if(seq!==request)return;days=dates;upcoming=events;schedule()
 }catch(err){if(seq===request)main.innerHTML=blank('calendar',err.message,button('retry','Обновить','link')+button('today','Сегодня','link'))}
}
document.addEventListener('click',async e=>{
 const el=e.target.closest('button[data-do]');if(!el||!catalog)return;
 const a=el.dataset.do;
 try{
 if(a==='themes')return themes();
 if(a.startsWith('palette:')){
   palette=a.slice(8);theme();
   try{localStorage.setItem('vstu.theme',palette)}catch{}
   dlg.close();return
 }
 if(a.startsWith('delete:'))return confirmDelete(Number(a.slice(7)));
 if(a==='delete-confirm'&&pendingDelete){
   el.disabled=true;
   try{await user(pendingDelete);pendingDelete=null;dlg.close();await render();toast('Заметка удалена')}
   catch(err){if(dlg.open)$('#warn').textContent=err.message;else toast(err.message)}
   return
 }
 if(a==='more')return options(true);
 if(a==='close')return dlg.close();
 if(a==='pick'||a==='staff'||a==='examPick')return picker(a==='pick'?'group':a==='staff'?'teacher':'exam');
 if(a==='add')return add();
 if(a==='save'||/^(done|undo):/.test(a)){
 el.disabled=true;await user(a==='save'?{action:'group',group,sub:sub||null}:{action:a.slice(0,4),group:me.group,id:a.slice(5)});toast(a.startsWith('done:')?'Перенесено в «Сдано»':a.startsWith('undo:')?'Возвращено в работу':'Сохранено в боте')
 }else if(/^r\d+$/.test(a)){
 const x=results[Number(a.slice(1))];dlg.close();tab=mode==='exam'?'exam':'calendar';
 if(mode==='exam')examGroup=x;
 else if(mode==='teacher')teacher=x;
 else{group=x;teacher='';examGroup='';sub=group===me.group?me.sub||0:0;try{localStorage.setItem('vstu.group',group)}catch{}}
 }else if(/^d\d$/.test(a)){day=days[Number(a[1])].day;schedule();return}
 else if(/^s\d$/.test(a)){sub=Number(a[1]);schedule();return}
 else if(a==='mine'){teacher='';group=me.group||group;sub=me.sub||0}
 else if(a==='next'||a==='prev')day=shift(start(day),a==='next'?7:-7);
 else if(a==='today'||a==='tomorrow'){tab='calendar';day=a==='today'?catalog.today:shift(day,1)}
 else if(tabs.some(([id])=>id===a)){tab=a;window.scrollTo(0,0);if(tab==='calendar')teacher='';if(tab==='exam')examGroup=''}
 await render()
 }catch(err){toast(err.message)}finally{el.disabled=false}
});
const palettes={
 auto:['Как в Telegram',0,'f3f7f7','ffffff','106f67','8de5d3'],
 rose:['Чёрный и розовый',1,'09080b','19141b','c02970','ff8fc3'],
 berry:['Малина',1,'1d0b19','301326','ac225d','ff9faf'],
 violet:['Аметист',1,'140f25','251d3c','6943c8','c7a6ff'],
 blue:['Ночной синий',1,'090f21','15203b','345bc7','8ebeff'],
 ice:['Ледник',1,'0a1720','142934','116780','81defb'],
 mint:['Мята',1,'091c19','13312a','087363','80eac3'],
 lime:['Лайм',1,'14180c','222b17','4e681c','c5ed76'],
 gold:['Янтарь',1,'19130e','2b2116','985113','ffca74'],
 coal:['Графит',1,'0b0c0e','1e2024','555864','e5e7ee'],
 blush:['Сакура',0,'fff4f8','ffffff','a32059','ff96bc'],
 lilac:['Лаванда',0,'f5f2ff','ffffff','6540bf','c8acff'],
 sky:['Небо',0,'eef6ff','ffffff','2057b8','93c9ff'],
 sea:['Бирюза',0,'edfafa','ffffff','006960','70e4d6'],
 leaf:['Шалфей',0,'f2f7ed','ffffff','3e6b35','b5e18e'],
 peach:['Персик',0,'fff4ed','ffffff','a33e19','ffb088'],
 sand:['Кофе',0,'faf5ed','fffefa','765032','dfbb91']
};
let palette='auto';
try{const saved=localStorage.getItem('vstu.theme');if(Object.hasOwn(palettes,saved))palette=saved}catch{}
function themes(){
 $('#modalTitle').textContent='Цветовая тема';
 $('#body').innerHTML='<p class="muted">Выбор сохранится на этом устройстве.</p><div class="palettegrid">'+Object.entries(palettes).map(([id,[label,d,bg,paper,accent,bright]])=>
 '<button data-do="palette:'+id+'" class="sample" aria-pressed="'+(palette===id)+'"><span class="preview" style="background:#'+bg+';color:#'+(d?bright:accent)+'"><i style="background:#'+accent+'"></i><i style="background:#'+bright+'"></i>'+(palette===id?icon('check',22):'')+'</span><span>'+label+'</span></button>').join('')+'</div>';
 dlg.showModal();dlg.scrollTop=0
}
function theme(){
 const root=document.documentElement;
 const [,d,bg,paper,accent,bright]=palettes[palette];
 const auto=palette==='auto',dark=auto?(tg?.colorScheme==='dark'||(!auth&&matchMedia('(prefers-color-scheme: dark)').matches)):!!d;
 root.classList.toggle('dark',dark);root.classList.toggle('custom',!auto);
 const values={bg,paper,accent,bright,blue:dark?bright:accent,nav:paper,ink:dark?'faf8fa':'19202c',muted:dark?'c1bec8':'556070'};
 for(const [key,val] of Object.entries(values)){
   if(auto)root.style.removeProperty('--'+key);
   else root.style.setProperty('--'+key,'#'+val)
 }
 const color=auto?(dark?'#0e181f':'#f3f7f7'):'#'+bg;
 $('meta[name="theme-color"]').content=color;
 try{if(tg?.isVersionAtLeast?.('6.9'))tg.setHeaderColor(color);if(tg?.isVersionAtLeast?.('6.1'))tg.setBackgroundColor(color)}catch{}
}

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