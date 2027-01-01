let backupTimer,backupStatus={};
function queueBackup(){
 clearTimeout(backupTimer);
 if(!ready||!prefs.backupDays||!accounts.length)return;
 const due=Math.max((backupStatus.success||0)+prefs.backupDays*dayMs,(backupStatus.attempt||0)+3600000);
 backupTimer=setTimeout(async()=>{
  if(!ready||lockIfOverdue())return;
  if(running||login||modal.open||startup){
   backupTimer=setTimeout(queueBackup,30000);return;
  }
  try{
   const result=await call('backupCreate',{automatic:true});
   if(result.message)toast(result.message);
   if(result.skipped)backupTimer=setTimeout(queueBackup,60000);
  }catch{backupTimer=setTimeout(queueBackup,3600000)}
 },Math.min(dayMs,Math.max(2000,due-Date.now())));
}
async function backupPanel(message='',selected=''){
 const {folder,files}=await call('backupList');
 if(!ready)return;
 const schedule=selectInput('backupDays',[[0,'关闭'],[1,'每天'],[7,'每 7 天'],[30,'每 30 天']],prefs.backupDays||0);
 const list=files.map(f=>`<option value="${esc(f.id)}">${esc(new Date(f.time).toLocaleString())} · ${esc(f.id.slice(-10,-4))}</option>`).join('');
 dialog('本机资料备份',
  hint('备份账号与手机号备注、手动填写的邮箱及分组，按账号 ID 匹配。完整号码、登录会话、密码和应用凭据均不包含在内。')+
  advisory('lock','本机备份仅限当前 Windows 用户恢复','换电脑时请单独导出加密迁移文件。')+
  row('跨电脑迁移',button('transfer','导出或导入','screen','link'))+
  row('备份目录',button('backupFolder','更改','box','link'))+
  '<p class="localPath">'+esc(folder)+'</p>'+
  row('自动备份',schedule)+
  hint('仅在应用打开且已解锁时执行。更换目录后需重新开启。备份保留至手动清理。')+
  row('上次成功',backupStatus.success?date(backupStatus.success):'尚未备份')+
  (backupStatus.error?'<p class="alert">'+esc(backupStatus.error)+'</p>':'')+
  (list?'<div class="line backup-pick"><select id="backupFile" aria-label="选择资料备份">'+list+'</select>'+button('backupPreview','预览恢复')+'</div>':'')+
  (message?hint(esc(message)):''),
  button('settings','返回设置')+button('backupCreate','立即备份','box','primary'),openSettings);
 if(files.some(f=>f.id===selected))$('#backupFile').value=selected;
 const control=modal.querySelector('[name=backupDays]');
 control.onchange=()=>task(async()=>{
  try{await call('prefs',{backupDays:Number(control.value)})}
  finally{control.value=String(prefs.backupDays)}
 });
}
async function previewBackup(){
 const id=$('#backupFile').value;
 const {preview}=await call('backupPreview',{id});
 if(!ready)return;
 const back=()=>backupPanel('',id);
 const body=hint('按账号 ID 匹配。将更新 '+preview.changes.length+' 个账号，跳过 '+preview.skipped+' 个本机不存在的账号。不会删除账号或更改登录状态。')+
  (preview.added.length?hint('新增分组 · '+preview.added.map(esc).join('、')):'')+
  '<div class="addon-list">'+preview.changes.map(c=>{
   const a=accountById(c.id);
   return row(a?esc(a.name)+' · '+esc(a.tail):'已退出账号的本地资料',esc(c.fields.join('、')));
  }).join('')+'</div>';
 if(!preview.added.length&&!preview.changes.length){
  dialog('恢复预览',body+hint('没有需要更新的内容。'),button('close','返回'),back);return;
 }
 form('恢复预览',body+hint('确认后将覆盖以上字段。建议先备份当前资料。')+
  field('应用密码','password','password','','required maxlength="128"'),'确认恢复',async v=>{
   await call('backupRestore',{id:preview.id,digest:preview.digest,password:v.password});
   if(!ready)return;
   resetFilter();openSettings();await backupPanel('资料已恢复。',id);
  },back);
}
function backupAction(action){
 task(async()=>{
  if(action==='transfer')return transferHub();
  if(action==='transferOut'||action==='transferIn')return chooseTransfer(action==='transferOut');
  if(action==='backupPreview')return previewBackup();
  if(action==='backups')return backupPanel();
  const result=await call(action);
  if(!ready||result.cancelled)return;
  await backupPanel(action==='backupCreate'&&!result.message?'资料已备份。':'');
 });
}

