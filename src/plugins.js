let extensions=[];
function pluginCenter(){
 const cards=extensions.map(p=>{
  const enabled=p.installed&&p.enabled;
  const controls=p.installed?
   button('pluginEdit:'+p.key,'配置','settings')+
   button('pluginToggle:'+p.key,enabled?'停用':'启用','',enabled?'outline':'soft')+
   (enabled&&p.scope.length?button('pluginRun:'+p.key,'运行','check','primary'):''):
   button('pluginInstall:'+p.key,'安装','plus','primary');
  return `<section class="addon"><h3>${icon(p.key==='profile'?'user':'screen')}${esc(p.title)}
    <small>${p.installed?(enabled?'已启用':'已停用'):'未安装'}</small></h3>
    ${hint(esc(p.description))}
    ${p.installed?'<small>已授权 '+p.scope.length+' 个账号 · '+(p.log.length?'最近运行 '+date(p.log[0].time):'尚未运行')+'</small>':''}
    <div class="line">${controls}</div></section>`;
 }).join('');
 dialog('插件中心',cards+hint('内置插件只在本机运行。安装后请先配置账号范围，再启用。新增账号默认不授权。'));
}
function pluginEdit(p){
 const list=accounts.map(a=>`<label class="addon-account"><input type="checkbox" name="scope" value="${a.id}" ${p.scope.includes(a.id)?'checked':''}>
  <span>${esc(a.name)} <small>${esc(number(a))}</small></span></label>`).join('');
 const log=p.log.map(item=>row(date(item.time),'检查 '+item.total+' 个 · 提醒 '+item.hits+' 个')).join('');
 dialog(esc(p.title),`<form id="addonForm"><label>检查条件${selectInput('option',p.options,p.option)}</label>
  <h3>账号范围</h3><div class="addon-list">${list||hint('请先添加账号。')}</div></form>
  <details><summary>最近运行记录（${p.log.length}）</summary>${log||hint('尚未运行。')}</details>`,
  button('pluginRemove:'+p.key,'卸载','','danger')+button('plugins','返回')+button('pluginSave:'+p.key,'保存','','primary'));
}
function pluginAction(act,key){
 if(act==='plugins')return pluginCenter();
 const p=extensions.find(item=>item.key===key);
 if(!p)return;
 if(act==='pluginEdit')return pluginEdit(p);
 if(act==='pluginRemove')return dialog('卸载插件',hint('卸载「'+esc(p.title)+'」会清除插件设置与运行记录，保留账号资料。'),
  button('pluginEdit:'+key,'取消')+button('pluginConfirm:'+key,'确认卸载','','danger'));
 const action={pluginInstall:'install',pluginToggle:p.enabled?'disable':'enable',pluginRun:'run',
  pluginSave:'configure',pluginConfirm:'remove'}[act];
 if(!action)return;
 const payload={key,action};
 if(action==='configure'){
  const data=new FormData($('#addonForm'));
  payload.scope=data.getAll('scope').map(Number);payload.option=data.get('option');
 }
 task(async()=>{
  const {report}=await call('plugin',payload);
  if(!report)return pluginCenter();
  const items=report.findings.map(r=>{
   const a=accountById(r.id);
   return `<button class="addon-find" data-go="pluginAccount:${a.id}">
    <span>${esc(a.name)} · ${esc(a.tail)}<small>${esc(r.reason)}</small></span>${icon('next')}</button>`;
  }).join('');
  dialog(esc(p.title),hint('已检查 '+report.total+' 个账号，'+report.findings.length+' 个需要关注。')+items,
   button('plugins','返回插件中心'));
 });
}
