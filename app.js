"use strict";
const $=s=>document.querySelector(s), main=$('#main'), dlg=$('#sheet'), tg=window.Telegram?.WebApp, auth=tg?.initData||'';
const esc=x=>String(x??'').replace(/[<>"'&]/g,c=>({'<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;','&':'&amp;'}[c]));
const paths={chat:'M6 4h12q3 0 3 3v8q0 3-3 3h-8l-6 4v-5q-1-1-1-3V7q0-3 3-3 M8 9h8 M8 13h5',trip:'M4 16V6Q4 3 8 3H16Q20 3 20 6V16Q20 19 17 19H7Q4 19 4 16 M4 12H20 M4 7H20 M8 15H9 M15 15H16 M7 19V21 M17 19V21',trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',calendar:'M4 5h16v16H4z M8 3v4 M16 3v4 M4 10h16 M8 14h2 M14 14h2 M8 17h2',exam:'M2 9l10-5 10 5-10 5z M6 12v5q6 5 12 0v-5 M22 9v8',note:'M5 4h14v16H5z M9 2v4 M15 2v4 M9 11h6 M9 15h4',search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0 M16 16l5 5',pin:'M12 22S4 14 4 10a8 8 0 1 1 16 0c0 4-8 12-8 12 M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21q0-6 8-6t8 6',prev:'M14 6l-6 6 6 6',next:'M10 6l6 6-6 6',down:'M6 9l6 6 6-6',plus:'M4 12h16 M12 4v16',check:'M4 12l5 5L20 6'};
const icon=(k,n=20)=>'<svg aria-hidden="true" width="'+n+'" height="'+n+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="'+paths[k]+'"/></svg>';
const art='<svg class="art" viewBox="0 0 170 110" aria-hidden="true"><circle cx="111" cy="48" r="43" fill="#94e9de" opacity=".09"/><circle cx="111" cy="48" r="31" fill="#94e9de" opacity=".12"/><circle cx="111" cy="48" r="21" fill="#ffd69b"/><path d="M0 104Q50 52 96 65T170 41V110H0" fill="#36878d"/><path d="M4 110Q47 75 82 78T170 57V110" fill="#64c8bc"/><path d="M30 110Q93 76 170 88V110" fill="#195464"/><path d="M59 37q5 -3 9 2 3 -6 9 -5 M79 21q4 -2 6 1 2 -4 6 -4" fill="none" stroke="#dcfff7" stroke-width="1.7" stroke-linecap="round"/></svg>';
let catalog,me={},group='',teacher='',sub=0,tab='calendar',day='',days=[],request=0,results=[],mode='group',timer,profileError='',examGroup='';
const tabs=[['calendar','Расписание'],['search','Поиск'],['exam','Экзамены'],['note','Заметки'],['trip','Транспорт'],['chat','Чат']];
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
 main.innerHTML=subject+'<div class="datebar"><h1>'+title(day)+'</h1><div class="inline"><button class="square" aria-label="Предыдущая неделя" data-do="prev">'+icon('prev')+'</button>'+button('today','Сегодня','link')+'<button class="square" aria-label="Следующая неделя" data-do="next">'+icon('next')+'</button></div></div><div class="days">'+dates+'</div><div class="content"><div>'+banner+subgroup+save+(!teacher&&list.length?button('trip',icon('trip',17)+'Когда выходить?','link prompt'):'')+'</div><div><div class="row caption"><h2>Занятия</h2><small>'+esc(current.label||'')+'</small></div>'+(list.length?list.map(x=>card(x,x===selected&&x.start<=time)).join(''):button('tomorrow','Следующий день '+icon('next',16),'nextday'))+'</div></div>'+session+'<p class="foot">Время Волгограда · обновлено '+esc(catalog.loaded)+'</p>'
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
 if(tab==='chat')return showCampus(seq);
 if(tab==='trip')return showTrip(seq);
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
 const x=results[Number(a.slice(1))];dlg.close();tab=mode==='exam'?'exam':tab==='trip'&&mode==='group'?'trip':'calendar';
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
// Previously saved palettes remain editable starting colors.
const fields={bg:'Фон',paper:'Карточки',accent:'Кнопки',bright:'Акценты',ink:'Текст'};
const colorOK=x=>typeof x==='string'&&/^#[a-f\d]{6}$/i.test(x);
const validTheme=t=>t&&Object.keys(fields).every(k=>colorOK(t[k]));
const colorKey='vstu.colors.'+(tg?.initDataUnsafe?.user?.id||'guest');
const systemDark=()=>tg?.colorScheme==='dark'||(!auth&&matchMedia('(prefers-color-scheme: dark)').matches);
const rgb=h=>[1,3,5].map(i=>parseInt(h.slice(i,i+2),16));
const hex=values=>'#'+values.map(v=>Math.round(v).toString(16).padStart(2,'0')).join('');
function luminance(c){
 const [r,g,b]=rgb(c).map(n=>n/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
 return .2126*r+.7152*g+.0722*b
}
function contrast(a,b){
 const x=luminance(a),y=luminance(b);
 return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)
}
const legible=c=>luminance(c)>.179?'#000000':'#ffffff';
function mix(a,b,x){
 const dest=rgb(b);
 return hex(rgb(a).map((v,i)=>v+(dest[i]-v)*x))
}
function readable(color,bg){
 const target=legible(bg);
 for(let i=0;i<20;i++){
  const c=mix(color,target,i/20);
  if(contrast(c,bg)>=4.5)return c
 }
 return target
}
function defaults(){
 return systemDark()?{bg:'#0e181f',paper:'#17262f',accent:'#116e65',bright:'#8de5d3',ink:'#f2f8f8'}:
 {bg:'#f3f7f7',paper:'#ffffff',accent:'#106f67',bright:'#076c63',ink:'#122b36'}
}
const wheelFields={yes:'Да',no:'Нет',rim:'Обод',arrow:'Стрелка'};
const baseWheel={yes:'#74e6ce',no:'#c3afff',rim:'#192139',arrow:'#ffca66'};
let wheelColors={...baseWheel};
function paintWheel(node,colors){
 for(const k of Object.keys(wheelFields)){
  node.style.setProperty('--wheel-'+k,colors[k]);
  node.style.setProperty('--wheel-on-'+k,legible(colors[k]))
 }
}
let savedCover=null;
function validCover(c){
 return c&&typeof c.src==='string'&&c.src.length<1800000&&
  /^data:image\/jpeg;base64,[A-Za-z0-9+/]+=*$/.test(c.src)&&
  Number.isFinite(c.y)&&c.y>=0&&c.y<=100
}
function coverStyle(node,cover){
 node.classList.toggle('hasCover',!!cover);
 if(cover){
  node.style.setProperty('--cover-image','url("'+cover.src+'")');
  node.style.setProperty('--cover-y',cover.y+'%')
 }else{
  node.style.removeProperty('--cover-image');
  node.style.removeProperty('--cover-y')
 }
}
async function prepareCover(file){
 if(!file.size||file.size>20*1024*1024)throw Error('Выбери фото размером до 20 МБ.');
 if(!/^image\/(jpeg|png|webp|heic|heif|avif)$/i.test(file.type)&&
   !(file.type===''&&/\.(jpe?g|png|webp|heic|heif|avif)$/i.test(file.name)))
  throw Error('Выбери фотографию в формате JPG, PNG или WebP.');
 const img=new Image(),url=URL.createObjectURL(file);
 try{
  img.src=url;
  try{await img.decode()}catch{throw Error('Не удалось открыть фото. Попробуй JPG или PNG.')}
  const w=img.naturalWidth,h=img.naturalHeight;
  if(!w||!h||w*h>64000000)throw Error('Выбери снимок меньшего разрешения.');
  const scale=Math.min(1,1440/w,1920/h,Math.sqrt(1500000/(w*h)));
  const canvas=document.createElement('canvas');
  canvas.width=Math.max(1,Math.round(w*scale));canvas.height=Math.max(1,Math.round(h*scale));
  const ctx=canvas.getContext('2d',{alpha:false});
  ctx.fillStyle='#17181d';ctx.fillRect(0,0,canvas.width,canvas.height);
  ctx.drawImage(img,0,0,canvas.width,canvas.height);
  for(const q of [.86,.7,.5]){
   const cover={src:canvas.toDataURL('image/jpeg',q),y:50};
   if(validCover(cover))return cover
  }
  throw Error('Фото слишком большое. Попробуй другой снимок.')
 }finally{URL.revokeObjectURL(url)}
}


function loadColors(){
 try{
  const value=localStorage.getItem(colorKey);
  if(value!==null){
   const t=JSON.parse(value);
   if(t?.version===2){
    for(const k of Object.keys(wheelFields))if(colorOK(t.wheel?.[k]))wheelColors[k]=t.wheel[k];
    savedCover=validCover(t.cover)?t.cover:null;
    return validTheme(t.colors)?t.colors:null
   }
   return validTheme(t)?t:null
  }
  const id=localStorage.getItem('vstu.theme');
  if(id&&id!=='auto'&&Object.hasOwn(palettes,id)){
   const [,dark,bg,paper,accent,bright]=palettes[id];
   return {bg:'#'+bg,paper:'#'+paper,accent:'#'+accent,bright:'#'+bright,ink:dark?'#faf8fa':'#19202c'}
  }
 }catch{}
 return null
}
let savedColors=loadColors();
function paint(node,c){
 const dark=luminance(c.bg)<.179;
 node.classList.toggle('dark',dark);
 node.classList.add('custom');
 const values={...c,nav:c.paper,onAccent:legible(c.accent),blue:readable(c.bright,c.paper),
  muted:mix(c.ink,c.bg,.25),line:mix(c.paper,c.ink,.15),wash:mix(c.paper,c.bright,.13)};
 values.blue=readable(values.blue,values.wash);
 for(const key of [...Object.keys(fields),'nav','onAccent','blue','muted','line','wash'])node.style.setProperty('--'+key,values[key])
}
function theme(){
 const root=document.documentElement;
 const colors=savedColors||defaults();
 paint(root,colors);paintWheel(root,wheelColors);
 coverStyle(root,savedCover);
 $('meta[name="theme-color"]').content=colors.bg;
 try{if(tg?.isVersionAtLeast?.('6.9'))tg.setHeaderColor(colors.bg);if(tg?.isVersionAtLeast?.('6.1'))tg.setBackgroundColor(colors.bg)}catch{}
}
function hsv(c){
 const [r,g,b]=rgb(c).map(v=>v/255),v=Math.max(r,g,b),delta=v-Math.min(r,g,b);
 const h=!delta?0:v===r?(g-b)/delta:v===g?(b-r)/delta+2:(r-g)/delta+4;
 return [(h*60+360)%360,v?delta/v:0,v]
}
function fromHSV(h,s,v){
 return hex([5,3,1].map(n=>{
   const k=(n+h/60)%6;
   return 255*v*(1-s*Math.max(0,Math.min(k,4-k,1)))
 }))
}
function themes(startWheel=false){
 let draft={...(savedColors||defaults()),...wheelColors},key='accent',h,s,v,auto=!savedColors;
 $('#modalTitle').textContent='Своя тема';
 const body=$('#body');
 body.innerHTML='<div class="studio">'+
 '<div class="editorTabs"><button id="themeGeneral">Интерфейс</button><button id="themeRoulette">Рулетка</button></div>'+
 '<div id="wheelDemo" hidden><div class="wheelFrame">'+rouletteFace(false)+'<i></i></div><div class="wheelScores"><div>Да <b>1</b></div><div>Нет <b>0</b></div></div></div>'+
 '<div id="demo"><div class="demoDay"><strong>Пн</strong>14</div><div class="demoCard"><b>Расписание</b><span>10:10 – 11:40</span></div>'+art+'</div>'+
 '<input type="file" id="photoFile" accept="image/*" hidden aria-label="Фото для расписания">'+
 '<div class="photoBar"><button id="choosePhoto"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="4"/><circle cx="9" cy="9" r="2"/><path d="m4 18 5-5 3 3 5-6 4 5"/></svg><span></span></button><button id="removePhoto" hidden>Убрать фото</button></div>'+
 '<label id="photoCrop" hidden>Положение фото<input type="range" min="0" max="100" step="1" value="50" aria-label="Положение фото"></label>'+
 '<p id="photoInfo" role="status">Фото останется на этом устройстве · до 20 МБ</p>'+
 '<div class="parts">'+Object.entries({...fields,...wheelFields}).map(([k,label])=>'<button type="button" data-part="'+k+'"><i></i>'+label+'</button>').join('')+'</div>'+
 '<div id="tone" tabindex="0" role="group" aria-label="Насыщенность и яркость. Управление стрелками"><i></i></div>'+
 '<input id="hue" type="range" min="0" max="360" step="1" aria-label="Оттенок">'+
 '<div class="hexrow"><label for="code">HEX</label><input id="code" maxlength="7" spellcheck="false" autocomplete="off" aria-label="Код цвета HEX"><button id="resetColors">Как в Telegram</button></div>'+
 '<p class="hint" id="feedback" aria-live="polite"></p>'+
 '<div class="saveRow"><button data-do="close">Отмена</button><button id="applyColors" class="primary">Сохранить</button></div></div>';
 const tone=$('#tone'),hue=$('#hue'),code=$('#code'),save=$('#applyColors'),hint=$('#feedback');
 let cover=savedCover,processing=false;
 const file=$('#photoFile'),demo=$('#demo'),choose=$('#choosePhoto'),remove=$('#removePhoto'),
  crop=$('#photoCrop'),position=$('#photoCrop input'),info=$('#photoInfo');
 function preview(){
  coverStyle(demo,cover);
  choose.querySelector('span').textContent=cover?'Заменить фото':'Добавить фото';
  remove.hidden=crop.hidden=!cover;
  if(cover)position.value=cover.y
 }
 const photoInfo=info.textContent;
 function message(text,error=false){
  info.textContent=text;info.classList.toggle('problem',error)
 }
 choose.onclick=()=>file.click();
 remove.onclick=()=>{cover=null;preview();message(photoInfo)};
 position.oninput=()=>{
  if(cover){cover={...cover,y:Number(position.value)};demo.style.setProperty('--cover-y',cover.y+'%')}
 };
 file.onchange=async()=>{
  const selected=file.files[0];file.value='';
  if(!selected)return;
  processing=choose.disabled=remove.disabled=position.disabled=true;

  save.disabled=true;message('Подготовка фото…');
  try{
   cover=await prepareCover(selected);
   if(file.isConnected&&dlg.open){preview();message('Фото останется на этом устройстве.')}
  }catch(err){message(err.message||'Не удалось открыть фото.',true)}
  finally{processing=choose.disabled=remove.disabled=position.disabled=false;
   if(file.isConnected)save.disabled=!colorOK('#'+code.value.replace(/^#/,'').trim())||Math.min(contrast(draft.ink,draft.bg),contrast(draft.ink,draft.paper))<3}
 };
 preview();
 const buttons=[...body.querySelectorAll('[data-part]')];
 function update(typing=false){
  const wheel=Object.hasOwn(wheelFields,key);
  $('#themeGeneral').setAttribute('aria-pressed',String(!wheel));
  $('#themeRoulette').setAttribute('aria-pressed',String(wheel));
  $('#resetColors').textContent=wheel?'Сбросить цвета':'Как в Telegram';
  body.querySelector('.studio').classList.toggle('editingWheel',wheel);
  $('#wheelDemo').hidden=!wheel;
  paintWheel($('#wheelDemo'),draft);
  paint($('#demo'),draft);
  for(const btn of buttons){
   btn.hidden=Object.hasOwn(wheelFields,btn.dataset.part)!==wheel;
   btn.setAttribute('aria-pressed',String(btn.dataset.part===key));
   btn.firstElementChild.style.background=draft[btn.dataset.part]
  }
  tone.style.backgroundColor='hsl('+h+' 100% 50%)';
  tone.firstElementChild.style.left=(s*100)+'%';
  tone.firstElementChild.style.top=((1-v)*100)+'%';
  hue.value=String(Math.round(h));
  if(!typing)code.value=draft[key].toUpperCase();
  code.style.setProperty('--chip',draft[key]);
  const low=Math.min(contrast(draft.ink,draft.bg),contrast(draft.ink,draft.paper))<3;
  save.disabled=low||processing;
  hint.textContent=low?'Текст сливается с фоном или карточкой. Измени один из цветов.':wheel?'Цвета применятся к колесу, счёту и значку.':auto?'Тема будет меняться вместе с Telegram.':'Сохранится на этом устройстве.';
  hint.classList.toggle('problem',low)
 }
 function select(k){
  key=k;[h,s,v]=hsv(draft[k]);update()
 }
 function change(){
  if(!Object.hasOwn(wheelFields,key))auto=false;
  draft[key]=fromHSV(h,s,v);update()
 }
 for(const btn of buttons)btn.onclick=()=>select(btn.dataset.part);
 hue.oninput=()=>{h=Number(hue.value);change()};
 function point(e){
  const box=tone.getBoundingClientRect(),clamp=x=>Math.min(1,Math.max(0,x));
  s=clamp((e.clientX-box.left)/box.width);v=1-clamp((e.clientY-box.top)/box.height);change()
 }
 tone.onpointerdown=e=>{tone.setPointerCapture(e.pointerId);point(e)};
 tone.onpointermove=e=>{if(tone.hasPointerCapture(e.pointerId))point(e)};
 tone.onkeydown=e=>{
  if(!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key))return;
  e.preventDefault();
  s=Math.min(1,Math.max(0,s+(e.key==='ArrowLeft'?-.01:e.key==='ArrowRight'?.01:0)));
  v=Math.min(1,Math.max(0,v+(e.key==='ArrowDown'?-.01:e.key==='ArrowUp'?.01:0)));change()
 };
 code.onfocus=()=>code.select();
 code.oninput=()=>{
  const c='#'+code.value.replace(/^#/,'').trim();
  if(!colorOK(c)){save.disabled=true;hint.textContent='Введи шесть символов, например #FF439C.';return}
  if(!Object.hasOwn(wheelFields,key))auto=false;
  draft[key]=c;[h,s,v]=hsv(c);update(true)
 };
 $('#themeRoulette').onclick=()=>select('yes');
 $('#themeGeneral').onclick=()=>select('accent');
 $('#resetColors').onclick=()=>{
  if(Object.hasOwn(wheelFields,key))Object.assign(draft,baseWheel);
  else{Object.assign(draft,defaults());auto=true}
  select(key)
 };
 save.onclick=()=>{
  if(processing)return;
  const subset=keys=>Object.fromEntries(Object.keys(keys).map(k=>[k,draft[k]]));
  const value=auto?null:subset(fields),wheel=subset(wheelFields);
  try{localStorage.setItem(colorKey,JSON.stringify({version:2,colors:value,cover,wheel}))}
  catch{hint.textContent='Не удалось сохранить. Проверь свободное место и доступ к хранилищу.';return}
  wheelColors=wheel;savedCover=cover;savedColors=value;theme();dlg.close();toast('Оформление сохранено')
 };
 dlg.addEventListener('close',()=>{if(file.isConnected)body.replaceChildren()},{once:true});
 select(startWheel?'yes':key);dlg.showModal();dlg.scrollTop=0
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
loadSky();
async function tick(){
 loadSky();
 if(!catalog||dlg.open||document.hidden)return;
 const local=new Date(Date.now()+3*3600000).toISOString().slice(0,10);
 if(local!==catalog.today){
   try{
     const fresh=await api('/api/catalog');
     if(day===catalog.today)day=fresh.today;
     catalog=fresh;
     if(tab==='calendar'||tab==='trip')await render();
   }catch{}
 }else if(tab==='trip')refreshTrip();else if(tab==='calendar'&&main.querySelector('.days'))schedule()
}
setInterval(tick,60000);
document.addEventListener('visibilitychange',tick);

// Eight equal sectors, with a fixed pointer at twelve o'clock.
function rouletteTurn(angle,byte){
 const sector=byte%8;
 const destination=(360-sector*45)%360;
 return {angle:angle+1440+(destination-angle%360+360)%360,side:sector%2}
}
function rouletteFace(compact){
 const sectors=Array.from({length:8},(_,i)=>
  '<g class="'+(i%2?'sectorNo':'sectorYes')+'" transform="rotate('+45*i+' 140 140)">'+
  '<path d="M140 140 L91.02 21.74 A128 128 0 0 1 188.98 21.74Z" fill="'+(i%2?'#c3afff':'#74e6ce')+'" stroke="#192139" stroke-width="'+(compact?6:1.6)+'"/>'+
  (compact?'':'<circle cx="140" cy="21" r="2.6" fill="#192139"/><text x="140" y="61" fill="#17203a" font-size="21" font-weight="800" text-anchor="middle">'+(i%2?'Нет':'Да')+'</text>')+
  '</g>').join('');
 return '<svg viewBox="0 0 280 280" aria-hidden="true"><circle cx="140" cy="140" r="139" fill="#192139"/>'+sectors+
 '<circle cx="140" cy="140" r="33" fill="#192139"/><path d="M140 118Q143 137 162 140Q143 143 140 162Q137 143 118 140Q137 137 140 118" fill="#fff3cd"/></svg>'
}
function installRoulette(){
 const key=colorKey+'.roulette';
 let place={x:1,y:.89},target=1,score=[0,0],angle=0,spinning=false,drag=null,ignoreClick=false;
 try{
  const data=JSON.parse(localStorage.getItem(key));
  if(data&&[data.x,data.y].every(n=>Number.isFinite(n)&&n>=0&&n<=1))place=data
 }catch{}
 const launch=document.createElement('button');
 launch.id='wheelLaunch';launch.title='Рулетка · перетащи, чтобы переместить';
 launch.setAttribute('aria-label','Рулетка');
 launch.setAttribute('aria-haspopup','dialog');
 launch.innerHTML=rouletteFace(true)+'<i></i>';
 const game=document.createElement('dialog');
 game.id='roulette';game.setAttribute('aria-labelledby','wheelTitle');
 game.innerHTML='<div class="row"><button id="wheelColors">Цвета</button><button class="square" aria-label="Закрыть рулетку" id="wheelClose">×</button></div>'+
  '<h2 id="wheelTitle">Идти на пары сегодня?</h2><p style="font-size:13px;color:var(--muted);margin:-3px auto 14px;text-wrap:balance">Шансы равны. Преподам доступ к шансам закрыт</p>'+
  '<div class="wheelModes" role="group" aria-label="До скольких побед играть">'+[1,3,5].map(n=>'<button data-wins="'+n+'">До '+n+'</button>').join('')+'</div>'+
  '<p id="wheelRule"></p>'+
  '<div class="wheelFrame"><div id="wheelRotor">'+rouletteFace(false)+'</div><i></i></div>'+
  '<div class="wheelScores"><div>Да <b>0</b></div><div>Нет <b>0</b></div></div>'+
  '<div id="wheelStatus" role="status" aria-live="polite">Крути колесо</div>'+
  '<p id="wheelAdvice" role="status" hidden></p><div class="wheelButtons"><button id="wheelReset" aria-label="Сбросить счёт" title="Сбросить счёт"><svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 11a9 9 0 1 1 2 7M3 4v7h7"/></svg></button><button class="primary" id="wheelSpin">Крутить</button></div>'+
  '<p class="wheelHint">Кнопку рулетки можно перетащить в любое место.</p>';
 document.body.append(launch,game);
 const modes=[...game.querySelectorAll('[data-wins]')],points=[...game.querySelectorAll('.wheelScores b')];
 const rotor=$('#wheelRotor'),status=$('#wheelStatus'),spin=$('#wheelSpin'),reset=$('#wheelReset');
 function bounds(){
  const nav=$('#nav').getBoundingClientRect();
  const top=Math.max(9,Number(tg?.safeAreaInset?.top||0)+6);
  return {top,w:Math.max(1,document.documentElement.clientWidth-launch.offsetWidth-16),
   h:Math.max(1,Math.min(innerHeight,nav.top||innerHeight)-launch.offsetHeight-top-10)}
 }
 function layout(){
  const {top,w,h}=bounds();
  launch.style.left=Math.round(8+place.x*w)+'px';
  launch.style.top=Math.round(top+place.y*h)+'px'
 }
 function remember(){try{localStorage.setItem(key,JSON.stringify(place))}catch{}}
 const clamp=n=>Math.max(0,Math.min(1,n));
 launch.onpointerdown=e=>{
  if(!e.isPrimary||e.button!==0)return;
  ignoreClick=false;drag={id:e.pointerId,x:e.clientX,y:e.clientY,origin:place};
  launch.setPointerCapture(e.pointerId)
 };
 launch.onpointermove=e=>{
  if(!drag||drag.id!==e.pointerId)return;
  const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
  if(!ignoreClick&&Math.hypot(dx,dy)<6)return;
  ignoreClick=true;launch.classList.add('moving');
  const {w,h}=bounds();place={x:clamp(drag.origin.x+dx/w),y:clamp(drag.origin.y+dy/h)};layout()
 };
 function drop(e){
  if(!drag||drag.id!==e.pointerId)return;
  drag=null;launch.classList.remove('moving');if(ignoreClick)remember()
 }
 launch.onpointerup=launch.onpointercancel=launch.onlostpointercapture=drop;
 launch.onkeydown=e=>{
  const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
  if(!delta)return;
  e.preventDefault();const {w,h}=bounds();
  place={x:clamp(place.x+delta[0]*22/w),y:clamp(place.y+delta[1]*22/h)};layout();remember()
 };
 launch.onclick=e=>{
  if(ignoreClick&&e.detail!==0){ignoreClick=false;return}
  game.showModal();game.scrollTop=0
 };
 $('#wheelColors').onclick=()=>themes(true);
 $('#wheelClose').onclick=()=>game.close();
 window.addEventListener('resize',layout);
 if(window.ResizeObserver)new ResizeObserver(layout).observe($('#nav'));
 tg?.onEvent('viewportChanged',layout);layout();
 const finished=()=>score.includes(target);
 function draw(){
  const advice=$('#wheelAdvice');
  advice.hidden=!finished();
  advice.textContent=advice.hidden?'':score[0]===target?'Ещё успеешь проебать пары, а сейчас иди.':'Проёбывать, конечно, хорошо, но надо учиться.';
  points.forEach((p,i)=>{p.textContent=score[i];p.parentElement.classList.toggle('winner',score[i]===target)});
  for(const btn of modes){
   btn.disabled=spinning;
   btn.setAttribute('aria-pressed',String(Number(btn.dataset.wins)===target))
  }
  $('#wheelRule').textContent='Победит ответ, который выпадет '+target+(target===3?' раза':' раз');
  spin.disabled=spinning;reset.disabled=spinning||!score.some(Boolean);
  spin.textContent=spinning?'Крутится…':finished()?'Новая игра':'Крутить'
 }
 function restart(){
  if(spinning)return;
  score=[0,0];status.textContent='Крути колесо';draw()
 }
 reset.onclick=restart;
 for(const btn of modes)btn.onclick=()=>{
  const n=Number(btn.dataset.wins);if(!spinning&&n!==target){target=n;restart()}
 };
 spin.onclick=()=>{
  if(spinning)return;
  if(finished()){restart();return}
  const turn=rouletteTurn(angle,crypto.getRandomValues(new Uint8Array(1))[0]);
  angle=turn.angle;spinning=true;status.textContent='';draw();
  const ms=matchMedia('(prefers-reduced-motion: reduce)').matches?0:2150;
  rotor.style.transition='transform '+ms+'ms cubic-bezier(.16,.66,.15,1)';
  rotor.style.transform='rotate('+angle+'deg)';
  setTimeout(()=>{
   score[turn.side]++;spinning=false;
   const answer=turn.side?'Нет':'Да';
   status.textContent=finished()?'Итог — '+answer+'!':'Выпало «'+answer+'»';
   draw()
  },ms)
 };
 draw()
}
installRoulette();






