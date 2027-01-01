let appId=null,proxy={type:'system'},ready=false,running=false,login=false,startup=null;
let phoneTimer,phoneWait,started=false,dataDir='',scheduleTimer,reportingDue=false,pausedSchedule=false;
let enhanced=false,backupDir='',helloEnabled=false,hasProfiles=false;
let trayUnavailable=false;
let wakeTime='',exitDueTimer,exitAfterCheck=false,portableMode=false,appVersion='';
let idleDeadline=0;
// Windows sleep can delay timers. Check the deadline before input resets it or a job starts.
function lockIfOverdue(){
 if(!ready||!idleDeadline||Date.now()<idleDeadline)return false;
 lockApp();
 return true;
}
const hint=s=>`<p class="hint">${s}</p>`;
const field=(label,key,type='text',value='',attr='')=>`<label>${label}<input name="${key}" type="${type}" value="${esc(value)}" autocomplete="off" ${attr}></label>`;
function selectInput(key,items,value){
 return `<select name="${key}">${items.map(([v,n])=>`<option value="${v}" ${String(v)===String(value)?'selected':''}>${n}</option>`).join('')}</select>`;
}
function welcome(){
 const start=appId?'添加 Telegram 账号':'配置应用凭据';
 return `<section class="intro"><div class="logo">${keeperMark}</div><h2>欢迎使用 TG Keeper</h2>
  <p>${appId?'已配置应用。通过手机扫码或手机号授权，即可查看本机登录状态和设备。':'先填写自己的 Telegram API ID 和 API Hash。以后添加其他账号时，可以继续使用这套配置。'}</p>
  <div class="line"><button class="primary" id="startLocal" data-go="${appId?'add':'config'}">${icon(appId?'plus':'key')}${start}</button>
  ${button('proxy','网络代理','wifi')}</div><small>仅在本机保存 · 使用当前 Windows 用户的加密保护</small></section>`;
}
function connectionCard(a){
 if(state.busy.includes(a.id)||['ok','cached','unknown'].includes(a.status))return '';
 const expired=a.status==='expired',network=['proxy','timeout'].includes(a.status);
 const tip=expired?esc(a.loginIssue||'本机登录已失效，请重新检测或登录。'):network?'请检查网络连接和代理设置。':'暂时无法核实登录状态，请稍后检测。';
 return `<div class="connection line">${icon('shield')}${tip}
  ${expired?button('add','重新登录','','link'):network?button('proxy','网络代理','','link'):''}</div>`;
}
function accountOverview(a,addr){
 const detail=(label,value)=>`<div><dt>${label}</dt><dd>${value}</dd></div>`;
 const phone=esc(number(a))+button('revealPhone',a.hasPhone?'验证查看':'补全号码',a.hasPhone?'eye':'sync','link');
 const schedule=prefs.interval?(pausedSchedule?'定期检测已暂停':'每 '+prefs.interval+' 天检测一次'):prefs.checkOnStart?'启动时检测':'手动检测';
 return message(a)+`<section class="profile-block">
  <h3>账号资料${button('edit','编辑资料','edit','link')}</h3>
  <dl class="profile-fields">
   ${detail('手机号',phone)}
   ${detail('手机号备注',a.phoneNote?esc(a.phoneNote):button('edit','添加备注','plus','link'))}
   ${detail('绑定邮箱',addr)}
   ${detail('分组',esc(a.group))}
  </dl>
  <div class="muse-row line">Muse 本地标记${toggle('muse','Muse 本地标记',a.muse)}
    ${button('museHelp','如何让 Muse 管理此账号？','','link')}</div>
 </section>
 <section class="checks-block"><h3>检查记录<small>${schedule}</small></h3>
  <dl>${detail('上次检测',date(a.attempt))}${detail('上次成功',date(a.success))}${detail('下次检查',nextCheck(a))}</dl>
 </section>`;
}
function officialCard(a){
 const info=a.status==='ok'?a.official:null;
 const checking=state.busy.includes(a.id);
 const errors={missing:'未找到官方通知对话',limited:'查询受限，请稍后再试',unavailable:'暂时无法查询'};
 const count=info?.status==='ok'?info.unread:0;
 let label=checking?'正在检测…':errors[info?.status]||'尚未检测';
 if(!checking&&info?.status==='ok')label=info.hasNew?'有新通知':count?count+' 条未读':'暂无未读';
 const recent=info?.latest?'最近一条 '+date(info.latest):'Telegram 服务账号 · 777000';
 const checked=info?.checked?'　·　检测于 '+date(info.checked):'';
 return `<section class="official panel" aria-live="polite">
  <div class="notice-logo">${icon('plane')}</div>
  <div class="notice-info"><div class="line label">Telegram 官方通知
   <span class="${(count||info?.hasNew)&&!checking?'has-count':''}">${esc(label)}</span></div>
   <small>${recent}${checked}</small></div>
  ${button('readOfficial','查看消息','next','primary')}</section>`;
}
let noticeSequence=0;
function noticeList(messages){
 const parts=[],today=new Date().toDateString();
 const yesterday=new Date();yesterday.setDate(yesterday.getDate()-1);
 let day='';
 for(const [i,m] of messages.entries()){
  const time=new Date(m.time),key=time.toDateString();
  if(key!==day){
   day=key;
   const prefix=key===today?'今天 · ':key===yesterday.toDateString()?'昨天 · ':'';
   parts.push(`<h3>${prefix}${time.getFullYear()} 年 ${time.getMonth()+1} 月 ${time.getDate()} 日</h3>`);
  }
  parts.push(`<article><div class="notice-time"><time>${two(time.getHours())}:${two(time.getMinutes())}</time>
   ${i===messages.length-1?'<span>最新</span>':''}</div><div class="notice-text" dir="auto">${esc(m.text)}</div></article>`);
 }
 return parts.join('');
}
function readOfficial(a){
 dialog('Telegram 官方通知',`<div id="noticeReader" data-account="${a.id}">
   <div class="notice-head line">${avatar(a)}<div><strong>${esc(a.name)}</strong><small>${esc(number(a))}　·　官方账号 777000</small></div>
   <button id="reloadNotices" class="outline">${icon('sync')}刷新</button></div>
   <div id="noticeFeed" tabindex="0" aria-label="官方消息，最新在底部"></div>
   <div class="notice-foot line">${icon('lock')}切换窗口后自动关闭，请勿分享登录信息。<small role="status"></small></div>
  </div>`);
 const panel=$('#noticeReader'),feed=$('#noticeFeed'),refresh=$('#reloadNotices'),summary=$('.notice-foot small');
 if(state.filter===unreadFilter)panel.dataset.position=String(batchSelection().findIndex(item=>item.id===a.id));
 async function load(){
  const request=++noticeSequence;
  panel.dataset.request=request;
  const live=()=>ready&&modal.open&&panel.isConnected&&selected()?.id===a.id&&panel.dataset.request===String(request);
  refresh.disabled=true;refresh.classList.add('spin');
  const keep=!!feed.querySelector('article');
  if(!keep)feed.innerHTML='<div class="empty spin">'+icon('sync')+'<span>正在读取官方通知…</span></div>';
  const waiting=setTimeout(()=>{
   if(live()&&!keep)feed.querySelector('span').textContent=state.busy.includes(a.id)?
    '正在检测此账号，完成后将自动读取通知。':'正在等待 Telegram 返回通知…';
  },1200);
  summary.textContent=keep?'刷新中…':'';
  modal.querySelector('.alert').textContent='';
  try{
   const result=await call('readOfficial',{id:a.id,request});
   if(!live()||result.cancelled)return;
   const rows=result.messages.reverse();
   feed.innerHTML=rows.length?noticeList(rows):'<div class="empty">'+icon('mail')+'该账号暂无官方文字通知</div>';
   feed.scrollTop=feed.scrollHeight;
   summary.textContent=rows.length?'最近 '+rows.length+' 条':'';
   if(rows.length){
    const current=selected(),original=current.official;
    let pending;
    if(hasUnread(current)&&original.top<=result.latestId){
     pending={...original,unread:0,hasNew:false};
     current.official=pending;
     drawList();
     const badge=$('.official .has-count');
     if(badge){badge.classList.remove('has-count');badge.textContent='暂无未读'}
    }
    // Finish the receipt before enabling refresh. Closing the reader may cancel
    // a pending fetch, but should not cancel a receipt for already displayed rows.
    panel.dataset.displayed=String(request);
    await call('seenOfficial',{id:a.id,request}).then(saved=>{
     if(saved.skipped)throw new Error();
     if(pending&&current.official===pending&&saved.summary){
      current.official=saved.summary;
      if(hasUnread(current))draw();
     }
    }).catch(()=>{
     if(!ready||!accounts.includes(current))return;
     if(pending&&current.official===pending){current.official=original;draw()}
     const message='已显示消息，但未能保存本机已读状态。';
     if(panel.isConnected)fail(message);else toast(message);
    });
   }
  }catch(e){
   if(!live())return;
   summary.textContent='';
   if(keep)fail(e.message);
   else feed.innerHTML='<div class="empty">'+icon('wifi')+esc(e.message||'未能读取通知，请刷新重试。')+'</div>';
  }finally{
   clearTimeout(waiting);
   if(live()){delete panel.dataset.request;refresh.classList.remove('spin');refresh.disabled=false}
  }
 }
 refresh.onclick=load;
 load();
}
function closeNoticeReader(){
 const panel=$('#noticeReader');
 if(!panel?.hasAttribute('data-account'))return;
 const request=Number(panel.dataset.request);
 panel.replaceChildren();
 delete panel.dataset.request;
 delete panel.dataset.account;
 if(request&&ready&&panel.dataset.displayed!==String(request))call('closeOfficial',{request}).catch(()=>{});
 if(ready){
  const visible=batchSelection();
  if(!visible.includes(selected())){
   const position=Number(panel.dataset.position)||0;
   state.selected=visible[position]?.id??visible[0]?.id??-1;
   state.tab=0;
   conceal();draw();
   $('#view').scrollTop=0;
   $('#people .person[aria-pressed=true]')?.scrollIntoView({block:'nearest'});
  }
 }
}
// Rebuild the parent from current data. Never keep a hidden form or password.
let parentPanel=null;
function leavePanel(){
 if(parentPanel)return parentPanel();
 modal.close();
}
function dialog(title,body,foot='',parent=null){
 if(state.locked)return;
 parentPanel=parent;
 modal.innerHTML=`<header><h2 id="dialogTitle">${title}</h2>${tool('close','关闭','close')}</header>
 <div class="inside">${body}<p role="alert" class="alert"></p></div>${foot?'<footer>'+foot+'</footer>':''}`;
 if(!modal.open)modal.showModal();
}
function fail(text){
 if(state.locked)return;
 if(modal.open)modal.querySelector('.alert').textContent=text;
 else toast(text);
}
function formatAccount(a){
 a.events=a.events.map(([label,t])=>[label,date(t)]);
 return a;
}
function loadView(data){
 portableMode=data.portable===true;
 appVersion=data.appVersion||'';
 $('.toolbar h1').textContent=portableMode?'账号管理 · 便携':'账号管理';
 wakeTime=data.wakeTime||'';
 if(data.trayUnavailable!==undefined)trayUnavailable=data.trayUnavailable;
 appId=data.appId;proxy=data.proxy;Object.assign(prefs,data.prefs);
 extensions=data.plugins||[];dataDir=data.dataDir||'';
 enhanced=!!data.enhanced;backupDir=data.backupDir||'';
 helloEnabled=data.windowsHello===true;
 backupStatus=data.backupStatus||{};
 if(data.groups)groups.splice(0,groups.length,...data.groups);
 accounts.length=0;
 hasProfiles=data.hasProfiles??!!data.accounts.length;
 for(const a of data.accounts){
  if(a.status==='signedOut')continue;
  accounts.push(formatAccount(a));
 }
 state.count=accounts.length;
 draw();scheduleReminders();queueBackup();
}
function applyUpdates(updates){
 if(!updates.length)return;
 const previous=selected();
 const byId=new Map(updates.map(a=>[a.id,a]));
 for(let i=0;i<accounts.length;i++){
  const old=accounts[i],next=byId.get(old.id);
  if(!next)continue;
  // Checks may finish while a drag is being saved. They never change display order.
  next.listPosition=old.listPosition;
  accounts[i]=formatAccount(next);
 }
 drawList();
 if(selected()!==previous){
  if(selected()?.id!==previous?.id)$('#view').scrollTop=0;
  drawDetail();
 }
 scheduleReminders();
}
async function call(cmd,params={},beforeView){
 const answer=await window.pywebview.api.request(capability,cmd,params);
 if(answer.error)throw new Error(answer.error);
 if(answer.view&&ready){beforeView?.();loadView(answer.view)}
 else if(answer.updates&&ready)applyUpdates(answer.updates);
 return answer;
}
async function task(fn){
 if(running)return;
 running=true;
 $('#desk').inert=true;
 try{await fn()}catch(e){fail(e.message||'操作失败，请重试。')}
 finally{running=false;$('#desk').inert=false}
}
function form(title,content,submit,save,parent=null){
 dialog(title,`<form id="localForm" autocomplete="off">${content}</form>`,
   button('close','取消')+`<button class="primary" form="localForm">${submit}</button>`,parent);
 const el=$('#localForm');
 el.onsubmit=e=>{
  e.preventDefault();
  if(running)return;
  const fields=Object.fromEntries(new FormData(el));
  for(const input of el.querySelectorAll('input[type=password]'))input.value='';
  task(async()=>{
   const submitButton=modal.querySelector('[form=localForm]');
   submitButton.disabled=true;submitButton.textContent='处理中…';
   try{await save(fields)}finally{submitButton.disabled=false;submitButton.textContent=submit}
  });
 };
 el.querySelector('input,select')?.focus();
}
function config(){
 const parent=$('#settingsGrid')?openSettings:null;
 if(hasProfiles){
  dialog('应用凭据',row('API ID',String(appId))+row('API Hash','已加密保存')+hint('为避免影响已有会话，当前不允许替换凭据。'),'',parent);return;
 }
 form('配置应用凭据',field('API ID','id','text',appId||'','required inputmode="numeric" maxlength="10"')+
  field('API Hash','hash','password','','required maxlength="32"')+
  hint('请使用你在 my.telegram.org 申请的应用。凭据在本机加密保存，无需发给他人。'),'保存',async fields=>{
   await call('config',fields);leavePanel();toast('已保存应用凭据，可以添加账号。');
  },parent);
}
function network(){
 const kinds=[['system','跟随 Windows 静态代理'],['socks5','手动 SOCKS5'],['http','手动 HTTP']];
 form('网络代理','<label>代理方式'+selectInput('type',kinds,proxy.type)+'</label><div id="address">'+
 field('主机','host','text',proxy.host||'127.0.0.1')+field('端口','port','number',proxy.port||7890,'min="1" max="65535"')+'</div>'+
 hint('系统模式读取 Windows 静态代理。仅配置 PAC 或使用特殊代理时，请手动指定本地代理。'),'保存',async fields=>{
  await call('proxy',fields);leavePanel();toast('后续连接将使用新代理。');
 },$('#settingsGrid')?openSettings:null);
 const kind=$('[name=type]');
 kind.onchange=()=>$('#address').hidden=kind.value==='system';kind.onchange();
}
async function helloSettings(){
 const {status}=await call('helloStatus');
 if(!ready)return;
 const reasons={absent:'此设备未提供可用的验证方式。',notConfigured:'请先在 Windows 设置 → 账户 → 登录选项中配置 Windows Hello。',
  disabled:'系统策略已禁用此功能。',busy:'验证设备正忙，请稍后再试。'};
 const purpose=enhanced?'账号库已加强加密，启动和锁定后需要应用密码解密。Windows Hello 可用于解锁后查看完整手机号。':
  '可用于启动解锁、锁定后解锁和查看完整手机号。修改密码、迁移和恢复数据仍需应用密码。';
 const statusText=status==='available'?'系统支持 Windows Hello':(reasons[status]||'当前无法使用 Windows Hello，请使用应用密码。');
 const intro=advisory('hello',statusText,'由 Windows 验证人脸、指纹或 PIN。TG Keeper 不接收这些信息。')+
  hint(purpose)+hint('仅在个人 Windows 账户上开启。能通过此账户系统验证的人也能使用这些功能。');
 if(!helloEnabled&&status!=='available'){
  dialog('Windows Hello',intro,button('settings','返回设置')+button('helloSettings','重新检查','sync','primary'),openSettings);return;
 }
 const enabled=!helloEnabled;
 form('Windows Hello',intro+field('当前应用密码','password','password','','required maxlength="128"'),
  enabled?'验证并开启':'关闭 Windows Hello',async v=>{
   await call('helloSet',{enabled,password:v.password});
   if(ready){leavePanel();toast(enabled?'已开启 Windows Hello':'已关闭 Windows Hello')}
  },openSettings);
}
function changePassword(){
 const password=(label,key)=>field(label,key,'password','','required maxlength="128"');
 form('修改应用密码',
  hint('用于启动解锁、手动锁定后解锁及查看手机号。至少 8 个字符，忘记后无法在软件内重置。')+
  password('当前应用密码','current')+
  password('新应用密码','new')+password('再次输入','confirm'),'保存密码',async v=>{
   if(v.new!==v.confirm)throw new Error('两次输入的密码不一致。');
   await call('changePassword',{current:v.current,new:v.new});
   leavePanel();toast('应用密码已更新');
  },openSettings);
}
function hideNumber(){
 const output=$('#fullPhone');
 if(!output)return;
 output.textContent='';
 clearTimeout(phoneTimer);
 modal.close();
}
function cancelPhoneWait(){
 const wait=phoneWait;
 if(!wait)return;
 phoneWait=null;
 clearTimeout(wait.timer);
 call('cancelPhone',{ticket:wait.ticket}).catch(()=>{});
}
function phoneForeground(){
 return !document.hidden&&document.hasFocus();
}
function showPhoneResult(a,result){
 if(!ready||!modal.open||state.locked||selected()?.id!==a.id)return;
 if(!phoneForeground()){modal.close();return}
 dialog('手机号',hint(esc(a.name)+' · 上次获取于 '+date(result.seen))+
  '<div id="fullPhone" dir="ltr"></div>'+hint('15 秒后自动隐藏。若已换绑，请先重新检测账号。'),
  button('close','立即隐藏','hide','primary'));
 $('#fullPhone').textContent=result.number;
 phoneTimer=setTimeout(hideNumber,15000);
}
function waitForHelloReturn(a,{ticket,validMs}){
 dialog('验证通过','<p id="phoneWait" role="status">请在 10 秒内回到 TG Keeper，窗口恢复焦点后将自动显示号码。</p>',
  button('close','取消'));
 const marker=$('#phoneWait');
 const wait=phoneWait={ticket,until:Date.now()+validMs,stableSince:0};
 function current(){
  return phoneWait===wait&&ready&&!state.locked&&modal.open&&marker.isConnected&&selected()?.id===a.id;
 }
 async function check(){
  if(!current()){
   if(phoneWait===wait)cancelPhoneWait();
   return;
  }
  if(Date.now()>=wait.until){
   cancelPhoneWait();revealPhone(a);fail('已超过等待时间，请重新验证。');return;
  }
  // Hello can release and reacquire focus briefly as its system window closes.
  if(!phoneForeground())wait.stableSince=0;
  else if(!wait.stableSince)wait.stableSince=Date.now();
  else if(Date.now()-wait.stableSince>=180){
   try{
    const result=await call('displayPhone',{id:a.id,ticket});
    if(!current())return;
    phoneWait=null;
    if(!wait.stableSince||!phoneForeground()||Date.now()>=wait.until){modal.close();return}
    showPhoneResult(a,result);
   }catch(e){
    if(current()){cancelPhoneWait();revealPhone(a);fail(e.message)}
   }
   return;
  }
  wait.timer=setTimeout(check,75);
 }
 check();
}
function phoneBlur(){
 if(phoneWait)phoneWait.stableSince=0;
 hideNumber();
 if($('#noticeReader')){closeNoticeReader();modal.close()}
}
window.addEventListener('blur',phoneBlur);
window.addEventListener('pagehide',()=>{cancelPhoneWait();hideNumber()});
document.addEventListener('visibilitychange',()=>{if(document.hidden)phoneBlur()});
function revealPhone(a){
 if(!a.hasPhone){
  dialog('补全手机号',hint('本机只记录了号码尾号。请在账号仍然登录时检测一次，完整号码会保存在本机加密账号库。若登录已失效，无法从尾号还原号码。'),
   button('close','关闭')+(state.busy.length||a.status==='expired'?'':button('syncPhone','检测此账号','sync','primary')));
  return;
 }
 async function showVerifiedPhone(useHello,password){
   const original=$('#localForm');
   const result=await call(useHello?'helloPhone':'revealPhone',{id:a.id,password});
   if(!original.isConnected||!modal.open||state.locked||selected()?.id!==a.id)return;
   if(useHello)waitForHelloReturn(a,result);
   else showPhoneResult(a,result);
 }
 form('验证查看手机号',hint(esc(a.name)+' · '+esc(number(a))+'。验证后显示 15 秒，切换窗口会立即隐藏。')+
  field('应用密码','password','password','','required maxlength="128"'),'验证并查看',v=>showVerifiedPhone(false,v.password));
 if(helloEnabled){
  const el=$('#localForm');
  el.insertAdjacentHTML('afterbegin','<button class="hello-alt outline" type="button">'+icon('hello')+'使用 Windows Hello</button>');
  el.querySelector('.hello-alt').onclick=()=>task(async()=>{
   el.reset();await showVerifiedPhone(true);
  });
 }
}
function storagePanel(message=''){
 dialog('数据存储与安全',
  (message?advisory('check','已更新',esc(message),'ready'):'')+
  '<div class="storage-path"><h3>'+icon('box')+'账号库</h3><p class="localPath" id="activeVault">'+esc(dataDir)+'\\accounts.vault</p>'+
  (portableMode?hint('便携账号库固定在程序目录的 local-data 中，仅限原电脑的 Windows 用户使用。换电脑请先导出迁移资料。'):
   button('storagePick','更改目录并迁移','next','outline'))+'</div>'+
  '<div class="storage-path"><h3>'+icon('lock')+'账号库加密</h3>'+
  (enhanced?hint('已开启加强加密。读取账号库需要原 Windows 用户和应用密码。请妥善保管密码。'):
   hint('当前使用 Windows DPAPI 加密。应用密码用于界面验证，同一 Windows 用户下的其他程序仍可能访问数据。')+
   button('storageEnhance','开启加强加密','shield','outline'))+'</div>'+
  '<div class="storage-path"><h3>'+icon('clock')+'资料备份</h3><p class="localPath">'+esc(backupDir)+'</p>'+
  hint('资料备份单独使用 Windows DPAPI 保护，不包含登录会话。更换电脑不能直接使用本机账号库。')+'</div>',
  button('settings','返回设置'),openSettings);
}
function enhanceStorage(){
 form('开启加强加密',advisory('lock','忘记应用密码将无法解密','请保留其他可信登录方式。开启后，旧版程序将无法打开此账号库。','caution')+
  hint('使用当前应用密码和 Windows 用户共同保护账号库。不会修改以前的副本或资料备份。解锁运行期间仍须防范恶意程序。')+
  (helloEnabled?hint('开启后每次解锁都需要输入应用密码，Windows Hello 仅用于查看手机号。'):'')+
  field('当前应用密码','password','password','','required maxlength="128"'),'确认开启',async v=>{
   await call('storageEnhance',{password:v.password});
   if(ready)storagePanel('已重新加密并验证账号库。');
  },storagePanel);
}
async function pickStorage(){
 const {cancelled,token,plan}=await call('storagePick');
 if(cancelled||!ready)return;
 form('确认迁移数据',
  '<small>当前目录</small><p class="localPath">'+esc(dataDir)+'</p><small>新建目录</small><p class="localPath">'+esc(plan.path)+'</p>'+
  hint('迁移加密账号库和 '+plan.backups+' 份默认资料备份，共 '+Math.ceil(plan.size/1024)+' KB。'+
   (plan.customBackup?'自选备份目录保持原位置。':'')+'校验成功后立即切换。原默认目录保留加密的位置记录。')+
  hint('请使用自己的本机磁盘，避免共享文件夹和云同步目录。移动后请勿手动改名。')+
  field('应用密码','password','password','','required maxlength="128"')+
  '<label class="addon-account"><input type="checkbox" name="removeOriginal">校验成功后移除原账号库及已复制的备份</label>'+
  hint('不勾选会保留旧加密副本，后续更改密码不会更新旧副本。'),'确认迁移',async v=>{
   const removeOriginal=v.removeOriginal==='on';
   const result=await call('storageMove',{token,password:v.password,removeOriginal});
   if(ready)storagePanel('已切换到新目录。'+(result.remaining?'仍有 '+result.remaining+' 个旧文件未删除。':
    removeOriginal?'已移除原账号库及已复制的备份。':'旧加密副本已保留。'));
  },storagePanel);
}
async function diagnosticPanel({account='',errorsOnly=false,errorCode='',fromSettings=true}={}){
 const {entries,limit}=await call('diagnostics');
 if(!ready||state.locked)return;
 const labels=new Map(orderedAccounts().map(a=>[String(a.id),a.name+' · '+a.tail]));
 for(const entry of entries){
  if(entry.id!=null&&!labels.has(String(entry.id)))labels.set(String(entry.id),'已退出账号 #'+(entry.id+1));
 }
 const options=Array.from(labels,([id,label])=>`<option value="${id}">${esc(label)}</option>`).join('');
 dialog('诊断日志',`<div id="logPanel">
  <div class="line log-filter">
   <select id="logAccount" aria-label="按账号筛选"><option value="">全部记录</option>${options}</select>
   <label><input type="checkbox" id="logErrors">只看异常</label>
   <button class="outline" id="refreshLogs">${icon('sync')}刷新</button>
  </div>
  <select id="logCode" aria-label="按错误类型筛选" hidden></select>
  <div id="logEntries"></div>
  <small id="logSummary" role="status"></small>
 </div>`,(fromSettings?'<button class="danger" id="clearDiagnostics">清空全部日志</button><span class="spacer"></span>':'')+
  button('close',fromSettings?'返回设置':'关闭','','primary'),fromSettings?openSettings:null);
 const select=$('#logAccount'),errors=$('#logErrors'),list=$('#logEntries');
 select.value=labels.has(account)?account:'';
 errors.checked=errorsOnly;
 const codes=$('#logCode');
 const filters=()=>({account:select.value,errorsOnly:errors.checked,errorCode:codes.value,fromSettings});
 function updateCodes(preferred){
  const types=new Map();
  let total=0;
  for(const e of entries){
   if(e.code==='OK'||select.value&&String(e.id)!==select.value)continue;
   if(!types.has(e.code))types.set(e.code,{count:0,detail:e.detail});
   types.get(e.code).count++;total++;
  }
  codes.hidden=!errors.checked||!total;
  codes.replaceChildren(new Option('全部异常类型（'+total+' 条）',''));
  for(const [code,info] of types)codes.add(new Option(info.detail+' · '+code+'（'+info.count+' 条）',code));
  if(errors.checked&&types.has(preferred))codes.value=preferred;
  render();
 }
 function render(){
  const shown=entries.filter(e=>(!select.value||String(e.id)===select.value)&&(!errors.checked||e.code!=='OK')&&
    (!codes.value||e.code===codes.value));
  list.innerHTML=shown.map(e=>{
   const stamp=new Date(e.time);
   const time=stamp.getFullYear()+'-'+two(stamp.getMonth()+1)+'-'+two(stamp.getDate())+' '+two(stamp.getHours())+':'+two(stamp.getMinutes())+':'+two(stamp.getSeconds());
   const who=e.count?e.count+' 个账号':labels.get(String(e.id));
   return `<article><div class="line"><strong>${esc(e.operation)}</strong><span>${esc(who||'')}</span><small>${time}</small></div>
    <div class="${e.code==='OK'?'log-ok':'log-error'}">${esc(e.detail)}${e.code==='OK'?'':' <code>'+esc(e.code)+'</code>'}</div></article>`;
  }).join('')||'<div class="empty">'+(entries.length?'没有符合条件的记录':'暂无日志，检测账号后可在这里查看结果。')+'</div>';
  list.scrollTop=0;
  $('#logSummary').textContent='显示 '+shown.length+' 条 · 本机加密保存最近 '+limit+' 条，不记录消息正文、密码或验证码。';
 }
 select.onchange=errors.onchange=()=>updateCodes(codes.value);
 codes.onchange=render;
 $('#refreshLogs').onclick=()=>task(()=>diagnosticPanel(filters()));
 if(fromSettings){
  $('#clearDiagnostics').disabled=!entries.length;
  $('#clearDiagnostics').onclick=()=>{
   const back=()=>diagnosticPanel(filters());
   dialog('清空全部诊断日志？',hint('将清空所有账号的诊断日志，包括筛选外的记录。此操作无法撤销，账号和检查记录会保留。'),
    button('close','取消')+'<button id="confirmClearLogs" class="danger">确认清空</button>',back);
   $('#confirmClearLogs').onclick=()=>task(async()=>{
    await call('clearDiagnostics',{confirmed:true});
    await back();
   });
  };
 }
 updateCodes(errorCode);
}
async function startupPanel(){
 const {mode,path}=await call('startupStatus');
 if(!ready||state.locked)return;
 const location='<div class="settings-path"><small>当前 Windows 用户的启动快捷方式</small><p class="localPath">'+esc(path)+'</p></div>';
 if(mode==='conflict'){
  dialog('随 Windows 启动',advisory('shield','已有同名文件','无法确认它属于当前这份 TG Keeper。为保留原文件，已暂停修改。','caution')+
   location,button('close','返回设置'),openSettings);
  return;
 }
 const choices=[
  ['off','不自动启动','需要时手动打开 TG Keeper。'],
  ['window','显示解锁窗口','登录 Windows 后打开主窗口，等待本人解锁。'],
  ['tray','锁定并进入托盘','登录 Windows 后显示托盘图标，双击图标打开解锁窗口。']
 ];
 const options=choices.map(([value,title,description])=>`<label class="startup-choice">
  <input type="radio" name="startupMode" value="${value}" ${mode===value?'checked':''}>
  <span><strong>${title}</strong><small>${description}</small></span></label>`).join('');
 dialog('随 Windows 启动','<div id="startupModes" role="radiogroup" aria-label="登录后的启动方式">'+options+'</div>'+
  (portableMode?hint('此快捷方式只启动便携模式。移动程序目录前请先关闭自动启动。'):'')+
  hint('解锁前不会连接 Telegram、检测账号或备份。关闭窗口后的行为由「关闭窗口后留在托盘」单独控制。')+location,
  button('close','取消')+'<button id="applyStartup" class="primary" disabled>保存更改</button>',openSettings);
 const modes=$('#startupModes'),save=$('#applyStartup');
 const selection=()=>modes.querySelector('input:checked').value;
 modes.onchange=()=>{
  const next=selection();
  save.disabled=mode===next;
  save.textContent=save.disabled?'保存更改':next==='off'?'确认关闭自动启动':mode==='off'?'确认开启自动启动':'保存更改';
 };
 save.onclick=()=>task(async()=>{
  const next=selection();
  if(next===mode)return;
  modes.inert=true;save.disabled=true;
  try{
   await call('startupSet',{mode:next,expected:mode,confirmed:true});
   if(!ready)return;
   openSettings();
   $('#startupSaved').textContent=next==='off'?'已关闭随 Windows 启动。':next==='tray'?'下次登录 Windows 时将锁定并进入托盘。':'下次登录 Windows 时将显示解锁窗口。';
  }finally{modes.inert=false;save.disabled=false}
 });
}
async function wakePanel(){
 const {current,saved,due}=await call('wakeStatus');
 if(!ready||state.locked)return;
 const title='退出后定时唤起';
 if(current==='conflict'){
  dialog(title,advisory('shield','Windows 中有同名任务','任务与当前程序不匹配，已保留原任务。','caution'),
   button('close','返回设置'),openSettings);
  return;
 }
 const active=current&&current!=='disabled';
 const time=active?current:saved||'09:00';
 const note=current==='disabled'?'Windows 已禁用此任务，重新开启需要确认。':
  saved!==current?'本地设置与 Windows 任务不一致，请核对后保存。':'';
 const next=!prefs.interval?'请先返回设置选择定期检测间隔。':!due?'暂无可检测的账号':
  due<=Date.now()?'已有账号到期':'最早到期 · '+new Date(due).toLocaleString();
 dialog(title,`<div id="wakePanel">
  <label class="startup-choice"><input type="checkbox" id="wakeEnabled" ${active?'checked':''}>
  <span><strong>使用 Windows 任务计划程序</strong><small>仅在当前用户已登录时运行，不唤醒休眠中的电脑。</small></span></label>
  ${row('每天核对到期时间','<input type="time" required id="wakeClock" aria-label="每日核对时间" value="'+esc(time)+'">')}
  ${hint(esc(next))}
  ${portableMode?hint('此任务只启动便携模式。移动程序目录前请先关闭定时唤起。'):''}
  ${note?advisory('shield','请核对启动任务',note,'caution'):''}
  ${advisory('clock','有账号到期才显示解锁窗口','解锁后只检测到期账号。完成 10 秒后退出，操作窗口即可取消退出。')}
  ${hint('开启后将创建当前用户的 TG Keeper 到期检测任务，错过时由 Windows 安排补检。关闭会移除此任务。')}
 </div>`,button('close','取消')+'<button id="saveWake" class="primary">保存</button>',openSettings);
 const enabled=$('#wakeEnabled'),clock=$('#wakeClock'),save=$('#saveWake');
 const value=()=>enabled.checked?clock.value:'';
 function refresh(){
  clock.disabled=!enabled.checked;
  save.disabled=enabled.checked&&(!prefs.interval||!clock.validity.valid)||value()===current&&current===saved;
  save.textContent=enabled.checked?active?'保存时间':'确认开启':'确认关闭';
 }
 enabled.onchange=clock.oninput=refresh;
 refresh();
 save.onclick=()=>task(async()=>{
  if(save.disabled)return;
  const time=value();
  save.disabled=true;
  try{
   await call('wakeSet',{time,expected:current,confirmed:true});
   if(ready)openSettings();
  }finally{save.disabled=false}
 });
}
let updateNotice='',updateGeneration=0;
function showUpdateNotice(label){
 updateNotice=label;
 const badge=$('#updateBadge');
 badge.hidden=!label;
 badge.title=label?'可更新到'+label:'';
 const link=$('#settingsGrid [data-go=updates] .version-label');
 if(link)link.textContent=label||appVersion||'查看版本';
 const tip=$('#availableUpdate');
 if(tip){
  tip.hidden=!label;
  tip.textContent=label?'发现'+label+'，点击「检查更新」查看详情。':'';
 }
}
async function checkStartupUpdate(){
 const generation=++updateGeneration;
 try{
  const reply=await call('updateStartup');
  if(generation!==updateGeneration||!ready||!prefs.checkUpdatesOnStart||!reply.available)return;
  showUpdateNotice((reply.prerelease?'测试版 ':'正式版 ')+reply.available);
 }catch{/* Manual checks show errors. Background checks never interrupt startup. */}
}
async function updatePanel(){
 const build=await call('updateInfo');
 if(!ready)return;
 const source=build.repository,local=build.localUpdates;
 const preview=source&&!local;
 const automatic=source&&local;
 const initial=preview?'手动检查 '+esc(source)+' 的正式版和测试版。此版本仅比较版本号，请在 GitHub 发布页下载。':
  source?'手动检查 '+esc(source)+' 的'+(build.prerelease?'正式版和测试版':'正式版')+'。验证签名后，下载和安装都需要你确认。':
  local?'选择包含签名清单和更新包的本地文件夹。校验时不会连接 GitHub。':
  '此版本尚未配置发布公钥，暂不支持更新。当前不会连接 GitHub。';
 const current='<h3>本版变化</h3><ul>'+build.notes.map(text=>'<li>'+esc(text)+'</li>').join('')+'</ul>';
 dialog('版本与更新',
  '<section id="updatePanel"><div class="build-info">'+keeperMark+'<div><strong>TG Keeper '+esc(build.version)+'</strong>'+
  '<small>Windows · '+(portableMode?'便携模式':'常规模式')+(build.prerelease?' · 测试版':'')+'</small></div>'+
  (source?'<button id="openRelease" class="link">GitHub 发布页</button>':'')+'</div>'+
  '<div id="releaseNotes">'+current+'</div>'+
  (automatic?'<div class="auto-updates">'+row('启动时检查软件更新',
    '<button class="toggle" id="autoUpdateCheck" role="switch" aria-label="启动时检查软件更新" aria-checked="'+!!prefs.checkUpdatesOnStart+'"></button>')+
    hint('下次启动首次解锁后查询 GitHub，仅提醒，不自动下载。定时唤起时跳过。')+
    '<div role="status" id="availableUpdate" hidden></div></div>':'')+
  '<div id="updateStatus" role="status">'+hint(initial)+'</div></section>',
  button('close','返回设置')+(source||local?'<button id="undoUpdate" class="outline" hidden>撤销本次更新</button>'+
   '<button id="localRelease" class="'+(source?'outline':'primary')+'" '+(local?'':'hidden')+'>选择本地更新</button>'+
   '<button class="primary" id="checkRelease" '+(source?'':'hidden')+'>检查更新</button>':''),
  ()=>{if(source||local)call('updateCancel').catch(()=>{});openSettings()});
 if(!source&&!local)return;
 const panel=$('#updatePanel'),notes=$('#releaseNotes'),status=$('#updateStatus'),action=$('#checkRelease');
 const choose=$('#localRelease'),openRelease=$('#openRelease');
 if(automatic){
  showUpdateNotice(updateNotice);
  const toggleCheck=$('#autoUpdateCheck');
  toggleCheck.onclick=async()=>{
   if(toggleCheck.disabled)return;
   toggleCheck.disabled=true;
   modal.querySelector('.alert').textContent='';
   try{
    await call('prefs',{checkUpdatesOnStart:!prefs.checkUpdatesOnStart});
    if(!prefs.checkUpdatesOnStart){updateGeneration++;showUpdateNotice('')}
    toggleCheck.setAttribute('aria-checked',String(!!prefs.checkUpdatesOnStart));
   }catch(e){if(panel.isConnected)fail(e.message)}
   finally{toggleCheck.disabled=false}
  };
 }
 if(openRelease)openRelease.onclick=async()=>{
  if(openRelease.disabled)return;
  openRelease.disabled=true;
  modal.querySelector('.alert').textContent='';
  try{await call('updateOpen',{confirmed:true})}
  catch(e){if(panel.isConnected)fail(e.message)}
  finally{openRelease.disabled=false}
 };
 let offer=null,installToken=null,pending=false;
 function controls(){
  choose.hidden=!local||pending||!!offer||!!installToken;
  action.hidden=pending||(!source&&!installToken);
  action.textContent=installToken?(portableMode?'确认安装便携版':'退出并打开安装向导'):offer?'选择目录并下载':'检查更新';
 }
 function releaseNotes(release){
  notes.innerHTML='<h3>'+(release.prerelease?'新测试版 ':'新版本 ')+esc(release.version)+'</h3><div class="release-copy">'+esc(release.notes)+'</div>';
 }
 function showPending(result){
  showUpdateNotice('');
  pending=true;
  controls();
  notes.innerHTML=current;
  const undo=$('#undoUpdate');
  status.innerHTML=advisory('check','新版 '+esc(result.pendingVersion)+' 自检通过',
   '完全退出后，从原便携入口重新打开即可使用新版。退出前可撤销本次更新。','ready');
  undo.hidden=false;
  let confirming=false;
  undo.onclick=async()=>{
   if(undo.disabled)return;
   if(!confirming){
    confirming=true;
    undo.textContent='确认撤销';
    status.textContent='将恢复更新前的启动记录，保留下载包、新版程序和账号资料。返回设置可取消操作。';
    return;
   }
   undo.disabled=true;
   modal.querySelector('.alert').textContent='';
   try{
    const reply=await call('updateUndo',{confirmed:true,token:result.undoToken});
    if(!panel.isConnected||!reply.undone)return;
    status.innerHTML=advisory('check','已撤销本次更新','已恢复原启动记录。账号资料保持不变。','ready');
    undo.hidden=true;
    pending=false;
    controls();
   }catch(e){
    if(panel.isConnected)fail(e.message);
   }finally{undo.disabled=false}
  };
 }
 if(build.pendingVersion)showPending(build);
 choose.onclick=async()=>{
  if(choose.disabled||choose.hidden)return;
  updateGeneration++;
  choose.disabled=action.disabled=true;
  modal.querySelector('.alert').textContent='';
  notes.innerHTML=current;
  status.textContent='请选择包含签名清单和更新包的文件夹。正在等待选择或校验文件…';
  try{
   const result=await call('updateLocal');
   if(!panel.isConnected)return;
   if(result.cancelled){status.innerHTML=hint(initial);return}
   if(!result.newer){
    status.innerHTML=advisory('check','无需更新','所选版本 '+esc(result.version)+' 未高于当前版本。','ready');
    return;
   }
   releaseNotes(result);
   installToken=result.installToken||null;
   const detail=installToken?(portableMode?'确认后解压并自检，下次启动生效。':'确认后退出应用并打开 Windows 安装向导。'):
    '源码版仅校验文件，无法直接安装。';
   status.innerHTML=advisory('shield','本地签名和文件已验证',
    esc(result.name)+' · '+(result.size/1048576).toFixed(1)+' MB<br>'+detail,'ready');
  }catch(e){
   if(panel.isConnected){status.textContent='';fail(e.message)}
  }finally{
   choose.disabled=action.disabled=false;
   controls();
  }
 };
 action.onclick=async()=>{
  if(action.disabled||action.hidden)return;
  choose.disabled=action.disabled=true;
  modal.querySelector('.alert').textContent='';
  if(openRelease)openRelease.disabled=true;
  status.textContent=installToken?'正在复核更新包，请稍候…':offer?'请选择保存目录。下载后将校验文件，关闭此页可取消。':
   preview?'正在查询 GitHub 发布记录…':'正在检查版本并验证发布签名…';
  try{
   if(installToken){
    const token=installToken;
    installToken=null;
    const result=await call('updateInstall',{confirmed:true,token});
    if(!panel.isConnected)return;
    if(result.staged){
     showPending(result);
    }else if(result.exitForInstall){
     status.textContent='安装向导已打开，TG Keeper 正在退出。';
     pending=true;
    }
   }else if(offer){
    const result=await call('updateDownload',{token:offer.token,confirmed:true});
    if(!panel.isConnected)return;
    if(result.cancelled){status.textContent='已取消选择，可重新选择保存目录。';return}
    installToken=result.installToken||null;
    const detail=installToken?(portableMode?'确认后在独立目录解压、自检。通过后下次启动使用新版，保留原账号库。':
     '确认后退出 TG Keeper 并打开 Windows 安装向导。可在向导中取消。'):'尚未安装。当前程序和账号资料保持原样。';
    status.innerHTML=advisory('check','校验通过，已保存更新包',detail,'ready')+
     '<p class="localPath">'+esc(result.path)+'</p>';
    offer=null;
   }else{
    updateGeneration++;
    const release=await call('updateCheck');
    if(!panel.isConnected||release.cancelled)return;
    showUpdateNotice('');
    if(preview){
     const label=(release.prerelease?'测试版 ':'正式版 ')+esc(release.version);
     const title=release.newer?'发现新版本':release.version===build.version?'已是最新版本':'本机版本较新';
     status.innerHTML=advisory(release.newer?'sync':'check',title,'GitHub 最新'+label+
      (release.newer?'。请在发布页查看说明并手动下载。':'。无需更新。'),release.newer?'':'ready');
    }else if(release.newer){
     offer=release;
     releaseNotes(release);
     status.innerHTML=advisory('shield','发布签名已验证',esc(release.name)+' · '+(release.size/1048576).toFixed(1)+' MB<br>下载后需另行确认安装。','ready');
    }else{
     notes.innerHTML=current;
     const label=(release.prerelease?'测试版 ':'正式版 ')+esc(release.version);
     status.innerHTML=advisory('check',release.version===build.version?'已是最新版本':'本机版本较新','已验证 GitHub '+label+' 的发布签名。','ready');
    }
   }
  }catch(e){
   if(panel.isConnected){status.textContent='';fail(e.message)}
  }finally{
   choose.disabled=action.disabled=false;
   if(openRelease)openRelease.disabled=false;
   controls();
  }
 };
}
function openSettings(){
 const section=(symbol,title,rows)=>`<section><h3>${icon(symbol)}${title}</h3>${rows}</section>`;
 dialog('设置','<div id="settingsGrid">'+
  section('settings','运行与外观',
   row('主题','<div class="theme-choices" role="group" aria-label="外观">'+themeNames.map((label,i)=>
    `<button data-go="theme:${i}" aria-pressed="${prefs.theme===i}">${label}</button>`).join('')+'</div>')+
   row('显示账号头像',toggle('local:showAvatars','显示账号头像',prefs.showAvatars))+
   row('紧凑列表',toggle('local:compact','紧凑列表',prefs.compact))+
   row('关闭窗口后留在托盘',toggle('local:closeToTray','关闭窗口后留在托盘',!!prefs.closeToTray))+
   (prefs.closeToTray&&!trayUnavailable?row('官方通知提醒',selectInput('trayNoticeMinutes',
      [[0,'关闭'],[-1,'仅检测时'],...[2,5,15,30].map(n=>[n,'每 '+n+' 分钟'])],prefs.trayNoticeMinutes||0)):'')+
   (trayUnavailable?hint('托盘不可用，关闭窗口将退出程序。请关闭此开关后重试。'):
    prefs.closeToTray?hint(prefs.trayNoticeMinutes?
     '仅在托盘中且已解锁时提醒，不显示账号或正文。'+(prefs.trayNoticeMinutes>0?
      '定时联网查询已检测正常的账号。'+(prefs.idle&&prefs.idle<=prefs.trayNoticeMinutes?'当前会在首次查询前自动锁定。':''):
      '沿用原有检测，不额外联网。'):
     '双击图标打开，右键可锁定或退出。'+(prefs.idle?'闲置后仍会锁定。':'当前未开启闲置锁定。')):'')+
   row('版本与更新',button('updates','<span class="version-label">'+esc(updateNotice||appVersion||'查看版本')+'</span>','sync','link')))+
  section('lock','解锁与隐私',
   row('应用密码',button('changePassword','修改密码','key','link'))+
   row('Windows Hello',button('helloSettings',helloEnabled?(enhanced?'仅查看手机号':'已开启'):'设置','hello','link'))+
   row('闲置自动锁定',selectInput('idle',[[0,'关闭'],...[1,5,10,15,30].map(n=>[n,n+' 分钟'])],prefs.idle))+
   row('随 Windows 启动',button('windowsStartup','启动方式','screen','link'))+
   '<p class="hint" role="status" id="startupSaved"></p>')+
  section('clock','检测与连接',
   row('启动后自动检测一次',toggle('local:checkOnStart','启动后自动检测一次',prefs.checkOnStart))+
   row('定期检测',selectInput('interval',[[0,'关闭'],...[1,3,7,15,30].map(n=>[n,'每 '+n+' 天'])],prefs.interval||0))+
   row('退出后定时唤起',button('wakePanel',wakeTime?'每天 '+esc(wakeTime):'设置','clock','link'))+
   (pausedSchedule&&prefs.interval?row('本次运行已暂停',button('resumeSchedule','恢复定期检测','sync','link')):'')+
   row('网络代理',button('proxy',proxy.type==='system'?'跟随系统':proxy.type.toUpperCase(),'wifi','link'))+
   row('应用凭据',button('config',appId?'已配置':'配置','key','link'))+
   hint('账号检测需要本人解锁。'))+
  section('box','数据与备份',
   row('诊断日志',button('diagnostics','查看日志','clock','link'))+
   row('资料备份',button('backups','备份与恢复','box','link'))+
   row('数据存储与安全',button('storage',enhanced?'已加强加密':'目录与加密','shield','link'))+
   '<div class="settings-path"><small>'+(portableMode?'便携模式 · 数据目录':'当前数据目录')+'</small><p class="localPath">'+esc(dataDir||'%LOCALAPPDATA%\\TG Keeper')+'</p></div>')+
  '</div>');
 for(const key of ['idle','interval','trayNoticeMinutes']){
  const input=modal.querySelector('[name='+key+']');
  if(!input)continue;
  input.onchange=()=>task(async()=>{
   const value=Number(input.value);
   try{
    await call('prefs',{[key]:value});
    if(key==='interval'){pausedSchedule=false;queueSchedule();if(modal.open)openSettings()}
    else{
     idle();
     if(modal.open&&(key==='trayNoticeMinutes'||prefs.trayNoticeMinutes))openSettings();
    }
   }finally{input.value=String(prefs[key])}
  });
 }
}
function profile(a){
 form('编辑账号资料',field('账号备注','name','text',a.name,'required maxlength="24"')+
  profileFields(a)+
  field('绑定邮箱（手动记录）','email','email',a.email,'maxlength="254"'),'保存',async values=>{
  await call('profile',{id:a.id,...values});afterProfile(a.id);
  });
 bindGroupField();
}
function addAccount(){
 if(!appId)return config();
 dialog('添加个人账号',hint('请授权你自己的账号。登录会话独立保存在当前电脑，其他设备的登录不受影响。')+
  hint('重新登录已退出的账号会恢复原有资料、分组和排序。重复添加仍在登录的账号时，将尝试退出本次新建的重复会话。'),
  button('phone','手机号授权','phone')+button('qr','手机扫码','plus','primary'));
}
async function authorize(cmd,data){
 if(startup)await stopStartup();
 login=true;
 try{
  const result=await call(cmd,data);
  if(!modal.open)return;
  if(result.step==='connected'){
   login=false;modal.close();resetFilter(result.index);
   runChecks('check',[result.index],'账号检测');return;
  }
  if(result.step==='qr'){
   dialog('用 Telegram 扫码',`<img id="qr" alt="仅用本人手机扫描" src="${esc(result.image)}">`+
     hint('在手机 Telegram 的「设置 → 设备」中关联桌面设备。二维码限本人使用，请勿分享。'),button('close','取消'));
  }
  if(result.step==='qr'||result.step==='waiting'){
   setTimeout(()=>{if(login&&modal.open&&$('#qr'))task(()=>authorize('finish',{}))},1100);
   return;
  }
  const password=result.step==='password';
  form(password?'两步验证':'确认登录',
    field(password?'Telegram 两步验证密码':'Telegram 登录码','value','password','','required')+hint('仅用于本次授权，不写入本地账号资料。'),
    result.retry?'重新验证':'继续',fields=>authorize('finish',fields));
  if(result.retry)fail(result.retry);
 }catch(e){
  login=false;
  if(modal.open)dialog('登录未完成',hint(esc(e.message)),button('close','关闭')+button('add','重新开始','','primary'));
  else fail('已保存账号，但检测未完成。请手动检测。');
 }
}
modal.addEventListener('close',()=>{
 if(modal.open)return;
 parentPanel=null;
 closeNoticeReader();
 cancelPhoneWait();
 clearTimeout(phoneTimer);
 modal.replaceChildren();
 if(login){login=false;call('cancel').catch(()=>{})}
});
modal.addEventListener('cancel',e=>{
 if(running||parentPanel)e.preventDefault();
 if(parentPanel&&!running)task(leavePanel);
});
async function stopStartup(pause=false){
 const job=startup;
 if(!job||job.stop)return;
 job.stop=true;
 if(pause&&!job.manual&&prefs.interval){pausedSchedule=true;clearTimeout(scheduleTimer)}
 $('#stopStartup').disabled=true;
 $('#stopStartup').textContent='正在停止…';
 await call('stopStartup');
}
function scheduleLocalReminders(){
 if(!ready||reportingDue)return;
 const deadlines=accounts.map(a=>a.reminderDue).filter(Number.isFinite);
 if(!deadlines.length)return;
 reminderTimer=setTimeout(async()=>{
  if(!ready||lockIfOverdue())return;
  if(running||login){reminderTimer=setTimeout(scheduleReminders,5000);return}
  reportingDue=true;
  try{
   const {due}=await call('reminders',{partial:true});
   if(ready&&due.length)toast((due.length===1?accountById(due[0]).name:due.length+' 个账号')+' · 本机登录已满 24 小时');
   reportingDue=false;scheduleReminders();
  }catch{
   reportingDue=false;
   if(ready)reminderTimer=setTimeout(scheduleReminders,60000);
  }
 },Math.max(200,Math.min(...deadlines)-Date.now()));
}
function queueSchedule(delay=1000){
 clearTimeout(scheduleTimer);
 if(!ready||!prefs.interval||pausedSchedule)return;
 scheduleTimer=setTimeout(async()=>{
  if(!ready||pausedSchedule||lockIfOverdue())return;
  try{if(!running&&!startup&&!modal.open&&!login)await startChecks(true)}
  finally{queueSchedule(60000)}
 },delay);
}
function setChecking(id=null){
 const previous=state.busy[0]??null;
 state.busy=id===null?[]:[id];
 if(!ready||previous===id)return;
 const boundary=previous===null||id===null;
 if(boundary)updateBatchButton();
 if(state.selected===previous||state.selected===id||(boundary&&state.tab===1)){
  drawDetail();return;
 }
 if(boundary){
  const button=$('#view [data-go=check]');
  if(button)button.disabled=id!==null;
 }
}
async function startChecks(scheduled=false){
 if(!(scheduled?prefs.interval:prefs.checkOnStart)||!appId||startup||!ready)return;
 const ids=orderedAccounts().filter(a=>!['expired','limited','locked'].includes(a.status)&&
  (!scheduled||Date.now()>=a.attempt+prefs.interval*dayMs)).map(a=>a.id);
 return runChecks(scheduled?'scheduledCheck':'startupCheck',ids,scheduled?'定期检测':'启动检测');
}
let lastReport=null;
function dismissReport(){
 lastReport=null;
 $('#checkSummary').hidden=true;
 $('#summaryText').textContent='';
}
const findingLabels={...statuses,single:'仅剩本机登录',incomplete:'检测未完成，请手动核实',
 pending:'未检测',ok:'已恢复正常',unknown:'未能核实登录状态'};
