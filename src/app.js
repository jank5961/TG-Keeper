const $=selector=>document.querySelector(selector);
const esc=value=>String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const button=(action,label,symbol='',cl='outline')=>`<button class="${cl}" data-go="${action}">${symbol?icon(symbol):''}${label}</button>`;
const tool=(action,label,symbol)=>`<button aria-label="${label}" title="${label}" data-go="${action}" class="square">${icon(symbol)}</button>`;
const toggle=(action,title,on)=>`<button role="switch" aria-label="${title}" aria-checked="${on}" data-go="${action}" class="toggle"></button>`;
const row=(label,value)=>`<div class="row"><span>${label}</span><div>${value}</div></div>`;
const modal=$('#modal');
let toastTimer,secretTimer,idleTimer;
function toast(text,undo,undoTitle='撤销本次排序',undoMs=6000){
 if(desktop&&state.locked)return;
 const out=$('#toast');out.textContent=text;out.hidden=false;
 if(undo){
  const control=document.createElement('button');
  control.type='button';control.textContent='撤销';control.title=undoTitle;
  control.onclick=undo;out.append(control);
 }
 clearTimeout(toastTimer);
 toastTimer=setTimeout(()=>{out.hidden=true;out.replaceChildren()},undo?undoMs:3200);
}
function conceal(){state.shown='';clearTimeout(secretTimer)}
const systemTheme=matchMedia('(prefers-color-scheme: dark)');
function isDarkTheme(){
 return prefs.theme===2||(prefs.theme===0&&systemTheme.matches);
}
function oppositeTheme(){return isDarkTheme()?1:2}
function applyTheme(){
 document.documentElement.dataset.theme=['auto','light','dark'][prefs.theme];
 const target=oppositeTheme(),control=$('#theme');
 control.innerHTML=icon(target===1?'sun':'moon');
 control.title='切换到'+themeNames[target]+'模式';
 control.setAttribute('aria-label',control.title);
}
const hasDemoMessage=a=>!desktop&&a.status==='ok'&&!!a.demoMessageAt;
function messageBadge(a){
 if(hasDemoMessage(a))return '<i class="new">示例消息</i>';
 if(!desktop||!hasUnread(a))return '';
 if(a.official.hasNew)return '<i class="new">新通知</i>';
 const count=a.official.unread;
 return `<i class="new" title="上次检测时的 Telegram 官方未读通知">官方 ${count>99?'99+':esc(count)}</i>`;
}
// Keep unchanged buttons and photos mounted while background checks refresh the view.
const rowContent=new WeakMap();
// Reuse detached buttons when a filter is cleared, only for the same account object.
const accountRows=new WeakMap();
function updateAccountRow(row,a,draggable){
 const previous=rowContent.get(row);
 row.setAttribute('aria-pressed',String(a.id===state.selected));
 const badge=messageBadge(a);
 const fields=[a.name,a.zone,a.tail,a.phoneNote,a.status,a.devices.length,a.muse,badge,
  prefs.showAvatars,prefs.showAvatars&&a.photoData,draggable];
 if(previous&&fields.every((value,i)=>value===previous[i]))return;
 rowContent.set(row,fields);
 if(draggable){
  row.title='上下拖动排序，或按 Alt + ↑ / ↓';
  row.setAttribute('aria-keyshortcuts','Alt+ArrowUp Alt+ArrowDown');
 }else{
  row.removeAttribute('title');
  row.removeAttribute('aria-keyshortcuts');
 }
 row.innerHTML=`${draggable?'<span class="grip" aria-hidden="true"></span>':''}
 <span class="portrait">${avatar(a)}<i class="dot ${a.status}" title="${statuses[a.status]}" aria-label="${statuses[a.status]}"></i></span>
 <span class="names"><strong>${esc(a.name)}</strong><small>${number(a)}<span class="device-count ${single(a)?'only':''}" title="${a.status==='ok'?'登录设备数（含本机）':'设备数量待核实'}">${a.status==='ok'?(single(a)?'仅 1 台':a.devices.length+' 台'):'待核实'}</span></small>${a.phoneNote?`<small class="phone-note" title="${esc(a.phoneNote)}">${esc(a.phoneNote)}</small>`:''}</span>
 <span class="signals">${badge}${a.status!=='ok'?`<i class="signal ${a.status}">${statuses[a.status]}</i>`:''}${a.muse?'<i class="muse">Muse</i>':''}</span>`;
}
function batchSelection(){
 return stats(matched(searchInput.value))[state.filter];
}
function updateBatchButton(count=batchSelection().length){
 const control=$('#batch');
 const filtered=state.filter||state.group||searchInput.value.trim();
 const label=state.busy.length?'检测中':filtered?'检测当前 '+count+' 个':'检测全部';
 if(control.textContent!==label)control.innerHTML=icon('sync')+label;
 control.title=filtered?'仅检测当前列表中的账号，清除筛选后可检测全部':'按列表顺序逐个检测所有账号';
 control.disabled=!count||!!state.busy.length;
 control.classList.toggle('spin',!!state.busy.length);
}
function drawList(){
 const buckets=stats(matched($('#search').value)),shown=buckets[state.filter];
 updateBatchButton(shown.length);
 const filters=$('#filters'),group=$('#activeFilter');
 if(!filters.childElementCount){
  const labels=['全部','待处理','Muse'];
  if(desktop)labels[unreadFilter]='未读';
  filters.innerHTML=labels.map((x,i)=>`<button data-go="filter:${i}">${x} <small></small></button>`).join('');
 }
 if(desktop)filters.classList.toggle('dense',buckets[0].length>=100);
 buckets.forEach((items,i)=>{
  const control=filters.children[i],count=control.querySelector('small');
  control.setAttribute('aria-pressed',String(state.filter===i));
  if(count.textContent!==String(items.length))count.textContent=items.length;
  if(i===unreadFilter){
   control.classList.toggle('has-unread',items.length>0);
   control.title='当前范围有 '+items.length+' 个账号有官方未读通知，按最近检测结果统计';
   control.setAttribute('aria-label','官方未读通知，'+items.length+' 个账号');
  }
 });
 const groupLabel=state.group?'分组 · '+state.group:'';
 if(group.textContent!==groupLabel)group.innerHTML=state.group?button('group:','<span>'+esc(groupLabel)+'</span>','close','link'):'';
 // Keep refresh and close bound to the account whose notifications are on screen.
 const reader=desktop&&$('#noticeReader');
 if(!shown.includes(selected())&&reader?.dataset?.account!==String(state.selected)){
  conceal();state.selected=shown[0]?.id??-1;state.tab=0;
 }
 const list=$('#people');
 list.classList.toggle('compact',prefs.compact);
 if(!shown.length){
  list.innerHTML=desktop&&!state.count?'<div class="empty">尚未添加账号</div>':
   state.filter===unreadFilter?'<div class="empty">当前范围暂无未读通知'+button('filter:0','返回全部','','link')+'</div>':
   '<div class="empty">没有匹配的账号'+button('clear','清除筛选','','link')+'</div>';
  return;
 }
 const visible=new Set(shown.map(a=>'select:'+a.id));
 const existing=new Map();
 for(const row of Array.from(list.children)){
  if(visible.has(row.dataset.go))existing.set(row.dataset.go,row);
  else row.remove();
 }
 shown.forEach((a,i)=>{
  const key='select:'+a.id;
  let row=existing.get(key)??accountRows.get(a);
  if(!row){
   row=document.createElement('button');
   row.className='person';row.dataset.go=key;
  }
  accountRows.set(a,row);
  updateAccountRow(row,a,shown.length>1);
  if(list.children[i]!==row)list.insertBefore(row,list.children[i]||null);
 });
}
function message(a){
 if(desktop)return officialCard(a)+connectionCard(a)+deviceWarnings(a);
 const text={timeout:'网络连接超时，请检查网络或代理。上次成功连接时间已保留。',expired:'此设备的会话已失效。请重新登录，其他设备可能仍在线。',proxy:'代理连接失败，登录状态暂时无法确认。',locked:'上次检测时数据处于锁定状态，等待解锁后补检。'};
 const live=hasDemoMessage(a),visible=state.shown==='msg';
 return `<section class="notice ${a.status==='ok'?'':'warn'}">
 ${a.status==='ok'?planeArt:''}
 <div class="notice-body"><div class="line label">${icon(a.status==='ok'?'mail':'shield')}${a.status==='ok'?'官方登录消息':statuses[a.status]}</div>
 ${live?`<div class="pass"><b>${visible?'DEMO':'•••••'}</b>${button('msg',visible?'隐藏':'显示 10 秒',visible?'hide':'eye','soft')}</div>
 <small>模拟消息　·　${date(a.demoMessageAt)}</small>`:
 `<p>${text[a.status]||'暂无新登录消息'}</p>${a.status==='expired'?button('reauth','重新登录预览','','outline'):a.status==='proxy'?button('settings:1','代理设置','','outline'):''}`}</div></section>`;
}
function overview(a){
 const visible=state.shown==='mail';
 const addr=a.email?`<span class="email">${visible?esc(a.email):esc(a.email[0]+'•••@'+a.email.split('@')[1])}</span>${tool('mail',visible?'隐藏邮箱':'显示邮箱 10 秒',visible?'hide':'eye')}`:button('edit','添加邮箱','plus','link');
 if(desktop)return accountOverview(a,addr);
 return message(a)+`<div class="panels">
 <section class="panel"><h3>${icon('user')}账号资料${tool('edit','编辑资料','edit')}</h3>
 ${row('手机号备注',a.phoneNote?esc(a.phoneNote):button('edit','添加备注','plus','link'))}
 ${row('绑定邮箱',addr)}${row('分组',esc(a.group))}
 ${row('Muse 本地标记',toggle('muse','Muse 本地标记',a.muse))}
 ${button('museHelp','如何让 Muse 管理此账号？','next','link muse-help')}</section>
 <section class="panel"><h3>${icon('clock')}检查计划</h3>
 ${row('上次检测',date(a.attempt))}${row('上次成功',date(a.success))}${row('下次检查',nextCheck(a))}
 <small>${modes[prefs.mode]+(prefs.mode?'　·　每 '+prefs.days+' 天检查一次':'')}</small></section>
 </div>`;
}
function timeline(a){
 const events=a.events;
 const heading=desktop?'本机登录与检查记录':'安全通知与检查记录';
 const notice=desktop?officialCard(a):'';
 const log=desktop?'<span class="spacer"></span>'+button('accountLogs','诊断日志','clock','link'):'';
 return `${notice}<section class="panel"><h3>${heading}${log}</h3>${events.slice(0,12).map(([label,time])=>`<div class="record">${icon('shield')}<div><strong>${esc(label)}</strong><small>${time}</small></div></div>`).join('')}</section>`;
}
function drawDetail(){
 const a=selected(),view=$('#view');
 if(!a){
  view.innerHTML=desktop&&!accounts.length?welcome():state.filter===unreadFilter?
   '<div class="empty unread-empty">'+icon('mail')+'<h3>暂无官方未读通知</h3><p>仅统计最近检测到未读通知的账号。<br>可返回全部账号，重新检测当前范围。</p></div>':
   '<div class="empty">没有可显示的账号</div>';
  return;
 }
 const checking=state.busy.includes(a.id);
 view.innerHTML=`<div class="content"><div class="identity">${avatar(a)}
 <div class="identity-text"><div class="line"><h2>${esc(a.name)}</h2><span class="status ${a.status}">${statuses[a.status]}</span></div>
 <p>${number(a)}<span class="sep">·</span>${esc(a.group)}${a.muse?'<span class="sep">·</span>已标记 Muse':''}</p></div>
 <button class="primary ${checking?'spin':''}" data-go="check" ${state.busy.length?'disabled':''}>${icon('sync')}${checking?'检测中':'检测账号'}</button></div>
 <nav class="tabs">${['账号概览','登录设备','安全记录'].map((x,i)=>`<button data-go="tab:${i}" aria-pressed="${state.tab===i}">${x}${i===1?'<small>'+(a.status==='ok'?a.devices.length:'—')+'</small>':''}</button>`).join('')}</nav>
 ${!desktop&&state.tab===0?deviceWarnings(a):''}${[overview,devicePanel,timeline][state.tab](a)}</div>`;
}
function draw(){drawList();drawDetail();applyTheme()}
function resetFilter(id=-1){
 $('#search').value='';state.filter=0;state.group='';state.tab=0;state.selected=id;conceal();draw();
 $('#view').scrollTop=0;
 $('#people [aria-pressed=true]')?.scrollIntoView({block:'nearest'});
}
function runCheck(all){
 if(state.busy.length)return;
 const batch=all?batchSelection():[selected()];
 if(!batch.length)return;
 state.busy=batch.map(a=>a.id);updateBatchButton();conceal();drawDetail();
 setTimeout(()=>{
  batch.forEach(check);state.busy=[];draw();
  if(!state.locked)toast(all?`模拟检测完成，${batch.length} 个账号中有 ${stats(batch)[1].length} 个待处理`:'模拟检测完成 · '+statuses[batch[0].status]);
 },850);
}
function lock(){
 conceal();state.locked=true;modal.close();$('#toast').hidden=true;$('#desk').hidden=true;
 $('#locked').hidden=false;drawDetail();$('#locked button').focus();
}
function idle(){
 if(desktop){
  if(lockIfOverdue())return;
  idleDeadline=prefs.idle&&!state.locked?Date.now()+prefs.idle*60000:0;
 }
 clearTimeout(idleTimer);if(prefs.idle&&!state.locked)idleTimer=setTimeout(desktop?lockApp:lock,prefs.idle*60000);
}
function action(cmd){
 const [act,data]=cmd.split(':'),a=selected();
 if(desktop&&handleLocal(act,data,a))return;
 if(act==='unlock'){state.locked=false;$('#locked').hidden=true;$('#desk').hidden=false;idle();return}
 if(state.locked)return;
 if(act==='lock')return lock();
 if(act==='batch'||act==='check')return runCheck(act==='batch');
 if(act==='msg'||act==='mail'){
  const same=state.shown===act;conceal();
  if(!same){state.shown=act;secretTimer=setTimeout(()=>{conceal();drawDetail()},10000)}
  drawDetail();$('#view [data-go="'+act+'"]')?.focus({preventScroll:true});return;
 }
 conceal();
 switch(act){
 case 'clear':resetFilter();return;
 case 'select':state.selected=+data;state.tab=0;$('#desk').classList.add('open');break;
 case 'back':$('#desk').classList.remove('open');break;
 case 'theme':prefs.theme=oppositeTheme();toast('外观 · '+themeNames[prefs.theme]);break;
 case 'filter':if(data===undefined){drawDetail();return openDialog(act)}state.filter=+data;break;
 case 'tab':state.tab=+data;break;
 case 'museHelp':drawDetail();showMuseHelp(a);return;
 case 'museDevices':modal.close();state.tab=1;$('#view').scrollTop=0;break;
 case 'muse':a.muse=!a.muse;toast('已更新本地标记，未改变 Muse 的授权');break;
 case 'tag':{
  const device=a.devices.find(d=>d.id===+data);
  if(!device||device.current||a.status!=='ok')return;
  device.muse=!device.muse;
  if(device.muse)a.muse=true;
  toast(device.muse?'已标记 Muse 设备，仅供本地提醒':'已移除设备标记，账号托管记录不变');
  break;
 }
 case 'group':state.group=cmd.slice(6);modal.close();break;
 default:drawDetail();return openDialog(act,data);
 }
 if(desktop&&['select','tab','back','museDevices'].includes(act)){
  if(act==='select'){
   $('#people .person[aria-pressed=true]')?.setAttribute('aria-pressed','false');
   $('#people [data-go="select:'+state.selected+'"]')?.setAttribute('aria-pressed','true');
  }
  drawDetail();
 }else draw();
 if(['select','tab','muse','filter'].includes(act))document.querySelector('[data-go="'+cmd+'"]')?.focus({preventScroll:true});
 if(['select','tab','back'].includes(act))$('#view').scrollTop=0;
}
document.addEventListener('click',e=>{
 const btn=e.target.closest('button[data-go]');if(btn)action(btn.dataset.go);
});
const searchInput=$('#search');
function updateSearch(){
 const previous=selected(),revealed=!!state.shown;
 conceal();drawList();
 if(previous!==selected()||revealed){drawDetail();$('#view').scrollTop=0}
 $('#people [aria-pressed=true]')?.scrollIntoView({block:'nearest'});
}
searchInput.addEventListener('input',updateSearch);
document.addEventListener('keydown',e=>{
 if(modal.open||state.locked||e.defaultPrevented||e.isComposing||desktop&&running)return;
 if(e.ctrlKey&&e.key.toLowerCase()==='k'){
  e.preventDefault();$('#desk').classList.remove('open');searchInput.focus();searchInput.select();return;
 }
 const inSearch=e.target===searchInput,row=e.target.closest?.('#people .person');
 if((inSearch||row)&&!e.altKey&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey){
  if(e.key==='Escape'&&searchInput.value){
   e.preventDefault();searchInput.value='';updateSearch();searchInput.focus();return;
  }
  const arrows=['ArrowUp','ArrowDown'];
  if(inSearch?arrows.includes(e.key)||e.key==='Enter':arrows.includes(e.key)||['Home','End'].includes(e.key)){
   e.preventDefault();
   const list=$('#people');
   let target;
   if(inSearch)target=e.key==='Enter'?list.querySelector('.person[aria-pressed=true]'):
    e.key==='ArrowUp'?list.lastElementChild:list.firstElementChild;
   else target={Home:list.firstElementChild,End:list.lastElementChild,ArrowUp:row.previousElementSibling,ArrowDown:row.nextElementSibling}[e.key];
   if(target?.classList.contains('person')){
    action(target.dataset.go);
    target.scrollIntoView({block:'nearest'});
   }
   return;
  }
 }
 if(e.key==='Escape'){conceal();drawDetail();$('#desk').classList.remove('open')}
});
for(const name of ['keydown','pointerdown','pointermove','wheel'])document.addEventListener(name,idle,{passive:true});
window.addEventListener('blur',()=>{if(state.shown){conceal();drawDetail()}});
systemTheme.addEventListener('change',applyTheme);
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));
$('#logo').innerHTML=keeperMark;$('.add').innerHTML=icon('plus');
if(!desktop){draw();scheduleReminders()}
