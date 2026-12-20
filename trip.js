
'use strict';
let transit, tripState, boardRequest=0, tripSelection=null;
const tripKey=()=> 'vstu.trip.'+(tg?.initDataUnsafe?.user?.id||'guest');
const toMin=s=> Number(s.slice(0,2))*60+Number(s.slice(3));
const clock=m=>new Date(((m%1440+1440)%1440)*60000).toISOString().slice(11,16);
const vgMinute=()=>toMin(new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Volgograd'}));
function tripPlan(items,part,ride,walk,margin,departures){
 const first=items.filter(x=>!part||!x.sub||part===x.sub).sort((a,b)=>a.start.localeCompare(b.start))[0];
 if(!first)return null;
 const latest=toMin(first.start)-ride-margin;
 const bus=departures?.filter(t=>toMin(t)<=latest).sort().at(-1);
 return {first,bus,leave:(bus?toMin(bus):latest)-walk}
}
function tripLink(url,label){
 return `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>`
}
function refreshTrip(){
 if($('#tripPlan'))tripState?.update()
}
async function showTrip(seq){
 const date=day||catalog.today, g=group, part=sub;
 main.innerHTML='<p role="status">Загружаю транспорт…</p>';
 let weekly=[],error=false;
 try{
  [transit,weekly]=await Promise.all([transit||api('/api/transport'),g?api('/api/week?'+new URLSearchParams({g,d:start(date)})).catch(()=>{error=true;return []}):[]])
 }catch{
  if(seq===request)main.innerHTML=blank('trip','Справочник недоступен',button('trip','Повторить'));
  return
 }
 if(seq!==request)return;
 const items=weekly.find(d=>d.day===date)?.items||[],dict=transit.entries;
 let cfg={home:'',fav:[],ride:35,walk:5,margin:10,dest:'проспект Ленина, 28',line:''};
 try{Object.assign(cfg,JSON.parse(localStorage.getItem(tripKey())))}catch{}
 const exists=k=>Object.hasOwn(dict,k);
 const route=k=>/^(bus|tram|trolley)\//.test(k);
 const rail=k=>k.startsWith('rail/');
 const list=Object.keys(dict);
 if(!exists(cfg.home)||route(cfg.home))cfg.home='';
 cfg.fav=Array.isArray(cfg.fav)?cfg.fav.filter(exists).slice(0,16):[];
 let current=tripSelection?.key||cfg.home,dir=tripSelection?.dir||'A',filter='stop',rows=[],homeRows=null,estimate=null;
 const save=()=>{try{localStorage.setItem(tripKey(),JSON.stringify(cfg))}catch{toast('Не удалось сохранить на устройстве')}};
 let targetPath=tripSelection?.path||'',targetName=tripSelection?.name??(current===cfg.home?cfg.line:''),showAll=false;
 tripSelection=null;
 const control=(name,label,cls='')=>`<button type="button" class="${cls}" data-trip="${esc(name)}">${label}</button>`;
 const maps='https://yandex.ru/maps/38/volgograd/';
 const traffic='ll=44.528339%2C48.71407&z=12&l=map%2Ctrf';
 const field=(k,label,max,min)=>`<label>${label}<input type="number" inputmode="numeric" id="trip-${k}" value="${esc(cfg[k])}" min="${min}" max="${max}" required></label>`;
 main.innerHTML=`<div class="trip">
 <div class="row"><h1>Транспорт</h1>${control('today','Сегодня','link')}</div>
 <div class="row tripdate">${control('prev',icon('prev')+'<span>Назад</span>')}<b>${fmt(date,{weekday:'short'})}, ${title(date)}</b>${control('next','<span>Дальше</span>'+icon('next'))}</div>
 <div class="content"><section class="tripCol">
 <article class="tripBox tripLead">
 <div class="row"><b>Когда выходить?</b>${button('pick',esc(g||'Выбрать группу'),'link')}</div>
 <div id="tripPlan" aria-live="polite"></div>
 <div id="tripHome"></div>
 <div class="tripNums">${field('walk','До остановки',120,0)}${field('ride','В пути',360,1)}${field('margin','Запас',120,0)}</div>
 <small>Начальные значения примерные. Укажи минуты и включи в путь пересадки и дорогу от остановки до корпуса.</small>
 <label>Куда ехать<input id="tripDest" maxlength="90" value="${esc(cfg.dest)}" placeholder="Адрес корпуса в Волгограде"></label>
 <div id="tripLinks"></div>
 ${transit.routing&&auth?`<details><summary>Рассчитать от меня до главного корпуса</summary><p>Координаты будут переданы Яндексу через бота для разового расчёта от текущего места до пр. Ленина, 28.</p>${control('transit','Транспорт')}${control('driving','Авто с пробками')}<div id="eta"></div></details>`:''}
 </article>
 <article class="tripBox"><div class="row"><h2>Пробки</h2>${tripLink(maps+'?'+traffic,'На весь экран')}</div>
 <div id="tripMap">${control('map',icon('pin')+'Показать карту Волгограда','primary')}</div>
 <small>Яндекс Карты · текущая ситуация на дорогах. Проверь время перед выездом.</small></article>
 </section><section class="tripCol"><article class="tripBox">
 <h2>Отправления</h2><label for="tripSearch" id="tripLabel">1. Выбери остановку</label>
 <input id="tripSearch" type="search" placeholder="Остановка, станция или № маршрута" aria-label="Поиск транспорта">
 <details id="cityFilters"><summary>Поиск по всему городу</summary><div id="tripFilters" class="tripChips"></div></details>
 <div id="tripFav" class="tripChips"></div><div id="tripList"></div>
 <div id="tripBoard"></div></article>
 <small>Время Волгограда · избранное и настройки хранятся на этом устройстве.</small></section></div></div>`;
 const root=main.querySelector('.trip');
 const home=()=>cfg.home?dict[cfg.home]:'';
 function links(){
  const dest=cfg.dest.trim();
  if(!dest){$('#tripLinks').textContent='Укажи адрес корпуса';return}
  const from=home()?'Волгоград, '+home().replace(/ \([А-Я]\)$/,''):'';
  const base=maps+'?rtext='+encodeURIComponent(from+'~Волгоград, '+dest)+'&rtt=';
  $('#tripLinks').innerHTML=tripLink(base+'mt','Маршруты до корпуса')+tripLink(base+'auto&l=map%2Ctrf','На машине')
 }
 function plan(){
  const box=$('#tripPlan');
  if(!g||error){box.textContent=error?'Не удалось получить пары':'Выбери группу для расчёта';return}
  if(!['walk','ride','margin'].every(k=>$('#trip-'+k).validity.valid)){box.textContent='Проверь время в пути и запас';return}
  const line=homeRows?.find(x=>x[0]===cfg.line);
  const auto=estimate&&Date.now()-estimate.at<300000&&date===catalog.today&&cfg.dest==='проспект Ленина, 28';
  const p=tripPlan(items,part,auto?estimate.minutes:cfg.ride,auto?0:cfg.walk,cfg.margin,auto?null:line?.[1]);
  if(!p){box.textContent='На эту дату в расписании нет пар'+(part?' для подгруппы '+part:'');return}
  const diff=(Date.parse(date)-Date.parse(catalog.today))/86400000*1440;
  const left=diff+p.leave-vgMinute();
  const passed=diff+toMin(p.first.start)<=vgMinute();
  let note=auto?'От текущего места · '+estimate.minutes+' мин':line?(p.bus?'Рейс в '+p.bus+' · '+line[0]:'Нет подходящего рейса. Проверь другой маршрут.'):cfg.line?'Нет подтверждённого рейса на эту дату':'Оценка по твоим минутам, без учёта пробок и ожидания';
  const warn=passed?'Первая пара уже началась':left<0?(p.bus&&diff+toMin(p.bus)<vgMinute()?'Рейс по расписанию уже ушёл. Проверь другие варианты.':'По расчёту уже пора выходить'):left<=60?'До выхода '+left+' мин':'';
  box.innerHTML=`<small>${part?part+' подгр. · ':''}${esc(p.first.start)} · ${esc(short(p.first.title))} ${esc(p.first.room||'')}</small>
  ${!auto&&cfg.line&&!p.bus?'':`<strong>${passed?'Выход был':'Выйти'} в ${clock(p.leave)}${p.leave<0?' накануне':''}</strong>`}
  <small>${esc(note)}</small>${warn&&(auto||!cfg.line||p.bus)?`<b class="tripWarn">${warn}</b>`:''}`
 }
 function updateHome(){
  $('#tripHome').innerHTML=cfg.home?`<div class="row">${control('home',icon('pin',16)+esc(home()),'link')}${control('clear','Убрать','link')}</div>`:
  control('find',icon('pin',16)+'Выбрать домашнюю остановку','link');
  links();plan()
 }
 const choose=(k,c='')=>control('open:'+k,esc(dict[k]),c);
 function fav(){
  $('#tripFav').innerHTML=cfg.fav.length?'<small>Избранное</small>'+cfg.fav.map(k=>choose(k,k===current?'on':'')).join(''):''
 }
 function search(){
  const q=norm($('#tripSearch').value).replace('№','');
  $('#tripLabel').textContent=filter==='stop'?'1. Выбери остановку':'Поиск по городу';
  $('#tripSearch').placeholder=filter==='stop'?'Например, площадь Ленина':'Остановка, станция или № маршрута';
  const clean=x=>norm(x).replace(/^площадь/,'пл').replace(/^улица/,'ул').replace(/[()]/g,'');
  $('#tripFilters').innerHTML=[['','Все'],['stop','Остановки'],['bus','Автобус'],['tram','Трамвай и СТ'],['trolley','Троллейбус'],['rail','Электрички']].map(([k,n])=>control('filter:'+k,n,filter===k?'on':'')).join('');
  const pool=list.filter(k=>(!filter||(filter==='stop'?!k.includes('/'):k.startsWith(filter+'/')))&&clean(dict[k]).includes(clean(q)));
  const score=k=>route(k)&&norm(dict[k].split(',')[0].split(' ').at(-1))===q?0:norm(dict[k]).startsWith(q)?1:2;
  if(q)pool.sort((a,b)=>score(a)-score(b));
  const show=!q&&filter==='stop'?['pllenina_a','pllenina_b','zhdv'].filter(exists):pool.slice(0,35);
  $('#tripList').innerHTML=show.map(k=>choose(k,'tripResult')).join('')||'<small>Ничего не найдено</small>'
 }
 function linePicker(){
  const picker=$('#tripPicker');
  if(!picker||route(current)||rail(current)||!rows.length)return;
  const families=new Map();
  rows.forEach(([name,,path],i)=>{
   const label=name.split(',')[0].trim();
   const key=path.split('/').slice(0,2).join('/')||label;
   if(!families.has(key))families.set(key,{label,ids:[]});
   families.get(key).ids.push(i)
  });
  const choices=[...families.values()].sort((a,b)=>a.label.localeCompare(b.label,'ru',{numeric:true}));
  const index=rows.findIndex(([name,,path])=>targetPath?path===targetPath&&name===targetName:name===targetName);
  const family=choices.find(x=>x.ids.includes(index));
  const select=choices.map(({label,ids},i)=>`<option value="${i}" ${ids.includes(index)?'selected':''}>${esc(label)}</option>`).join('');
  const options=family?.ids.map(i=>`<option value="${i}" ${i===index?'selected':''}>${esc(rows[i][0].split(',').slice(1).join(',').trim()||rows[i][0])}</option>`).join('');
  picker.innerHTML=`<label>2. Транспорт на остановке
   <select id="stopRoute"><option value="">Выбери маршрут</option>${select}</select></label>
   ${family&&family.ids.length>1?`<label>Направление<select id="stopDirection">${options}</select></label>`:''}
   ${control('allLines',showAll?'Скрыть список':'Все маршруты остановки','link')}`;
  function selectLine(i){
   targetName=rows[i]?.[0]||'';targetPath=rows[i]?.[2]||'';showAll=false;
   linePicker();renderRows()
  }
  $('#stopRoute').onchange=e=>{
   const value=e.target.value;
   selectLine(value===''?-1:choices[Number(value)].ids[0])
  };
  if($('#stopDirection'))$('#stopDirection').onchange=e=>selectLine(Number(e.target.value))
 }
 function renderRows(){
  const box=$('#tripRows');if(!box)return;
  const now=date===catalog.today?vgMinute():0;
  const all=rows.map(([name,times,path],i)=>({name,times,path,i,next:times.filter(t=>toMin(t)>=now)}));
  if(!route(current))all.sort((a,b)=>(a.next[0]||'99').localeCompare(b.next[0]||'99'));
  const stop=!route(current)&&!rail(current);
  const view=stop&&!showAll?all.filter(x=>targetPath?x.path===targetPath&&x.name===targetName:x.name===targetName):all;
  if(stop&&all.length&&!view.length){
   box.innerHTML=targetName?'<small>На эту дату нет рейсов выбранного направления. Выбери другой маршрут.</small>':'';
   return
  }
  box.innerHTML=view.map(({name,times,path,i,next})=>`<div class="tripLine"><b>${esc(name)}</b>
  <div class="tripTimes">${next.slice(0,4).join(' · ')||'Рейсов больше нет'}</div>
  ${times.length>1?`<details><summary>Все отправления</summary>${times.join(' · ')}</details>`:''}
  ${route(current)&&exists(path)?control('open:'+path,'К остановке','link'):''}
  ${!route(current)?control('line:'+i,cfg.home===current&&cfg.line===name?'Убрать из расчёта':'К первой паре','link'):''}</div>`).join('')||'<p>Нет доступных отправлений. Проверь полное расписание.</p>'
 }
 async function board(){
  const id=++boardRequest,k=current;
  if(!k)return;
  const box=$('#tripBoard'), train=rail(k),run=route(k);
  const url=train?'https://volgograd.elektrichki.net/raspisanie/'+k.slice(5)+'/':'https://kudikina.ru/vlg/'+k+(run?'/'+dir:'')+'?d='+new Date(date).getUTCDay();
  rows=[];
  box.innerHTML=`<h3>${esc(dict[k])}</h3><div class="tripChips">${control('fav',cfg.fav.includes(k)?'Из избранного':'+ В избранное')}
  ${run?control('flip','Сменить направление · '+dir):control('set',cfg.home===k?'Домашняя остановка':'Сделать домашней')}</div>
  <small>${title(date)} · ${train?'Только ежедневные. Особые рейсы смотри в полном расписании.':'По расписанию дня недели, без GPS. Возможны изменения в праздники.'}</small>
  <div class="tripSources">${tripLink(url,train?'Электрички.net':'Кудикина')}${train?tripLink('https://volgogradtransprigorod.ru/novosti-i-sobytiya/izmeneniya-v-raspisanii','Изменения'):tripLink(maps+'transport/?text='+encodeURIComponent(dict[k].split(',')[0]),'На карте')}${run?tripLink('https://kudikina.ru/vlg/'+k+'/online','Онлайн-табло'):''}</div>
  <div id="tripPicker"></div><div id="tripRows" role="status">Загружаю рейсы…</div>`;
  try{
   const result=await api('/api/board?'+new URLSearchParams({id:k,date,dir}));
   if(!root.isConnected||id!==boardRequest)return;
   rows=result.rows;if(k===cfg.home)homeRows=rows;
   if(run&&rows.length)box.querySelector('h3').textContent=dict[k].split(',')[0]+' · '+rows[0][0]+' → '+rows.at(-1)[0];
   linePicker();renderRows();plan()
  }catch(err){
   if(root.isConnected&&id===boardRequest)$('#tripRows').innerHTML=esc(err.message)+control('retry','Обновить','link')
  }
 }
 tripState={update(){plan();if(rows.length&&!root.querySelector('details[open]'))renderRows()}};
 $('#tripSearch').oninput=search;
 $('#tripDest').oninput=e=>{estimate=null;cfg.dest=e.target.value;links();save();plan()};
 for(const k of ['walk','ride','margin'])$('#trip-'+k).oninput=e=>{
  if(e.target.validity.valid){cfg[k]=Number(e.target.value);save()}
  estimate=null;plan()
 };
 root.onclick=async e=>{
  const a=e.target.closest('[data-trip]')?.dataset.trip;if(!a)return;
  const [cmd,key]=a.split(':');
  if(['today','prev','next'].includes(cmd)){
   tripSelection={key:current,dir,path:targetPath,name:targetName};day=cmd==='today'?catalog.today:shift(date,cmd==='prev'?-1:1);
   return render()
  }
  if(cmd==='filter'||cmd==='find'){
   filter=cmd==='find'?'stop':key;$('#tripSearch').value='';search();$('#tripSearch').focus();return
  }
  if(cmd==='allLines'){
   showAll=!showAll;linePicker();renderRows();return
  }
  if(cmd==='open'||cmd==='home'){
   current=cmd==='home'?cfg.home:key;dir='A';if(!exists(current))return;
   targetPath='';targetName=current===cfg.home?cfg.line:'';showAll=false;
   $('#cityFilters').open=false;filter='stop';$('#tripSearch').value='';search();$('#tripList').innerHTML='';fav();board();$('#tripBoard').scrollIntoView({block:'start'});return
  }
  if(cmd==='flip'||cmd==='retry'){if(cmd==='flip')dir=dir==='A'?'B':'A';return board()}
  if(cmd==='fav'){
   if(!cfg.fav.includes(current)&&cfg.fav.length>=16)return toast('Можно сохранить до 16 остановок и маршрутов');
   cfg.fav=cfg.fav.includes(current)?cfg.fav.filter(x=>x!==current):[current,...cfg.fav];save();fav();
   e.target.textContent=cfg.fav.includes(current)?'Из избранного':'+ В избранное';return
  }
  if(['set','line','clear'].includes(cmd)){
   estimate=null;
   const name=cmd==='line'?rows[Number(key)][0]:'';
   cfg.line=cfg.home===current&&name===cfg.line?'':name;
   if(cmd==='line'&&cfg.line){targetName=name;targetPath=rows[Number(key)][2];showAll=false;linePicker()}
   cfg.home=cmd==='clear'?'':current;homeRows=rows;save();updateHome();renderRows();
   const set=root.querySelector('[data-trip="set"]');if(set)set.textContent=cfg.home===current?'Домашняя остановка':'Сделать домашней';
   if(cmd!=='clear')$('#tripPlan').scrollIntoView({block:'center'});return
  }
  if(cmd==='map'){
   $('#tripMap').innerHTML=`<iframe title="Пробки в Волгограде" referrerpolicy="no-referrer" src="https://yandex.ru/map-widget/v1/?${traffic}"></iframe>`;return
  }
  if(cmd==='driving'||cmd==='transit'){
   const eta=$('#eta');
   if(date!==catalog.today||cfg.dest!=='проспект Ленина, 28'){eta.textContent='Доступно на сегодня для проспекта Ленина, 28';return}
   eta.textContent='Определяю время в пути…';
   try{
    const {coords}=await new Promise((ok,no)=>navigator.geolocation.getCurrentPosition(ok,no,{timeout:10000}));
    if(!root.isConnected)return;
    const r=await api('/api/route',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({auth,lat:+coords.latitude.toFixed(4),lon:+coords.longitude.toFixed(4),mode:cmd})});
    if(!root.isConnected)return;
    estimate={...r,at:Date.now()};
    eta.textContent=(cmd==='driving'&&r.traffic==='realtime'?'С пробками':'Прогноз')+' · '+r.minutes+' мин · Яндекс Карты. Расчёт на 5 минут.'+(r.minutes>cfg.walk+cfg.ride?' Дольше обычного на '+(r.minutes-cfg.walk-cfg.ride)+' мин.':'');
    plan()
   }catch(err){eta.textContent=err instanceof Error&&!err.code?err.message:'Геопозиция недоступна. Укажи минуты вручную.'}
  }
 };
 fav();search();updateHome();board();
 if(cfg.home&&current!==cfg.home&&cfg.line){
  try{
   const data=await api('/api/board?'+new URLSearchParams({id:cfg.home,date}));
   if(root.isConnected&&cfg.home!==current){homeRows=data.rows;plan()}
  }catch{}
 }
}

