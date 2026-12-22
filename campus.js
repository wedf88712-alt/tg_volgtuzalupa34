"use strict";
function showCampus(seq){
 const active=()=>tab==='chat'&&seq===request;
 const call=(action,data={})=>api('/api/campus',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({auth,action,...data})});
 main.innerHTML=`<section class="campus">
 <div class="row"><h1>Общий чат</h1><button id="myCard" class="link">${icon('user')} Мой профиль</button></div>
 <div id="feed" role="log" aria-label="Сообщения"><p>Загружаю чат…</p></div>
 <small id="chatError" role="status"></small>
 <form id="composer"><input autocomplete="off" maxlength="500" placeholder="Сообщение" aria-label="Сообщение"><button class="primary" aria-label="Отправить">${icon('next',24)}</button></form></section>`;
 const feed=$('#feed'),form=$('#composer'),err=$('#chatError'),own=$('#myCard');
 const status=msg=>{err.textContent=msg};
 if(!auth){
  form.remove();own.remove();
  feed.innerHTML=blank('chat','Открой чат через Telegram','<p>Запусти бота и нажми «Mini App» в личном чате.</p><a class="btn primary" href="https://t.me/'+encodeURIComponent(catalog.botName||'sharaga34_bot')+'">Открыть бота</a>');
  return
 }
 let state,loading=false;
 function avatar(person){
  const node=document.createElement(person.photo?'canvas':'span');
  node.className='campusAvatar';node.setAttribute('aria-hidden','true');
  if(!person.photo){node.textContent=Array.from(person.name||'?')[0].toUpperCase();return node}
  node.width=node.height=56;
  const ctx=node.getContext('2d'),img=ctx.createImageData(56,56),bytes=atob(person.photo);
  for(let i=0,j=0;i<bytes.length;){for(let c=0;c<3;c++)img.data[j++]=bytes.charCodeAt(i++);img.data[j++]=255}
  ctx.putImageData(img,0,0);return node
 }
 function archive(){
  if(!state?.owner)return;
  $('#modalTitle').textContent='Удалённые сообщения';
  $('#body').innerHTML=`<small>Только для владельца · за последние 7 дней · время Волгограда</small><div class="stack" id="removedList"></div><button class="link" id="loadOlder">Загрузить ещё</button><small id="archiveError"></small>`;
  const list=$('#removedList'),more=$('#loadOlder'),warning=$('#archiveError');
  dlg.showModal();
  const stamp=t=>new Date(t*1000).toLocaleString('ru-RU',{timeZone:'Europe/Volgograd',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
  let before=null;
  more.onclick=async()=>{
   more.disabled=true;more.textContent='Загружаю…';warning.textContent='';
   try{
    const r=await call('archive',{before});
    if(!list.isConnected||!dlg.open)return;
    for(const [id,nick,tag,body,sent,deleted,byOwner] of r.rows){
     const card=document.createElement('article');
     card.className='campusText';
     card.style.cssText='border-bottom:1px solid var(--line);padding:12px 0';
     card.innerHTML=`<b dir="auto">${esc(nick)}</b> <small>#${tag.slice(-6)}</small><p dir="auto">${esc(body)}</p><small>Отправлено ${stamp(sent)}<br>Удалено ${stamp(deleted)} · ${byOwner?'владельцем':'автором'}</small>`;
     list.append(card);before=id
    }
    if(!list.childElementCount)list.innerHTML='<p>За неделю удалённых сообщений нет.</p>';
    if(!r.more)more.remove()
   }catch(ex){warning.textContent=ex.message}
   finally{more.disabled=false;more.textContent='Загрузить ещё'}
  };
  more.click()
 }

 function paint(r,down=false){
  if(!active()||r.same||state&&state.rev>r.rev)return;
  const bottom=down||!state||feed.scrollHeight-feed.clientHeight-feed.scrollTop<65;
  if(r.owner&&!$('#removedButton')){
   const btn=document.createElement('button');
   btn.className='link';btn.id='removedButton';btn.innerHTML=icon('trash',16)+' Удалённые';
   btn.style.cssText='align-self:flex-start;min-height:28px;padding:0;font-size:13px';
   btn.onclick=archive;feed.before(btn)
  }
  state=r;
  own.replaceChildren(avatar(r.people[r.mine]),'Мой профиль');
  const fragment=document.createDocumentFragment();
  for(const [mid,tag,body,ts] of r.posts){
   const mine=tag===r.mine,p=r.people[tag],article=document.createElement('article');
   const when=new Date(ts*1000).toLocaleString('ru-RU',{timeZone:'Europe/Volgograd',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
   article.className=mine?'mine':'';
   article.innerHTML=`<button class="chatAuthor"><b dir="auto">${esc(p.name)}</b>${mine?' · я':''}</button><p dir="auto">${esc(body)}</p><footer><small>${when}</small>${mine||r.owner?`<button aria-label="Удалить сообщение">${icon('trash',15)}</button>`:''}</footer>`;
   const author=article.querySelector('.chatAuthor');
   author.prepend(avatar(p));author.onclick=()=>profile(tag);
   const del=article.querySelector('footer button');
   if(del)del.onclick=()=>{
    $('#modalTitle').textContent='Удалить сообщение?';
    $('#body').innerHTML=`<p class="campusText">${esc(body)}</p><p><small>Сообщение исчезнет из чата. Владелец сможет прочитать его в течение 7 дней.</small></p><button class="primary">Удалить из чата</button><button data-do="close">Отмена</button>`;
    dlg.showModal();
    $('#body .primary').onclick=async e=>{
     e.target.disabled=true;
     try{paint(await call('delete',{mid}));dlg.close()}catch(ex){dlg.close();status(ex.message)}
    }
   };
   fragment.append(article)
  }
  if(!r.posts.length)feed.innerHTML=blank('chat','Пока тихо','<p>Начни разговор с ребятами из ВолгГТУ.</p>');
  else feed.replaceChildren(fragment);
  if(bottom)feed.scrollTop=feed.scrollHeight
 }
 function profile(tag){
  const p=state.people[tag];if(!p)return;
  const mine=tag===state.mine;
  $('#modalTitle').textContent=mine?'Мой профиль':'Профиль участника';
  $('#body').innerHTML=`<div class="campusProfile">
   <div id="portrait"></div><b dir="auto" class="campusText">${esc(p.name)}</b><small>Профиль чата · #${tag.slice(-6)}</small>
   ${mine?`<label>Уникальный ник<input id="alias" maxlength="24" autocomplete="off" value="${esc(p.name)}"></label>
   <input type="file" id="photoPick" hidden accept="image/jpeg,image/png,image/webp">
   <div class="inline"><button id="choosePhoto">Выбрать фото</button><button class="link" id="clearPhoto">Убрать</button></div>
   <small>Изменения видны и в прошлых сообщениях.</small>
   <details style="width:100%"><summary style="cursor:pointer">Приватность</summary><small>Участники видят твой ник и аватар. Только владелец бота может перейти из чата в твой профиль Telegram. После удаления сообщения его текст и ник автора доступны владельцу ещё 7 дней.</small></details>
   <button id="saveCard" class="primary">Сохранить</button>`:state.owner?'<button id="contactCard" class="primary">Открыть в Telegram</button>':''}
   <small role="status" id="cardMsg"></small></div>`;
  const portrait=$('#portrait'),msg=$('#cardMsg');
  portrait.append(avatar(p));dlg.showModal();
  if(!mine){
   if(state.owner)$('#contactCard').onclick=async e=>{
    const btn=e.currentTarget;btn.disabled=true;msg.textContent='Ищу профиль…';
    try{
     const r=await call('contact',{tag});
     if(!msg.isConnected||!dlg.open)return;
     const link=document.createElement('a');
     link.href=r.username?'https://t.me/'+r.username:'tg://user?id='+r.id;
     link.textContent=r.username?'@'+r.username:'Открыть по ID '+r.id;
     msg.replaceChildren(link);
     if(r.username&&tg?.openTelegramLink)tg.openTelegramLink(link.href);
     else{msg.append(' · Открытие по ID зависит от настроек Telegram.');link.click()}
    }catch(ex){msg.textContent=ex.message;btn.disabled=false}
   };
   return
  }
  const input=$('#alias'),file=$('#photoPick'),save=$('#saveCard'),clear=$('#clearPhoto');
  let photo=p.photo;
  function preview(){portrait.replaceChildren(avatar({name:input.value.trim(),photo}));clear.hidden=!photo}
  input.oninput=preview;preview();
  $('#choosePhoto').onclick=()=>file.click();
  clear.onclick=()=>{photo='';file.value='';preview()};
  file.onchange=async()=>{
   const f=file.files[0];if(!f)return;
   if(!['image/jpeg','image/webp','image/png'].includes(f.type)||f.size>8*1024*1024){msg.textContent='Выбери JPG, PNG или WebP до 8 МБ.';return}
   save.disabled=true;clear.disabled=true;file.disabled=true;
   const obj=URL.createObjectURL(f);
   try{
    const im=new Image();im.src=obj;await im.decode();
    const c=document.createElement('canvas');c.width=c.height=56;
    const ctx=c.getContext('2d'),w=im.naturalWidth,h=im.naturalHeight,n=Math.min(w,h);
    ctx.fillStyle='white';ctx.fillRect(0,0,56,56);
    ctx.drawImage(im,(w-n)/2,(h-n)/2,n,n,0,0,56,56);
    const bytes=ctx.getImageData(0,0,56,56).data;
    let str='';for(let i=0;i<bytes.length;i+=4)str+=String.fromCharCode(bytes[i],bytes[i+1],bytes[i+2]);
    photo=btoa(str);preview();msg.textContent=''
   }catch{msg.textContent='Не удалось прочитать фото.'}
   finally{URL.revokeObjectURL(obj);save.disabled=false;clear.disabled=false;file.disabled=false;file.value=''}
  };
  save.onclick=async()=>{
   save.disabled=true;
   try{paint(await call('profile',{name:input.value,photo}));if(msg.isConnected)dlg.close();toast('Профиль сохранён')}
   catch(ex){
    msg.textContent=ex.message;
    if(ex.message.includes('ник уже занят')){input.focus();input.select()}
   }finally{save.disabled=false}
  }
 }
 own.onclick=()=>{if(state)profile(state.mine)};
 form.onsubmit=async e=>{
  e.preventDefault();
  const field=form.querySelector('input'),btn=form.querySelector('button'),text=field.value.trim();
  if(!text||btn.disabled||!state)return;
  btn.disabled=true;
  try{paint(await call('send',{text}),true);if(field.value.trim()===text)field.value='';status('')}
  catch(ex){status(ex.message)}finally{btn.disabled=false}
 };
 async function poll(){
  if(!active()||loading)return;
  loading=true;
  if(!document.hidden&&!dlg.open){
   try{paint(await call('read',{rev:state?.rev}));if(err.dataset.offline){status('');delete err.dataset.offline}}
   catch(ex){err.dataset.offline='1';status(ex.message);if(!state)feed.textContent='Чат недоступен';if(/заново|доступ к боту/.test(ex.message))return}
  }
  loading=false;
  if(active())setTimeout(poll,err.dataset.offline?15000:4500)
 }
 poll()
}