function transferHub(message=''){
 dialog('跨电脑迁移',advisory('shield','仅迁移账号资料','包括用于匹配的账号 ID、账号备注、手机号备注、手动填写的邮箱和分组。')+
  hint('不包含登录会话、完整号码、应用凭据或消息。请保留原设备的登录方式。')+
  row('原电脑',button('transferOut','导出加密文件','box','outline'))+
  row('新电脑',button('transferIn','选择文件并导入','screen','outline'))+
  hint('请在新电脑先登录对应账号。导入会按账号 ID 匹配，跳过未添加和已退出的账号。')+
  (message?hint(esc(message)):''),
  button('close','返回备份'),()=>backupPanel());
}
function transferList(rows){
 return `<div id="transferList"><div class="line"><label class="addon-account"><input id="transferAll" type="checkbox" checked>全选</label>
  <span class="spacer"></span><small id="transferCount" role="status"></small></div>
  <div class="transfer-rows">${rows.map(({a,details})=>`<label class="addon-account">
    <input type="checkbox" class="transfer-id" value="${a.id}" checked>
    <span>${esc(a.name)} · 尾号 ${esc(a.tail)}<small>${details}</small></span>
   </label>`).join('')}</div></div>`;
}
function bindTransferList(){
 const all=$('#transferAll'),list=$('#transferList'),boxes=Array.from(list.querySelectorAll('.transfer-id'));
 const submit=modal.querySelector('[form=localForm]');
 function refresh(){
  const count=boxes.filter(box=>box.checked).length;
  all.checked=count===boxes.length;
  all.indeterminate=count>0&&count<boxes.length;
  $('#transferCount').textContent='已选 '+count+' / '+boxes.length;
  submit.disabled=!count;
 }
 list.onchange=e=>{
  if(e.target===all)for(const box of boxes)box.checked=all.checked;
  refresh();
 };
 refresh();
}
const transferIds=()=>Array.from(modal.querySelectorAll('.transfer-id:checked'),el=>Number(el.value));
const transferSecret=()=>field('迁移密码','passphrase','password','','required minlength="12" maxlength="128" placeholder="12 至 128 个字符"');
const localPassword=()=>field('本机应用密码','password','password','','required maxlength="128"');
async function chooseTransfer(exporting){
 const rows=orderedAccounts();
 if(!rows.length){fail('请先添加要迁移的账号。');return}
 const {token,path,cancelled}=await call('transferPick',{direction:exporting?'export':'import'});
 if(!ready||cancelled)return;
 const back=async()=>{await call('transferCancel',{token});if(ready)transferHub()};
 const location='<p class="localPath">'+esc(path)+'</p>';
 if(exporting){
  form('导出加密迁移文件',location+transferList(rows.map(a=>({a,details:esc(a.group)})))+
   hint('请设置独立的迁移密码。新电脑导入时需要此密码，忘记后无法找回。')+
   transferSecret()+field('再次输入迁移密码','repeat','password','','required maxlength="128"')+localPassword(),
   '加密导出',async fields=>{
    const result=await call('transferExport',{token,ids:transferIds(),...fields});
    if(!ready)return;
    dialog('迁移文件已导出',advisory('check','已导出 '+result.count+' 个账号的资料','请将文件复制到新电脑，妥善保管迁移密码。','ready')+
     '<p class="localPath">'+esc(result.path)+'</p>',button('close','完成','','primary'),()=>transferHub());
   },back);
  bindTransferList();
 }else{
  form('打开迁移文件',location+hint('请输入在原电脑导出文件时设置的密码。预览不会修改本机资料。')+
   transferSecret(),'解密并预览',async fields=>{
    const {preview}=await call('transferPreview',{token,...fields});
    if(ready)previewTransfer(preview,token,back);
   },back);
 }
}
function previewTransfer(preview,token,back){
 const info=hint('可更新 '+preview.changes.length+' 个账号，资料相同 '+preview.unchanged+' 个，未匹配 '+preview.skipped+' 个。');
 if(!preview.changes.length){
  dialog('迁移预览',info+hint('没有需要更新的资料。'),button('close','返回'),back);return;
 }
 const rows=preview.changes.map(change=>{
  const a=accountById(change.id);
  const details=[change.fields.join('、')];
  if(change.name)details.push('新备注为「'+change.name+'」');
  if(change.group)details.push(a.group+' → '+change.group);
  if(change.cleared.length)details.push('将清空'+change.cleared.join('、'));
  return {a,details:details.map(esc).join('<br>')};
 });
 form('迁移预览',info+transferList(rows)+hint('仅覆盖勾选账号列出的字段，保留本机排序和登录状态。')+
  '<label class="addon-account"><input type="checkbox" name="backup" checked>导入前先在本机备份当前资料</label>'+
  localPassword(),'确认导入',async fields=>{
   const backup=fields.backup==='on';
   const result=await call('transferApply',{token,ids:transferIds(),password:fields.password,backup});
   if(!ready)return;
   resetFilter();
   transferHub('已更新 '+result.count+' 个账号。'+(backup?'原资料已保存到本机备份目录。':''));
  },back);
 bindTransferList();
}
