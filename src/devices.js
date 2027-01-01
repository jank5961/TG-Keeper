// Only the offline HTML uses simulated sessions.
function showMuseHelp(a){
 const marked=a.devices.filter(d=>d.muse&&!d.current);
 const label=a.status==='ok'&&marked.length?'已标记设备：'+marked.map(d=>esc(d.name)).join('、'):'请按登录时间和设备信息核对，不能仅凭名称判断。';
 dialog('如何让 Muse 管理此账号？',
  row('当前账号',esc(a.name)+' · '+esc(a.tail))+
  '<ol class="muse-steps">'+
  '<li><strong>在 Muse 中选择账号</strong><p>回到已有的签到任务，让 Muse 确认当前使用的账号尾号。已是这个账号时，无需再次登录。</p></li>'+
  '<li><strong>新增账号时由你单独授权</strong><p>使用原签到工具的登录流程，只授权选中的账号。不要在聊天里发送验证码、两步验证密码或会话文件。</p></li>'+
  '<li><strong>回到 TG Keeper 核对</strong><p>检测账号，打开「登录设备」，在确认无误的设备旁点「标记 Muse」。'+label+'</p></li></ol>'+
  hint('本地标记只用于筛选和退出提醒，不会授权、撤销权限或同步账号。'),
  button('close','关闭')+button('museDevices','查看登录设备','screen','primary'));
}
let reminderTimer;
function scheduleReminders(){
 clearTimeout(reminderTimer);
 if(desktop){scheduleLocalReminders();return}
 const now=Date.now();
 const waiting=accounts.slice(0,state.count).filter(a=>a.status==='ok'&&!a.reminded);
 const due=waiting.filter(a=>eligibleAt(a)<=now);
 for(const a of due){
  a.reminded=true;
  a.events.unshift(['本机登录已满 24 小时',date(eligibleAt(a))]);
 }
 if(due.length){
  draw();
  if(!state.locked)toast((due.length===1?due[0].name:due.length+' 个账号')+' · 本机登录已满 24 小时');
 }
 const deadlines=waiting.filter(a=>!a.reminded).map(eligibleAt);
 if(deadlines.length)reminderTimer=setTimeout(scheduleReminders,Math.max(1,Math.min(...deadlines)-now));
}
document.addEventListener('visibilitychange',()=>{
 if(document.visibilityState==='visible')scheduleReminders();
});
function advisory(symbol,title,description,tone=''){
 return `<div class="advisory ${tone}">${icon(symbol)}<div><strong>${title}</strong><small>${description}</small></div></div>`;
}
function deviceWarnings(a,full=false){
 if(a.status!=='ok')return '';
 let out='';
 if(single(a))out+=advisory('shield','只剩本机 1 台登录设备','请保留手机号的使用权，确认需要时可以重新登录。','caution');
 if(Date.now()<eligibleAt(a)){
  out+=advisory('clock','本机登录未满 24 小时',date(eligibleAt(a))+' 满 24 小时，届时将提醒你。此前无法从本机退出其他设备。');
 }else if(full){
  out+=advisory('check','本机登录已满 24 小时','可逐台退出其他设备。退出前请核对设备名称和时间。','ready');
 }
 return out;
}
function devicePanel(a){
 if(a.status==='cached'||a.status==='unknown')return advisory('clock','设备数量待核实',state.busy.includes(a.id)?'正在更新设备列表…':'点击「检测账号」即可刷新，无需重新登录。');
 if(a.status!=='ok')return advisory('shield','设备数量待核实',statuses[a.status]+'，请恢复连接和登录后再管理设备。','caution');
 const rows=a.devices.map(d=>{
  const desc=d.current?'本机登录于 '+date(d.created):'上次活跃 '+date(d.active);
  const tag=d.current?'<span class="local-label">本机</span>':'';
  const tools=d.current?`<div class="session-tools">
    <button class="danger" data-go="logoutHere" ${state.busy.length?'disabled':''}>退出本设备</button>
   </div>`:`<div class="session-tools">
    <button data-go="tag:${d.id}" class="tag" aria-pressed="${!!d.muse}" title="手动标记，仅用于本地提醒">${d.muse?'已标记 Muse':'标记 Muse'}</button>
    <button class="danger" data-go="remove:${d.id}" ${canEnd(a,d)&&!state.busy.length?'':'disabled'}>退出设备</button>
   </div>`;
  return `<div class="record session"><span class="device-icon">${icon(d.icon)}</span>
   <div class="device-name"><strong>${esc(d.name)}</strong>${tag}<small>${desc}</small></div>${tools}</div>`;
 }).join('');
 return deviceWarnings(a,true)+`<section class="panel sessions"><h3>登录设备 <small>含本机共 ${a.devices.length} 台</small></h3>
  ${rows}<small>请自行核对 Muse 设备。标记只用于退出前提醒，不会更改实际授权。</small></section>`;
}
// Pick a neighbour from the order the user was looking at, before replacing the view.
function selectAfterLogout(id){
 if(desktop)dismissReport();
 const search=$('#search');
 const visible=()=>stats(matched(search.value))[state.filter];
 const rows=visible(),index=rows.findIndex(a=>a.id===id);
 let next=rows[index+1]||rows[index-1];
 if(!next){
  const remaining=()=>visible().find(a=>a.id!==id);
  if(search.value){search.value='';next=remaining()}
  if(!next&&state.filter){state.filter=0;next=remaining()}
  if(!next&&state.group){state.group='';next=remaining()}
 }
 conceal();
 state.tab=0;
 state.selected=next?.id??-1;
}
function afterLocalLogout(){
 if(state.locked)return;
 $('#view').scrollTop=0;
 $('#people [aria-pressed=true]')?.scrollIntoView({block:'nearest'});
 if(!selected())$('#desk').classList.remove('open');
}
function reviewLocalLogout(a){
 const device=a.devices.find(d=>d.current);
 if(!device||a.status!=='ok'||state.busy.length)return;
 const last=single(a);
 const warning=last?advisory('shield','这是最后一台登录设备','退出后将没有已登录的设备。请确认能接收登录码，并记得已设置的两步验证密码。','caution')+
  '<label class="ack"><input type="checkbox" id="lastDeviceAck">我确认可以重新登录此账号</label>':'';
 dialog('退出本设备？',row('账号',esc(a.name)+' · 尾号 '+esc(a.tail))+
  row('本设备',esc(device.name))+row('本机登录时间',date(device.created))+
  hint(desktop?'此账号将从列表中消失，其他设备和账号不受影响。用左上角「＋」重新登录同一账号时，会恢复本地资料和分组。':'仅模拟退出此账号在本机的登录，不影响真实设备。')+
  warning,button('close','取消')+`<button class="danger" id="confirmLogoutHere" ${last?'disabled':''}>确认退出本设备</button>`);
 const confirm=$('#confirmLogoutHere'),ack=$('#lastDeviceAck');
 if(ack)ack.onchange=()=>confirm.disabled=!ack.checked;
 confirm.onclick=()=>{
  if(state.busy.length||last&&!ack.checked)return;
  if(selected()!==a||!a.devices.includes(device)||a.status!=='ok'){
   modal.close();toast('设备状态已变化，请重新核对');return;
  }
  if(desktop){
   task(async()=>{
    confirm.disabled=true;confirm.textContent='正在退出…';
    if(ack)ack.disabled=true;
    try{
     const result=await call('logoutHere',{id:a.id,device:device.id,created:device.created,count:a.devices.length,
      confirmed:true,lastDeviceAck:!!ack?.checked},()=>selectAfterLogout(a.id));
     afterLocalLogout();
     if(result.message)dialog('本设备已退出',advisory('shield','未能保存本地状态',esc(result.message),'caution'),button('close','知道了'));
     else{modal.close();toast('尾号 '+a.tail+' 已退出本设备')}
    }finally{
     confirm.disabled=false;confirm.textContent='确认退出本设备';
     if(ack)ack.disabled=false;
    }
   });
   return;
  }
  selectAfterLogout(a.id);
  a.status='signedOut';a.devices=a.devices.filter(d=>!d.current);
  a.events.unshift(['模拟退出本设备',date(Date.now())]);
  modal.close();draw();afterLocalLogout();toast('已模拟退出本设备');
 };
}
let pendingExit=null;
function reviewSession(a,id){
 const d=a.devices.find(d=>d.id===id);
 if(!canEnd(a,d))return;
 const museRisk=!!(d.muse||a.muse);
 const last=a.devices.length===2;
 const warning=(last?advisory('shield','退出后只剩本机 1 台设备','请先确认绑定号码仍可用。','caution'):'')+
  (museRisk?advisory('bell',d.muse?'此设备已标记为 Muse':'此账号标记为 Muse 托管',
   '若退出 Muse 使用的会话，每日签到等任务可能中断。','caution'):'');
 const ack=museRisk?'<label class="ack"><input type="checkbox" id="acceptRisk">我已核对目标设备，了解对 Muse 的影响</label>':'';
 const confirm=`<button class="danger" data-go="confirm:${id}" ${museRisk?'disabled':''}>确认退出</button>`;
 pendingExit={account:a,device:d,count:a.devices.length,museRisk};
 dialog('退出这台设备？',row('账号',esc(a.name)+' · '+a.tail)+row('目标设备',esc(d.name))+
  row('上次活跃',date(d.active))+row('登录设备数',a.devices.length+' 台 → '+(a.devices.length-1)+' 台')+
  warning+ack+hint(desktop?'将向 Telegram 请求终止此设备的登录。恢复使用时需要重新登录。':'仅模拟本次操作，不影响真实设备。'),button('close','取消')+confirm);
 if(museRisk){
  const box=$('#acceptRisk');
  box.onchange=()=>modal.querySelector('.danger').disabled=!box.checked;
 }
}
function endSession(a,id){
 const p=pendingExit;
 if(!modal.open||!p)return;
 const d=a.devices.find(d=>d.id===id);
 if(p.account!==a||p.device!==d||p.count!==a.devices.length||!canEnd(a,d)||p.museRisk!==!!(d.muse||a.muse)){
  modal.close();toast('设备状态已变化，请重新核对');return;
 }
 if(p.museRisk&&!$('#acceptRisk')?.checked)return;
 pendingExit=null;
 if(desktop)return revoke(a,d,p.museRisk);
 a.devices=a.devices.filter(item=>item!==d);
 a.events.unshift(['模拟终止 · '+d.name+' · 剩余 '+a.devices.length+' 台',date(Date.now())]);
 modal.close();draw();
 toast(single(a)?'模拟退出完成，仅剩本机 1 台':'已模拟退出 '+d.name);
}
