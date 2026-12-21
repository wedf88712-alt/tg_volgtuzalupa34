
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
 if($('#vehicle'))tripState?.update()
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
 let cfg={vehicle:'public',park:10,manual:false,home:'',fav:[],ride:35,walk:5,margin:10,dest:'проспект Ленина, 28',line:''};
 try{Object.assign(cfg,JSON.parse(localStorage.getItem(tripKey())))}catch{}
 const exists=k=>Object.hasOwn(dict,k);
 Object.assign(cfg,{walk:5,park:10,margin:10,manual:false,dest:'проспект Ленина, 28'});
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
 main.innerHTML=`<section class="trip simpleTrip">
 <div class="row"><h1>Транспорт</h1><div class="inline dateStep">${control('prev',icon('prev',16)+'<span>Назад</span>')}${control('today',date===catalog.today?'Сегодня':title(date),'link')}${control('next','<span>Дальше</span>'+icon('next',16))}</div></div>
 <div id="vehicle" class="tabs"></div>
 <div id="roadScore" class="tripBox" aria-live="polite" hidden></div>
 <article class="tripBox tripLead">
 <label for="tripSearch" id="tripLabel">Откуда едем?</label>
 <input id="tripSearch" type="search" placeholder="Остановка, станция или № маршрута" aria-label="Поиск транспорта">
 <div id="tripFav" class="tripChips"></div><div id="tripList"></div>
 <details id="cityFilters"><summary>Поиск по всему городу</summary><div id="tripFilters" class="tripChips"></div></details>
 </article>
 <div id="tripBoard"></div>
 <details id="trafficDetails" class="tripBox"><summary>Карта пробок</summary>
 <div id="tripMap"></div><small>Балл по Волгограду обновляется каждые две минуты. Для поездок в ближайший час он даёт примерный запас.</small></details>
 <details class="tripBox moreTrip"><summary>Домашняя остановка и маршрут</summary>
 <div class="row"><b>ВолгГТУ · Ленина, 28</b>${button('pick',esc(g||'Выбрать группу'),'link')}</div>
 <div id="tripHome"></div><div id="tripLinks"></div><small id="tripHint"></small></details>
 </section>`;
 const root=main.querySelector('.trip');
 const home=()=>cfg.home?dict[cfg.home]:'';
 let travel=null, travelSeq=0,jam=null,jamAt=0,liveDelay=null,source='',travelLine='';
 const isCar=()=>cfg.vehicle==='car';
 const defaultDest=()=>cfg.dest.trim()==='проспект Ленина, 28';
 const firstClass=()=>tripPlan(items,part,0,0,0)?.first;
 function showMode(){
  $('#vehicle').innerHTML=control('public','Общественный',!isCar()?'on':'')+control('car','На машине',isCar()?'on':'');
  $('#roadScore').hidden=!isCar();
  $('#trafficDetails').open=false;
  root.querySelector('.tripLead').hidden=!!current;
  $('#cityFilters').hidden=isCar();
  $('#tripHint').textContent=isCar()?'Заложено 10 мин на парковку и проход, ещё 10 мин до пары.':'Для расчёта выхода заложено 5 мин до остановки и 10 мин запаса до пары.';
 }
 function loadMap(){
  $('#tripMap').innerHTML=`<iframe title="Пробки в Волгограде" referrerpolicy="no-referrer" src="https://yandex.ru/map-widget/v1/?${traffic}"></iframe>`
 }
 let checked=0,fetching=false;
 function drawScore(){
  const score=$('#roadScore');
  if(jam===null){
   score.innerHTML=`<div><b>Пробки в Волгограде</b><small>${fetching?'Обновляю…':'Нет свежих данных'}</small></div>${control('refreshJam','Обновить','link')}`;
   return
  }
  const time=new Date(jamAt).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Volgograd'});
  const color=jam<4?'#5cdbad':jam<7?'#ffc869':'#ff8686';
  const unit=jam===1?'балл':jam>=2&&jam<=4?'балла':'баллов';
  const label=jam<4?'Дороги свободны':jam<7?'Есть заторы':'Сильные пробки';
  score.innerHTML=`<div><small>Пробки · Волгоград</small><strong>${jam} ${unit}</strong>
    <small>${label} · ${time}</small></div>
    <div class="scoreScale" style="--scoreColor:${color}">
    <div aria-hidden="true">${Array.from({length:10},(_,i)=>`<i class="${i<jam?'filled':''}"></i>`).join('')}</div>
    ${tripLink(maps+'?'+traffic,'Яндекс Карты')}</div>`
 }
 async function refreshScore(force=false){
  if(jam!==null&&Date.now()-jamAt>600000){jam=null;drawScore()}
  if(fetching||!force&&Date.now()-checked<120000)return;
  fetching=true;checked=Date.now();if(jam===null)drawScore();
  try{
   const r=await api('/api/traffic');
   if(!root.isConnected)return;
   if(Number.isInteger(r.level)&&r.level>=0&&r.level<=10&&Math.abs(Date.now()-r.observed*1000)<=600000){
    jam=r.level;jamAt=r.observed*1000
   }
  }catch{}finally{
   fetching=false;
   if(root.isConnected){drawScore();plan()}
  }
 }
 function atRoadTime(t){
  if(date!==catalog.today||jam===null||Date.now()-jamAt>600000)return false;
  const delta=t-vgMinute();
  return delta>=-10&&delta<=60
 }
 function roadTime(){
  const first=firstClass();
  if(!first)return vgMinute();
  return toMin(first.start)-cfg.margin-(isCar()?cfg.park+(travel?.minutes||0):0)
 }
 function extra(minutes,t=roadTime()){
  if(!minutes)return 0;
  if(liveDelay)return liveDelay.extra;
  if(atRoadTime(t))return Math.ceil(minutes*([0,0,.03,.06,.1,.16,.24,.35,.5,.7,1][jam]));
  return 0
 }
 function jamText(minutes,t=roadTime()){
  if(!minutes)return '';
  if(liveDelay)return 'Прогноз Яндекса · +'+liveDelay.extra+' мин';
  if(atRoadTime(t))return `По городу ${jam}/10 · примерный запас +${extra(minutes,t)} мин`;
  return date===catalog.today&&jam===null?'Без данных о пробках':'Без поправки на текущие пробки'
 }
 function alternatives(){
  if(!travel?.options)return [];
  return travel.options.filter(x=>!x.via||x.atHub+6+extra(x.road,x.depart)<=x.change).map(x=>({...x,end:x.arrive+x.foot+extra(x.road,x.depart)}))
 }
 function recommended(){
  const target=firstClass();
  if(!target)return null;
  return alternatives().filter(x=>x.end+cfg.margin<=toMin(target.start)).sort((a,b)=>b.depart-a.depart||a.end-b.end)[0]
 }
 async function calculate(stop,line=''){
  const ticket=++travelSeq;
  estimate=null;liveDelay=null;source=stop;travelLine=line;travel=null;
  if(!stop||!defaultDest()||cfg.manual||isCar()&&rail(stop)){links();plan();return}
  travel={pending:true};links();plan();
  const valid=()=>ticket===travelSeq&&root.isConnected;
  try{
   const result=await api((isCar()?'/api/drive?':'/api/journey?')+new URLSearchParams({id:stop,date,line}));
   if(!valid())return;
   travel=result;plan();links();
   const first=firstClass(),near=nextRun(),closest=near&&alternatives().find(x=>x.depart===toMin(near)),best=closest||recommended();
   if(!auth||!transit.routing||(!isCar()&&(!best?.road||best.via)))return;
   const when=isCar()?(first?toMin(first.start)-cfg.margin-cfg.park-result.minutes:vgMinute()):best.depart;
   if(when<0||date<catalog.today||date===catalog.today&&when<vgMinute())return;
   const data={auth,mode:isCar()?'car':'delay',stop,path:best?.path,dest:best?.dest,when:date+'T'+clock(when)};
   const r=await api('/api/route',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}).catch(()=>null);
   if(!r||!valid())return;
   if(isCar()&&['forecast','realtime'].includes(r.traffic))liveDelay={source:r.traffic,extra:Math.max(0,r.minutes-result.minutes)};
   else if(!isCar())liveDelay=r;
   if(!isCar()&&liveDelay&&recommended()&&recommended().path!==best.path)liveDelay=null;
   if(liveDelay)liveDelay.at=Date.now();
   plan()
  }catch(err){
   if(valid()){travel={error:err.message};plan()}
  }
 }
 function automatic(box){
  if(!source||cfg.manual||!defaultDest()||estimate&&Date.now()-estimate.at<300000)return false;
  const first=firstClass();
  const head=first?`<small>${first.start} · ${esc(short(first.title))}</small>`:'';
  let rideAt,leave,arrival,details='',minutes=0;
  if(isCar()&&rail(source)){box.innerHTML=head+'<small>Для авто выбери городскую остановку рядом со станцией.</small>';return true}
  if(!travel||travel.pending){box.innerHTML=head+'<small>Считаю дорогу…</small>';return true}
  if(travel.error){box.innerHTML=head+`<small>${esc(travel.error)}</small>`+control('recalc','Повторить','link');return true}
  if(isCar()){
   minutes=travel.minutes;
   details=`${travel.km} км · ${minutes+extra(minutes)} мин за рулём · ${cfg.park} мин на парковку и проход`;
   if(first){
    leave=toMin(first.start)-cfg.margin-cfg.park-minutes-extra(minutes);
    arrival=toMin(first.start)-cfg.margin
   }
  }else if(travel.walk){
   details=`До корпуса пешком около ${travel.walk} мин`;
   if(first){leave=toMin(first.start)-cfg.margin-travel.walk-cfg.walk;arrival=toMin(first.start)-cfg.margin}
  }else{
   const best=first?recommended():alternatives().filter(x=>date!==catalog.today||x.depart>=vgMinute()+cfg.walk).sort((a,b)=>a.end-b.end)[0];
   if(!best){
    box.innerHTML=head+`<small>${travel.options.length?(first?'Не нашёл рейс, который успевает к первой паре с этим запасом.':'На сегодня подходящих рейсов не осталось.'):'Не удалось подтвердить путь до корпуса. Проверь направление или выбери другую остановку.'}</small>`+(travelLine?control('anyLine','Искать по всем маршрутам остановки','link'):'');
    return true
   }
   rideAt=best.depart;minutes=best.road;leave=best.depart-cfg.walk;arrival=best.end;
   details=`${esc(best.line)} в ${clock(best.depart)}${best.via?` · пересадка на ${esc(dict[best.via])}, ${esc(best.second)} в ${clock(best.change)}`:''} → ${esc(dict[best.dest])} · ${best.arrive-best.depart+extra(minutes,best.depart)} мин в пути, затем ${best.foot} мин пешком`;
  }
  const left=(Date.parse(date)-Date.parse(catalog.today))/86400000*1440+(leave||0)-vgMinute();
  const past=first&&((date<catalog.today)||(date===catalog.today&&toMin(first.start)<=vgMinute()));
  const warning=past?'Первая пара уже началась':left<0?'Расчётное время выхода прошло':left<=60?'До выхода '+left+' мин':'';
  box.innerHTML=head+(first?`<strong>${past?'Выход был':isCar()?'Выехать':'Выйти'} в ${clock(leave)}${leave<0?' накануне':''}</strong>
   <b>К корпусу ≈ ${clock(arrival)} · всего ${arrival-leave} мин</b>`:`<small>${g?'На выбранную дату нет пар':'Выбери группу, чтобы узнать время выхода'}</small>`)+
   `<small>${details}</small>`+(minutes?`<small>${jamText(minutes,rideAt)}</small>`:'')+
   (first&&warning?`<b class="tripWarn">${warning}</b>`:'')+
   (isCar()&&first?roadWarning(date,leave):'')+
   (!isCar()&&!travel.walk?'<small>Оценка по расписанию, без GPS</small>':'');
  return true
 }
 function links(){
  const dest=cfg.dest.trim();
  if(!dest){$('#tripLinks').textContent='Укажи адрес корпуса';return}
  const from=travel?.point?travel.point.join(','):(source||cfg.home)?'Волгоград, '+dict[source||cfg.home].replace(/ \([А-Я]\)$/,''):'';
  const base=maps+'?rtext='+encodeURIComponent(from+'~Волгоград, '+dest)+'&rtt=';
  $('#tripLinks').innerHTML=tripLink(base+'mt','Маршруты до корпуса')+tripLink(base+'auto&l=map%2Ctrf','Автомаршрут')+(isCar()?'<small>От остановки · OSRM / © '+tripLink('https://www.openstreetmap.org/copyright','OpenStreetMap')+' '+tripLink('https://www.openstreetmap.org/fixthemap','Исправить карту')+'</small>':'')
 }
 function selectedRow(){
  return rows.find(([name,,path])=>name===targetName&&(!targetPath||path===targetPath))
 }
 function nextRun(){
  if(!targetName||isCar())return null;
  const times=selectedRow()?.[1]||[];
  const now=date===catalog.today?vgMinute():0;
  return date<catalog.today?null:times.find(t=>toMin(t)>=now)
 }
 function routeAverage(){
  if(!travel?.options?.length||!targetName||isCar())return null;
  const t=nextRun(),focus=t?toMin(t):null;
  const samples=travel.options.filter(x=>!targetPath||x.path===targetPath);
  const ref=samples.filter(x=>focus===null||x.depart===focus).sort((a,b)=>(a.arrive-a.depart+a.foot)-(b.arrive-b.depart+b.foot))[0]||samples[0];
  if(!ref)return null;
  const same=samples.filter(x=>x.dest===ref.dest&&x.path===ref.path&&x.via===ref.via&&x.second===ref.second);
  const local=same.filter(x=>focus!==null&&Math.abs(x.depart-focus)<=60);
  const use=local.length>=2?local:same;
  const avg=Math.round(use.reduce((v,x)=>v+x.arrive-x.depart+extra(x.road,ref.depart),0)/use.length);
  return {avg,ref,count:use.length,near:local.length>=2}
 }
 function arrivalCard(){
  const el=$('#arrival');if(!el)return;
  const row=selectedRow();
  if(!row||isCar()||route(current)||showAll){el.innerHTML='';return}
  const t=nextRun(),delta=t?toMin(t)-vgMinute():0;
  const when=date<catalog.today?'Дата прошла':!t?'Рейсов больше нет':date!==catalog.today?'Первый рейс':delta===0?'Сейчас':'Через '+delta+' мин';
  const info=routeAverage();
  const next=t?row[1].filter(x=>x>t).slice(0,3):[];
  let summary='';
  if(info){
   const {avg,ref,count,near}=info;
   summary=`<div class="duration"><span>${count===1?'В пути': 'В среднем в пути'}</span><b>≈ ${avg} мин</b></div>
    <small>До ${esc(dict[ref.dest])}${ref.via?' с пересадкой на '+esc(dict[ref.via]):''} · затем ${ref.foot} мин пешком до ВолгГТУ</small>
    <small>${count>1?(near?'За час':'За день')+' · '+count+' по расписанию':'Один рейс по расписанию'}${ref.road?' · '+esc(jamText(ref.road,ref.depart)):''}</small>`
  }else if(travel?.pending)summary='<small>Считаю время поездки…</small>';
  el.innerHTML=`<div class="nextStop"><small>${esc(row[0])}</small>
    <div class="duration"><span>${when}</span>${t?`<strong>${t}</strong>`:''}</div>
    <small>На остановке по расписанию · без GPS</small>
    ${next.length?`<small>Затем ${next.join(' · ')}</small>`:''}${summary}</div>`
 }
 function plan(){
  const box=$('#tripPlan');if(!box)return;
  arrivalCard();
  if(route(current)||!source||source!==current){box.innerHTML='';return}
  if(error){box.textContent='Не удалось получить пары';return}
  if(!isCar()&&selectedRow()&&travel?.options?.length&&(!firstClass()||date<catalog.today||date===catalog.today&&toMin(firstClass().start)<=vgMinute())){box.innerHTML='';return}
  if(!isCar()&&!targetName&&!travel?.walk){
   box.innerHTML=travel?.pending?'<small>Подбираю рейс к первой паре…</small>':'';
   if(!firstClass()||!recommended())return
  }
  automatic(box)
  if(firstClass()&&box.innerHTML&&!travel?.pending&&!travel?.error)box.insertAdjacentHTML("afterbegin","<b>К первой паре</b>");
 }
 function updateHome(){
  $('#tripHome').innerHTML=cfg.home?`<div class="row">${control('home',icon('pin',16)+esc(home()),'link')}${control('clear','Убрать','link')}</div>`:
  control('find',icon('pin',16)+'Выбрать домашнюю остановку','link');
  links();plan()
 }
 const choose=(k,c='')=>control('open:'+k,esc(dict[k]),c);
 function fav(){
  const favorites=cfg.fav.filter(k=>!isCar()||!k.includes('/'));
  $('#tripFav').innerHTML=favorites.length?'<small>Избранное</small>'+favorites.map(k=>choose(k,k===current?'on':'')).join(''):''
 }
 function search(){
  const q=norm($('#tripSearch').value).replace('№','');
  $('#tripLabel').textContent=isCar()?'Откуда едем?':filter==='stop'?'Остановка':'Поиск по городу';
  $('#tripSearch').placeholder=filter==='stop'?(isCar()?'Ближайшая остановка':'Название остановки'):'Остановка, станция или № маршрута';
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
  if(!picker||route(current)||!rows.length)return;
  if(isCar()){picker.innerHTML='';return}
  const families=new Map();
  rows.forEach(([name,,path],i)=>{
   const label=name.split(',')[0].trim();
   const key=path.split('/').slice(0,2).join('/')||name;
   if(!families.has(key))families.set(key,{label,ids:[]});
   families.get(key).ids.push(i)
  });
  const choices=[...families.values()].sort((a,b)=>a.label.localeCompare(b.label,'ru',{numeric:true}));
  const index=rows.findIndex(([name,,path])=>targetPath?path===targetPath&&name===targetName:name===targetName);
  const family=choices.find(x=>x.ids.includes(index));
  const select=choices.map(({label,ids},i)=>`<option value="${i}" ${ids.includes(index)?'selected':''}>${esc(label)}</option>`).join('');
  const options=family?.ids.map(i=>`<option value="${i}" ${i===index?'selected':''}>${esc(rows[i][0].split(',').slice(1).join(',').trim()||rows[i][0])}</option>`).join('');
  picker.innerHTML=`<label>Маршрут
   <select id="stopRoute"><option value="">Выберите транспорт</option>${select}</select></label>
   ${family&&family.ids.length>1?`<label>Направление<select id="stopDirection">${options}</select></label>`:''}
   `;
  function selectLine(i){
   targetName=rows[i]?.[0]||'';targetPath=rows[i]?.[2]||'';showAll=false;
   const toggle=root.querySelector('[data-trip="allLines"]');if(toggle)toggle.textContent='Все маршруты остановки';
   linePicker();renderRows();calculate(current,targetName)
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
  if(isCar()&&!route(current)){box.innerHTML='';return}
  const stop=!route(current);
  const view=stop&&!showAll?all.filter(x=>targetPath?x.path===targetPath&&x.name===targetName:x.name===targetName):all;
  if(stop&&all.length&&!view.length){
   box.innerHTML=targetName?'<small>На эту дату нет рейсов выбранного направления. Выбери другой маршрут.</small>':'';
   return
  }
  if(stop&&!showAll&&view.length){
   const {i,name,times}=view[0];
   box.innerHTML='<details><summary>Все рейсы на день</summary>'+times.join(' · ')+'</details>'+control('line:'+i,cfg.home===current&&cfg.line===name?'Убрать из сохранённых':'Сохранить для первой пары','link');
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
  rows=[];travel=null;travelSeq++;source='';
  const box=$('#tripBoard'), train=rail(k),run=route(k);
  const url=train?'https://volgograd.elektrichki.net/raspisanie/'+k.slice(5)+'/':'https://kudikina.ru/vlg/'+k+(run?'/'+dir:'')+'?d='+new Date(date).getUTCDay();
  box.innerHTML=`<article class="tripBox routeCard"><div class="row"><h3>${esc(dict[k])}</h3>${control('find','Изменить','link')}</div>
  <div id="tripPicker"></div><div id="arrival" aria-live="polite"></div><div id="tripPlan"></div>
  <div id="tripRows" role="status">Загружаю рейсы…</div>
  <details class="routeActions"><summary>Ещё</summary><div class="tripChips">${control('fav',cfg.fav.includes(k)?'Из избранного':'+ В избранное')}
  ${!isCar()&&!run?control('allLines','Все маршруты остановки','link'):''}
  ${run?control('flip','Сменить направление · '+dir):control('set',cfg.home===k?'Домашняя остановка':'Сделать домашней')}</div>
  ${isCar()?'':`<small>${title(date)} · ${train?'Только ежедневные. Особые рейсы смотри в полном расписании.':'По расписанию дня недели, без GPS. Возможны изменения в праздники.'}</small>
  <div class="tripSources">${tripLink(url,train?'Электрички.net':'Кудикина')}${train?tripLink('https://volgogradtransprigorod.ru/novosti-i-sobytiya/izmeneniya-v-raspisanii','Изменения'):tripLink(maps+'transport/?text='+encodeURIComponent(dict[k].split(',')[0]),'На карте')}${run?tripLink('https://kudikina.ru/vlg/'+k+'/online','Онлайн-табло'):''}</div>`}
  </details></article>`;
  if(!run)calculate(k,targetName);else links();
  if(isCar()&&!run){$('#tripRows').innerHTML='';return}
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
 tripState={update(){refreshScore();if(liveDelay&&Date.now()-liveDelay.at>300000){liveDelay=null;calculate(source,travelLine)}plan();if(rows.length&&!root.querySelector('details[open]'))renderRows()}};
 $('#trafficDetails').ontoggle=()=>{if(root.isConnected&&$('#trafficDetails').open&&!$('#tripMap iframe'))loadMap()};
 $('#tripSearch').oninput=search;
 root.onclick=async e=>{
  const a=e.target.closest('[data-trip]')?.dataset.trip;if(!a)return;
  const [cmd,key]=a.split(':');
  if(cmd==='refreshJam')return refreshScore(true);
  if(cmd==='recalc')return calculate(source,travelLine);
  if(cmd==='anyLine'){targetName='';targetPath='';linePicker();renderRows();return calculate(current,'')}
  if(cmd==='car'||cmd==='public'){
   cfg.vehicle=cmd;if(isCar()&&(route(current)||rail(current))){current='';targetName='';targetPath='';$('#tripBoard').innerHTML='';travelSeq++;source='';travel=null}
   $('#tripBoard').hidden=false;save();showMode();filter='stop';fav();search();return board()
  }
  if(['today','prev','next'].includes(cmd)){
   tripSelection={key:current,dir,path:targetPath,name:targetName};day=cmd==='today'?catalog.today:shift(date,cmd==='prev'?-1:1);
   return render()
  }
  if(cmd==='filter'||cmd==='find'){
   if(cmd==='find'){root.querySelector('.tripLead').hidden=false;$('#tripBoard').hidden=true}
   filter=cmd==='find'?'stop':key;$('#tripSearch').value='';search();$('#tripSearch').focus();return
  }
  if(cmd==='allLines'){
   showAll=!showAll;e.target.textContent=showAll?'Скрыть список':'Все маршруты остановки';linePicker();renderRows();plan();return
  }
  if(cmd==='open'||cmd==='home'){
   current=cmd==='home'?cfg.home:key;dir='A';if(!exists(current))return;
   targetPath='';targetName=current===cfg.home?cfg.line:'';showAll=false;
   $('#cityFilters').open=false;filter='stop';$('#tripSearch').value='';root.querySelector('.tripLead').hidden=true;$('#tripBoard').hidden=false;fav();board();$('#vehicle').scrollIntoView({block:'start'});return
  }
  if(cmd==='flip'||cmd==='retry'){if(cmd==='flip')dir=dir==='A'?'B':'A';return board()}
  if(cmd==='fav'){
   if(!cfg.fav.includes(current)&&cfg.fav.length>=16)return toast('Можно сохранить до 16 остановок и маршрутов');
   cfg.fav=cfg.fav.includes(current)?cfg.fav.filter(x=>x!==current):[current,...cfg.fav];save();fav();
   e.target.textContent=cfg.fav.includes(current)?'Из избранного':'+ В избранное';return
  }
  if(['set','line','clear'].includes(cmd)){
   estimate=null;
   const name=cmd==='line'?rows[Number(key)][0]:cmd==='set'?targetName:'';
   cfg.line=cmd==='line'&&cfg.home===current&&name===cfg.line?'':name;
   if(cmd==='line'&&cfg.line){targetName=name;targetPath=rows[Number(key)][2];showAll=false;linePicker()}
   cfg.home=cmd==='clear'?'':current;homeRows=rows;save();updateHome();renderRows();if(current&&!route(current))calculate(current,targetName);
   const set=root.querySelector('[data-trip="set"]');if(set)set.textContent=cfg.home===current?'Домашняя остановка':'Сделать домашней';
   if(cmd!=='clear'&&$('#tripPlan'))$('#tripPlan').scrollIntoView({block:'center'});return
  }
 };
  showMode();fav();search();updateHome();board();refreshScore()
}
let skyData,skyFetched=0;
function condition(c,mm){
 if(c>=95)return 'Гроза';
 if([56,57,66,67].includes(c))return 'Ледяной дождь';
 if(c>=71&&c<=77||c===85||c===86)return 'Снег';
 if(c>=51||mm>0)return 'Дождь';
 if(c>=45)return 'Туман';
 return 'Без осадков'
}
function skyFor(day,minute){
 const h=skyData?.hourly;if(!h||minute<0)return null;
 const i=h.time.indexOf(day+'T'+clock(minute).slice(0,2)+':00');
 return i<0?null:Object.fromEntries(Object.entries(h).map(([k,v])=>[k,v[i]]))
}
function roadWarning(day,time){
 const h=skyFor(day,time);if(!h)return '';
 const warnings=[];
 if(h.visibility!=null&&h.visibility<1000)warnings.push('Видимость около '+Math.round(h.visibility)+' м');
 if([56,57,66,67].includes(h.weather_code)||h.temperature_2m<=2&&h.precipitation>0)warnings.push('Возможна гололедица');
 if(h.wind_speed_10m>=12)warnings.push('Сильный ветер');
 return warnings.length?`<b class="tripWarn">На время выезда · ${warnings.join(' · ')}</b>`:''
}
async function loadSky(force=false){
 const el=$('#weather');
 if(document.hidden||!el||!force&&Date.now()-skyFetched<600000)return;
 skyFetched=Date.now();
 try{
  const data=await api('/api/weather'),c=data.current;
  if(Math.abs(Date.now()-Date.parse(c.time+':00+03:00'))>3600000)throw Error();
  skyData=data;
  const name=condition(c.weather_code,c.precipitation);
  const temp=Math.round(c.temperature_2m)+'°';
  el.textContent=temp+' · '+name;
  el.setAttribute('aria-label','Погода в Волгограде · '+el.textContent);
  el.onclick=()=>{
   $('#modalTitle').textContent='Волгоград · '+c.time.slice(11);
   const detail=c.precipitation>0?' · '+c.precipitation+' мм':'';
   $('#body').innerHTML=`<div class="stack"><h2>${temp}C · ${name}${detail}</h2><div>Ощущается как ${Math.round(c.apparent_temperature)} °C · ветер ${c.wind_speed_10m.toFixed(1)} м/с</div><small>Ближайшие часы · Волгоград</small>`+
   data.hourly.time.map((t,i)=>[t,i]).filter(([t])=>t>c.time).slice(0,5).map(([t,i])=>`<div class="row"><b>${t.slice(11)}</b><span>${Math.round(data.hourly.temperature_2m[i])}° · ${condition(data.hourly.weather_code[i],data.hourly.precipitation[i])}</span></div>`).join('')+tripLink('https://open-meteo.com/','Погода · Open-Meteo')+'</div>';
   dlg.showModal()
  };
  if(tab==='trip')refreshTrip()
 }catch{
  el.textContent='Обновить погоду';el.setAttribute('aria-label','Обновить погоду');
  el.onclick=()=>loadSky(true);skyFetched-=480000
 }
}


