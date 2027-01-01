const hint=text=>`<p class="hint">${text}</p>`;
function picker(key,labels,index){
 return `<select aria-label="${key}" data-key="${key}">${labels.map((name,i)=>`<option value="${i}" ${i===index?'selected':''}>${name}</option>`).join('')}</select>`;
}
function dialog(title,body,foot='',wide=false){
 modal.classList.toggle('wide',wide);
 modal.innerHTML=`<header><h2 id="dialogTitle">${title}</h2>${tool('close','关闭','close')}</header><div class="inside">${body}</div>${foot?'<footer>'+foot+'</footer>':''}`;
 if(!modal.open)modal.showModal();
}
const settingsItems=['运行与外观','网络代理','应用凭据','解锁与隐私','备份与恢复','软件更新'];
function settings(page){
 const menus=['clock','wifi','key','lock','box','sync'];
 const nav=settingsItems.map((x,i)=>`<button data-go="settings:${i}" aria-pressed="${page===i}">${icon(menus[i])}${x}</button>`).join('');
 const content=[
 ()=>row('运行方式',picker('mode',modes,prefs.mode))+
 hint(['关闭窗口后完全退出，手动发起检测。','关闭窗口后留在托盘，后台接收安全通知。','到期启动，检查后退出。关机期间错过的任务在下次可用时补检。'][prefs.mode])+
 (prefs.mode===1?row('登录后自动启动',toggle('pref:atLogin','登录后自动启动',prefs.atLogin)):'')+
 (prefs.mode?row('检测间隔',picker('days',Array.from({length:30},(_,i)=>(i+1)+' 天'),prefs.days-1)):'')+
  row('外观',picker('theme',themeNames,prefs.theme))+
  row('显示账号头像',toggle('pref:showAvatars','显示账号头像',prefs.showAvatars))+
  row('紧凑列表',toggle('pref:compact','紧凑列表',prefs.compact)),
 ()=>row('代理方式',picker('proxy',['跟随系统','手动 SOCKS5','手动 HTTP'],prefs.proxy))+(prefs.proxy?row('示例地址','127.0.0.1')+row('示例端口','7890'):'')+hint('网络连接尚未接入，预览不会读取或修改系统代理。'),
 ()=>row('默认应用','TG Keeper')+row('API ID','尚未配置')+row('API Hash','尚未配置')+hint('一套应用配置可供多个账号使用。每个账号单独授权。此处不接收真实凭据。'),
 ()=>row('解锁方式',picker('unlock',['直接进入','独立密码','Windows Hello'],prefs.unlock))+row('闲置锁定',picker('idle',['关闭','1 分钟','5 分钟','15 分钟'],[0,1,5,15].indexOf(prefs.idle)))+hint('预览仅遮挡界面，不验证密码或生物特征。邮箱和登录消息显示 10 秒后自动遮挡。')+button('lock','立即锁定预览','lock'),
 ()=>row('数据位置','预览内存')+row('定时备份',toggle('pref:backup','定时备份',prefs.backup))+(prefs.backup?row('计划示例','每周日 18:00'):'')+row('备份内容','账号资料与设置')+row('包含登录会话','默认关闭')+hint('备份加密、目录选择与恢复将在后续版本提供。本次体验不写入文件。'),
 ()=>row('当前版本','0.1 · 界面预览')+row('GitHub 发布源','未配置')+hint('计划提供便携版与安装版，手动确认升级。预览版不会检查或下载更新。')
 ][page]();
 state.securityPage=page;
 dialog('设置',`<div class="prefs"><nav>${nav}</nav><section>${content}</section></div>`,hint('仅在本机记住头像显示偏好，其他设置仅供本次预览。')+button('close','完成','','primary'),true);
}
function edit(a){
 dialog('编辑模拟资料',`<form id="profile" autocomplete="off">
 <label>账号备注<input name="name" required maxlength="24" value="${esc(a.name)}"></label>
 ${profileFields(a)}
 <label>模拟邮箱前缀<div class="line"><input name="alias" aria-label="模拟邮箱前缀" pattern="[a-zA-Z0-9._]+" maxlength="28" value="${esc(a.email.split('@')[0])}"><span>@example.com</span></div></label>
 ${hint('仅使用测试资料。预览不会保留改动。')}</form>`,button('close','取消')+'<button form="profile" class="primary">保存</button>');
 bindGroupField();
 $('#profile').onsubmit=e=>{
  e.preventDefault();const fields=new FormData(e.target),name=fields.get('name').trim(),alias=fields.get('alias');
  if(!name){e.target.elements.name.focus();return}
  let group=fields.get('group');
  if(!group){
   group=fields.get('newGroup').trim();
   const error=validateGroup(group,'');
   if(error){const el=e.target.elements.newGroup;el.setCustomValidity(error);el.reportValidity();return}
   modifyPreview('create','',group);
  }
  Object.assign(a,{name,group,phoneNote:fields.get('phoneNote').trim(),email:alias?alias+'@example.com':''});
  afterProfile(a.id);toast('已更新模拟资料');
 };
}
function openDialog(act,data){
 const a=selected();
 switch(act){
 case 'close':modal.close();break;
 case 'settings':settings(Number(data)||0);break;
 case 'pref':
  prefs[data]=!prefs[data];draw();
  if(data==='showAvatars'){
   try { localStorage.setItem(avatarPrefKey,String(prefs.showAvatars)); }
   catch { toast('当前浏览器无法保存偏好，本次预览仍有效'); }
  }
  if(modal.querySelector('.prefs'))settings(state.securityPage);else openDialog('filter');break;
 case 'edit':edit(a);break;
 case 'filter':groupMenu();break;
 case 'moveGroup':moveGroupPanel();break;
 case 'createGroup':case 'renameGroup':case 'deleteGroup':groupEditor(act.slice(0,-5),+data);break;
 case 'demo':
  dialog('演示数据',hint('切换样本量，体验不同规模下的账号搜索和筛选。刷新后回到 6 个账号。')+row('当前数量',state.count+' 个账号'),button('size:6','6 个账号')+button('size:50','50 个账号','','primary'));break;
 case 'size':state.count=+data;modal.close();resetFilter();scheduleReminders();$('#desk').classList.remove('open');break;
 case 'plugins':
  dialog('插件中心',`<div class="empty">${icon('blocks')}<h3>暂无插件</h3><p>插件运行环境尚未接入。计划按账号授权，默认不开放会话和登录消息。</p></div>`,button('close','完成','','primary'));break;
 case 'add':case 'reauth':{
  const phone=data==='phone';
  dialog(act==='add'?'添加模拟账号':'模拟重新登录',`<div class="choices">${button(act+':qr','扫码授权',phone?'':'check','choice')+button(act+':phone','手机号授权',phone?'check':'','choice')}</div>${hint(phone?'正式版将由本人输入手机号并完成授权。':'正式版将由已登录的手机扫描授权二维码。')}${hint('此处只演示流程，不会请求验证码或连接 Telegram。')}`,button('close','取消')+button(act==='add'?'new':'renew',act==='add'?'添加一个测试账号':'模拟授权成功','','primary'));break;
 }
 case 'new':case 'renew':{
  let id=a?.id;
  if(act==='new'){
   const item=sample(accounts.length);id=item.id;item.status='ok';item.muse=false;
   if(state.count<accounts.length){id=state.count;accounts.splice(id,0,item);accounts.forEach((v,i)=>v.id=i)}
   else accounts.push(item);
   state.count++;
  }
  startLogin(accounts[id]);modal.close();resetFilter();action('select:'+id);scheduleReminders();
  $('#people [aria-pressed=true]')?.scrollIntoView({block:'nearest'});toast('模拟授权已完成');break;
 }
 case 'logoutHere':reviewLocalLogout(a);break;
 case 'remove':reviewSession(a,+data);break;
 case 'confirm':endSession(a,+data);break;
 }
}
modal.addEventListener('change',e=>{
 const key=e.target.dataset.key;if(!key)return;
 const value=+e.target.value;
 prefs[key]=key==='idle'?[0,1,5,15][value]:key==='days'?value+1:value;
 idle();draw();settings(state.securityPage);
});