function reportGroups(report){
 const groups={retry:[],review:[],pending:[],recovered:[]};
 for(const id of report.ids){
  const status=report.results.get(id);
  if(!status)groups.pending.push(id);
  else if(status==='timeout'||status==='proxy')groups.retry.push(id);
  else if(status!=='ok')groups.review.push(id);
  else if(report.recovered.has(id))groups.recovered.push(id);
 }
 return groups;
}
function updateReport(report,results){
 // Merge only completed checks. A cancelled request stays pending or keeps its last result.
 for(const [id,status] of results){
  if(!report.ids.has(id))continue;
  const prior=report.results.get(id);
  if(status!=='ok')report.recovered.delete(id);
  else if(prior&&prior!=='ok')report.recovered.add(id);
  report.results.set(id,status);
 }
 const {retry,review,pending,recovered}=reportGroups(report);
 const issues=retry.length+review.length;
 if(!issues&&!pending.length&&!recovered.length){dismissReport();return}
 lastReport=report;
 const parts=['已检测 '+report.results.size+' / '+report.ids.size];
 if(pending.length)parts.push(pending.length+' 个未检测');
 if(issues)parts.push(issues+' 个待处理');
 if(recovered.length)parts.push(recovered.length+' 个已恢复');
 $('#summaryText').textContent=parts.join('，');
 $('#checkSummary').classList.toggle('resolved',!pending.length&&!issues);
 $('#checkSummary').hidden=false;
}
function openReport(){
 if(!lastReport||startup)return;
 const {ids,results}=lastReport;
 const sections=reportGroups(lastReport);
 const headings={retry:'可重试',review:'需查看',pending:'未检测',recovered:'已恢复'};
 const rows=Object.entries(sections).map(([kind,items])=>{
  if(!items.length)return '';
  const buttons=items.map(id=>{
   const a=accountById(id);
   if(!a)return '';
   const status=results.get(id)||'pending';
   return `<button class="addon-find" data-go="reportAccount:${id}">
    ${avatar(a)}<span class="finding-name">${esc(a.name)}<small>${esc(a.group)} · 尾号 ${esc(a.tail)}</small></span>
    <span class="finding-status">${esc(findingLabels[status])}</span>${icon('next')}</button>`;
  }).join('');
  return `<section class="${kind}"><h3>${headings[kind]}<small>${items.length}</small></h3>${buttons}</section>`;
 }).join('');
 const {retry,pending}=sections;
 dialog('本次检测结果',`<div class="line report-progress"><progress value="${results.size}" max="${ids.size}" aria-label="本批检测进度"></progress>
  已检测 ${results.size} / ${ids.size}</div><div id="checkFindings">${rows}</div>`,
  button('close','关闭')+
  (retry.length?button('retryReport','重试连接 · '+retry.length,'sync',pending.length?'outline':'primary'):'')+
  (pending.length?button('resumeReport','继续检测 · '+pending.length,'next','primary'):''));
}
function continueReport(retry){
 if(!lastReport||startup)return;
 const ids=reportGroups(lastReport)[retry?'retry':'pending'];
 if(!ids.length)return;
 modal.close();
 runChecks('check',ids,retry?'重试连接':'继续检测',true,lastReport);
}
function finishChecks(job){
 const {label,completed,total,results,stop}=job;
 if(job.report)updateReport(job.report,results);
 if(!modal.open&&!(job.batch&&lastReport)){
  const issues=Array.from(results.values()).filter(status=>status!=='ok').length;
  if(stop)toast('已停止'+label+'，已检测 '+completed+' / '+total);
  else if(job.manual&&!job.batch)toast(job.message||'登录状态已更新');
  else toast(label+'完成，'+(issues?issues+' 个账号待处理':'已核实 '+completed+' 个账号'));
 }
}
async function runChecks(command,ids,label,batch=false,report=null){
 if(!ready||startup||!ids.length)return;
 if(batch&&!report){
  dismissReport();
  report={ids:new Set(ids),results:new Map(),recovered:new Set()};
 }
 $('#checkSummary').hidden=true;
 const job=startup={stop:false,manual:command==='check',label,batch,total:ids.length,completed:0,
  report:report||lastReport,results:new Map()};
 const bar=$('#startupBar');
 bar.hidden=false;
 $('#stopStartup').disabled=false;
 $('#stopStartup').textContent='停止检测';
 const meter=$('#checkMeter');
 meter.max=ids.length;
 if(ids.length===1)meter.removeAttribute('value');else meter.value=0;
 try{
  for(const id of ids){
   if(job.stop||!ready||job!==startup)break;
   if(!job.manual&&!(command==='scheduledCheck'?prefs.interval:prefs.checkOnStart)){job.stop=true;break}
   $('#startupProgress').textContent=ids.length===1?label:label+' · 已完成 '+job.completed+' / '+ids.length;
   $('#checkingName').textContent=accountById(id).name;
   setChecking(id);
   try{
    const result=await call(command,{id,partial:true});
    if(!ready||job!==startup)break;
    if(result.skipped){job.stop=true;break}
    const a=accountById(id);
    job.message=result.message;
    job.results.set(id,single(a)?'single':a.status);
   }catch(error){
    if(job.stop||!ready||job!==startup)break;
    job.message=error.message||'检测未完成，请重试';
    job.results.set(id,'incomplete');
   }
   meter.value=++job.completed;
  }
 }finally{
  if(startup===job){
   startup=null;bar.hidden=true;$('#checkingName').textContent='';setChecking();
   if(ready&&!state.locked)finishChecks(job);
  }
 }
}
function revoke(a,d,ack){
 const target={id:d.id,count:a.devices.length,name:d.name,ack};
 modal.close();
 task(async()=>{
  const r=await call('end',{id:a.id,target});toast(r.message||'目标设备已退出');
 });
}
function handleLocal(act,k,a){
 if(!ready||running)return true;
 if(act==='lock'){lockApp();return true}
 if(act==='readOfficial'&&a){
  if(state.shown){conceal();drawDetail()}
  readOfficial(a);return true;
 }
 if(act==='close'&&$('#noticeReader')){closeNoticeReader();modal.close();return true}
 if(['back','select','tab','clear','group','mail','museHelp','museDevices'].includes(act)||act==='filter'&&k!==undefined)return false;
 if(state.shown){conceal();drawDetail()}
 if(act==='pluginAccount'){
  modal.close();$('#desk').classList.add('open');resetFilter(+k);return true;
 }
 if(act.startsWith('plugin')){pluginAction(act,k);return true}
 if(['backups','backupCreate','backupFolder','backupPreview','transfer','transferIn','transferOut'].includes(act)){backupAction(act);return true}
 switch(act){
 case 'settings':openSettings();break;
 case 'updates':task(updatePanel);break;
 case 'windowsStartup':task(startupPanel);break;
 case 'wakePanel':task(wakePanel);break;
 case 'keepOpen':cancelDueExit();break;
 case 'diagnostics':task(()=>diagnosticPanel());break;
 case 'accountLogs':task(()=>diagnosticPanel({account:String(a.id),fromSettings:false}));break;
 case 'helloSettings':task(helloSettings);break;
 case 'storage':storagePanel();break;
 case 'storagePick':task(pickStorage);break;
 case 'storageEnhance':enhanceStorage();break;
 case 'changePassword':changePassword();break;
 case 'revealPhone':revealPhone(a);break;
 case 'syncPhone':modal.close();runChecks('check',[a.id],'账号检测');break;
 case 'config':config();break;
 case 'proxy':network();break;
 case 'add':addAccount();break;
 case 'phone':form('手机号授权',field('含区号的手机号','phone','tel','','required placeholder="+…"'),'请求登录码',v=>authorize('begin',{method:'phone',...v}));break;
 case 'qr':dialog('正在连接',hint('正在请求登录二维码…'));task(()=>authorize('begin',{method:'qr'}));break;
 case 'close':task(leavePanel);break;
 case 'stopStartup':stopStartup(true).catch(()=>toast('未能中断当前请求，后续检测已停止'));break;
 case 'resumeSchedule':pausedSchedule=false;queueSchedule();openSettings();drawDetail();break;
 case 'check':runChecks('check',[a.id],'账号检测');break;
 case 'batch':runChecks('check',batchSelection().map(x=>x.id),'批量检测',true);break;
 case 'showReport':openReport();break;
 case 'resumeReport':continueReport(false);break;
 case 'retryReport':continueReport(true);break;
 case 'dismissReport':dismissReport();break;
 case 'reportAccount':
  if(lastReport?.ids.has(+k)&&accountById(+k)){
   modal.close();$('#desk').classList.add('open');resetFilter(+k);
  }
  break;
 case 'edit':profile(a);break;
 case 'filter':groupMenu();break;
 case 'moveGroup':moveGroupPanel();break;
 case 'createGroup':case 'renameGroup':case 'deleteGroup':groupEditor(act.slice(0,-5),+k);break;
 case 'theme':case 'local':
  task(async()=>{
   if(k==='checkOnStart'&&prefs.checkOnStart&&!startup?.manual)await stopStartup();
   await call('prefs',act==='theme'?{theme:k===undefined?oppositeTheme():Number(k)}:{[k]:!prefs[k]});
   if(modal.open)openSettings();else toast(themeNames[prefs.theme]);
  });break;
 case 'muse':case 'tag':task(async()=>{await call(act,{id:a.id,device:+k||0});toast('已更新本地标记，不改变实际授权')});break;
 case 'remove':reviewSession(a,+k);break;
 case 'logoutHere':reviewLocalLogout(a);break;
 case 'confirm':endSession(a,+k);break;
 }
 return true;
}
$('.demo').remove();
$('aside footer [data-go=settings]').insertAdjacentHTML('beforeend','<span id="updateBadge" class="new" role="status" hidden>新版</span>');
$('.add').title='添加账号';
$('.toolbar h1').textContent='账号管理';
$('aside header .add').before($('#filter'));
$('.toolbar').insertAdjacentHTML('afterend',`
 <div id="dueExit" class="check-bar" hidden><span id="dueCountdown" role="status"></span>
  <span class="spacer"></span>${button('keepOpen','保持打开','','link')}</div>
 <div id="startupBar" class="check-bar" hidden>
  <span id="startupProgress" role="status"></span><progress id="checkMeter" aria-label="检测进度"></progress>
  <span id="checkingName"></span><button class="link" data-go="stopStartup" id="stopStartup">停止检测</button>
 </div>
 <div id="checkSummary" class="check-bar" hidden>
  ${icon('shield')}<span id="summaryText" role="status"></span>
  ${button('showReport','查看结果','next','link')}${tool('dismissReport','关闭检测结果','close')}
 </div>`);
function cancelDueExit(){
 exitAfterCheck=false;
 clearInterval(exitDueTimer);
 $('#dueExit').hidden=true;
}
for(const event of ['pointerdown','keydown','wheel'])document.addEventListener(event,()=>{
 if(exitAfterCheck)cancelDueExit();
},{capture:true,passive:true});
async function checkDueAndExit(){
 exitAfterCheck=true;
 await startChecks(true);
 if(!exitAfterCheck||!ready||running||modal.open)return cancelDueExit();
 let seconds=10;
 const display=()=>$('#dueCountdown').textContent='定期检测已结束，'+seconds+' 秒后退出';
 $('#dueExit').hidden=false;
 display();
 exitDueTimer=setInterval(async()=>{
  if(!ready||running||startup||modal.open||lockIfOverdue())return cancelDueExit();
  if(--seconds>0){display();return}
  cancelDueExit();
  try{await call('finishDue')}catch{if(ready)toast('自动退出已取消')}
 },1000);
}
function showGate({setup=false,hello=false,enhanced:protectedVault=false,dueLaunch=false,portable=false}={}){
 const timed=dueLaunch&&!started;
 const panel=$('#locked');
 panel.hidden=false;
 panel.innerHTML=`<form id="gateForm" autocomplete="off">
   <div class="gate-brand"><span>${keeperMark}</span>TG Keeper${portable?' · 便携模式':''}</div>
   <h2>${timed?'定期检测 · 等待解锁':setup?'设置应用密码':'解锁 TG Keeper'}</h2>
   <p>${timed?'有账号已到检测时间。解锁后只检测到期账号，完成 10 秒后退出。操作窗口可取消退出。':setup?'启动应用和查看手机号时需要验证。请设置至少 8 个字符的独立密码，忘记后无法在软件内重置。':protectedVault?'账号库已加强加密，请输入应用密码解密。':hello?'使用 Windows Hello 或本机应用密码解锁。':'请输入本机应用密码。解锁后才能查看账号。'}</p>
   ${portable&&setup?'<p>便携模式将新建独立账号库。原有账号仍可从常规入口打开。</p>':''}
   ${hello?'<button id="helloUnlock" type="button" class="primary">'+icon('hello')+'使用 Windows Hello</button><div class="gate-or">或</div>':''}
   ${field('应用密码','password','password','','required maxlength="128"')}
   ${setup?field('再次输入应用密码','confirm','password','','required maxlength="128"'):''}
   <div class="gate-error" role="alert"></div>
   <button type="submit" class="${hello?'outline':'primary'}">${setup?'设置并进入':hello?'使用密码解锁':'解锁'}</button>
   <small>仅用于本机 · 请勿输入 Telegram 两步验证密码</small>
  </form>`;
 const el=$('#gateForm'),submit=el.querySelector('[type=submit]'),error=el.querySelector('.gate-error'),quick=$('#helloUnlock');
 (quick||el.elements.password).focus();
 el.onsubmit=e=>{e.preventDefault();authenticate(false)};
 if(quick)quick.onclick=()=>authenticate(true);
 async function authenticate(useHello){
  if(submit.disabled)return;
  const values=useHello?{}:Object.fromEntries(new FormData(el));
  el.reset();submit.disabled=true;error.textContent='';
  if(quick){quick.disabled=true;if(useHello)error.textContent='请在 Windows 安全中心完成验证…'}
  try{
   if(setup&&values.password!==values.confirm)throw new Error('两次输入的密码不一致。');
   const result=await call(useHello?'helloUnlock':setup?'setupPassword':'unlock',values);
   if(!result.view)throw new Error('解锁失败，请重新打开应用。');
   state.selected=-1;
   loadView(result.view);
  }catch(ex){
   error.textContent=ex.message||'验证失败，请重试。';
   if(quick)quick.disabled=false;
   submit.disabled=false;el.elements.password.focus();return;
  }
  panel.replaceChildren();panel.hidden=true;
  state.locked=false;ready=true;$('#desk').hidden=false;
  if(trayUnavailable)toast('托盘不可用，关闭窗口将退出程序。');
  idle();scheduleReminders();queueBackup();
  if(!started){
   started=true;
   if(timed)await checkDueAndExit();
   else{
    if(prefs.checkUpdatesOnStart)void checkStartupUpdate();
    await startChecks();
   }
  }
  queueSchedule();
 };
}
let trayTimer,trayGeneration=0;
function stopTrayPolling(){
 clearTimeout(trayTimer);
 trayGeneration++;
}
function startTrayPolling(){
 stopTrayPolling();
 if(!prefs.closeToTray||trayUnavailable||!(prefs.trayNoticeMinutes>0))return;
 const generation=trayGeneration,interval=prefs.trayNoticeMinutes*60000;
 const active=()=>generation===trayGeneration&&ready&&!state.locked&&!lockIfOverdue();
 async function poll(){
  if(!active())return;
  const ids=orderedAccounts().filter(a=>a.status==='ok').map(a=>a.id);
  for(const id of ids){
   if(!active())return;
   if(startup||running||login||modal.open)break;
   try{await call('trayRefresh',{id})}catch{break}
   if(!active())return;
   if(id!==ids.at(-1))await new Promise(resolve=>setTimeout(resolve,1000));
  }
  if(active())trayTimer=setTimeout(poll,interval);
 }
 trayTimer=setTimeout(poll,interval);
}
async function lockApp(){
 if(!ready)return;
 updateGeneration++;
 showUpdateNotice('');
 stopTrayPolling();
 ready=false;state.locked=true;idleDeadline=0;cancelDueExit();wakeTime='';
 if(startup){startup.stop=true;startup=null}
 $('#startupBar').hidden=true;$('#checkingName').textContent='';dismissReport();
 clearTimeout(idleTimer);clearTimeout(scheduleTimer);clearTimeout(reminderTimer);clearTimeout(backupTimer);
 login=false;conceal();cancelPhoneWait();hideNumber();modal.close();modal.replaceChildren();
 $('#desk').hidden=true;$('#locked').hidden=false;
 $('#locked').textContent='正在锁定…';
 $('#toast').hidden=true;$('#search').value='';
 for(const id of ['#toast','#view','#people','#filters','#activeFilter','#startupProgress'])$(id).replaceChildren();
 accounts.length=groups.length=extensions.length=0;dataDir='';backupDir='';enhanced=false;helloEnabled=false;
 proxy={type:'system'};appId=null;backupStatus={};
 Object.assign(state,{count:0,group:'',filter:0,selected:0,tab:0,busy:[]});
 try{showGate(await call('lock'))}
 catch{$('#locked').textContent='锁定未完成，请关闭窗口后重新打开。'}
}
state.locked=true;applyTheme();
window.addEventListener('keeper-tray-lock',lockApp);
window.addEventListener('focus',lockIfOverdue);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)lockIfOverdue()});
window.addEventListener('keeper-tray-hide',()=>{
 if(!ready)return;
 phoneBlur();
 if(state.shown){conceal();drawDetail()}
 if(!running&&$('#settingsGrid'))modal.close();
 startTrayPolling();
});
window.addEventListener('keeper-tray-show',()=>{
 stopTrayPolling();
 if(ready&&prefs.trayNoticeMinutes>0)call('stopTrayRefresh').catch(()=>{});
});
document.addEventListener('keydown',e=>{
 if(ready&&!running&&e.ctrlKey&&e.shiftKey&&e.code==='KeyL'){
  e.preventDefault();lockApp();
 }
});
$('[data-go=lock]').title='锁定应用 (Ctrl + Shift + L)';
window.addEventListener('pywebviewready',async()=>{
 try{
  const gate=await call('gate');
  showGate(gate);
  if(gate.notifyReady)call('startupReady').catch(()=>{});
 }
 catch{$('#locked').textContent='无法打开本地数据，请关闭窗口后重试。'}
},{once:true});
