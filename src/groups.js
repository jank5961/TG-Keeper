// Shared by the offline preview and the Windows application.
function profileFields(a){
 const choices=groups.map(g=>`<option value="${esc(g)}" ${g===a.group?'selected':''}>${esc(g)}</option>`).join('');
 return `<label>手机号备注（${esc(number(a))}）<input name="phoneNote" maxlength="60" value="${esc(a.phoneNote||'')}" placeholder="例如：工作手机 · 卡槽 2"></label>
 <label>分组<select name="group">${choices}<option value="">＋ 新建分组…</option></select></label>
 <label id="inlineGroup" hidden>新分组名称<input name="newGroup" maxlength="24" disabled placeholder="请输入分组名称"></label>`;
}
function bindGroupField(){
 const select=modal.querySelector('[name=group]'),entry=modal.querySelector('[name=newGroup]');
 select.onchange=()=>{
  const adding=!select.value;
  $('#inlineGroup').hidden=!adding;
  entry.disabled=!adding;
  entry.required=adding;
  if(adding)entry.focus();
 };
 entry.oninput=()=>entry.setCustomValidity('');
}
function groupCount(name){
 return listedAccounts().filter(a=>!name||a.group===name).length;
}
function groupMenu(){
 const items=['',...groups].map((g,i)=>{
  const selected=g===state.group;
  const tools=g&&g!==ungrouped?tool('renameGroup:'+(i-1),'重命名','edit')+button('deleteGroup:'+(i-1),'删除','','danger'):'';
  return `<div class="group-item"><button class="group-choice" aria-pressed="${selected}" data-go="group:${esc(g)}">
    ${selected?icon('check'):''}<span class="group-name" title="${esc(g)}">${esc(g||'全部分组')}</span><small>${groupCount(g)}</small></button>${tools}</div>`;
 }).join('');
 dialog('筛选和管理分组','<div class="group-list">'+items+'</div>'+
  (desktop?'':row('紧凑列表',toggle('pref:compact','紧凑列表',prefs.compact))),
  (desktop?'':button('demo','切换演示规模'))+
  (listedAccounts().length?button('moveGroup','批量改分组','edit','outline'):'')+
  button('createGroup','新建分组','plus','primary'));
}
function moveGroupPanel(){
 const all=orderedAccounts(),scope=new Set(batchSelection().map(a=>a.id)),chosen=new Set();
 const scoped=scope.size>0&&scope.size<all.length;
 const options=groups.map((g,i)=>`<option value="${i}">${esc(g)}</option>`).join('');
 const body=`<div id="moveGroupPanel">
  <div class="line move-search">
   <label class="search">${icon('search')}<input id="moveSearch" type="search" aria-label="搜索待移动账号" placeholder="搜索账号、尾号或分组"></label>
   ${scoped?'<select id="moveScope" aria-label="账号范围"><option value="filtered">当前列表</option><option value="all">全部账号</option></select>':''}
  </div>
  <div class="line move-controls"><label><input type="checkbox" id="moveAll">全选当前结果</label>
   <span class="spacer"></span><small id="moveCount" role="status"></small>
   <button class="link" id="moveReview" aria-pressed="false">只看已选</button><button class="link" id="moveClear">清空</button></div>
  <div id="moveRows"></div>
  <div class="line move-destination"><label for="moveTo">移至分组</label><select id="moveTo"><option value="">选择目标分组</option>${options}<option value="new">＋ 新建分组</option></select></div>
  <label class="search" id="moveNewName" hidden><input maxlength="24" placeholder="输入新分组名称" aria-label="新分组名称"></label>
  <small id="moveHint"></small>
 </div>`;
 dialog('批量改分组',body,button('filter','取消')+'<button id="moveSave" class="primary" disabled>确认移动</button>',desktop?groupMenu:false);
 const search=$('#moveSearch'),scopeInput=$('#moveScope'),list=$('#moveRows'),allBox=$('#moveAll');
 const dest=$('#moveTo'),newName=$('#moveNewName input'),save=$('#moveSave'),hint=$('#moveHint');
 const target=()=>dest.value==='new'?newName.value.trim():dest.value?groups[+dest.value]:'';
 const review=$('#moveReview'),clear=$('#moveClear');
 let visible=[],anchor=null,beforeReview=null;
 // Reuse the avatar nodes while searching and changing selection.
 list.innerHTML=all.map(a=>`<label class="move-person"><input type="checkbox" value="${a.id}">
  ${avatar(a)}<span><strong>${esc(a.name)}</strong><small>${esc(number(a))}${a.phoneNote?' · '+esc(a.phoneNote):''}</small></span>
  <small>${esc(a.group)}</small></label>`).join('');
 const rows=new Map(all.map((a,i)=>[a.id,list.children[i]]));
 const empty=document.createElement('div');
 empty.className='empty';empty.textContent='没有匹配的账号';
 function refresh(){
  const group=target(),creating=dest.value==='new';
  const count=visible.filter(a=>chosen.has(a.id)).length;
  const changed=all.filter(a=>chosen.has(a.id)&&a.group!==group);
  const error=creating&&group?validateGroup(group):'';
  allBox.checked=!!visible.length&&count===visible.length;
  allBox.indeterminate=count>0&&count<visible.length;
  allBox.disabled=!visible.length;
  $('#moveCount').textContent='已选 '+chosen.size+' 个'+(chosen.size>count?' · 隐藏 '+(chosen.size-count)+' 个':'');
  review.disabled=clear.disabled=!chosen.size;
  save.disabled=!group||!!error||!changed.length;
  save.textContent=save.disabled?'确认移动':'移动 '+changed.length+' 个账号';
  hint.textContent=error||(!chosen.size?'按住 Shift 点击可连续勾选，切换搜索结果会保留勾选。':
    !group?'请选择或新建目标分组。':!changed.length?'所选账号已在该组。':
    '将 '+changed.length+' 个账号移至「'+group+'」'+(chosen.size>changed.length?'，跳过已在该组的 '+(chosen.size-changed.length)+' 个。':'。'));
 }
 function render(scroll=0){
  anchor=null;
  const term=search.value.trim().toLowerCase();
  visible=all.filter(a=>(beforeReview?chosen.has(a.id):scopeInput?.value!=='filtered'||scope.has(a.id))&&
   [a.name,a.zone,a.tail,a.phoneNote,a.email,a.group].some(value=>(value||'').toLowerCase().includes(term)));
  list.replaceChildren(...(visible.length?visible.map(a=>rows.get(a.id)):[empty]));
  list.scrollTop=scroll;
  refresh();
 }
 function toggleReview(){
  const previous=beforeReview;
  beforeReview=previous?null:{query:search.value,scroll:list.scrollTop};
  search.value=previous?.query||'';
  search.placeholder=beforeReview?'在已选账号中搜索':'搜索账号、尾号或分组';
  if(scopeInput)scopeInput.hidden=!!beforeReview;
  review.setAttribute('aria-pressed',String(!!beforeReview));
  review.textContent=beforeReview?'返回列表':'只看已选';
  render(previous?.scroll);
 }
 function setChecked(items,checked){
  for(const a of items){
   chosen[checked?'add':'delete'](a.id);
   rows.get(a.id).firstElementChild.checked=checked;
  }
  if(beforeReview&&!chosen.size)toggleReview();
  else if(beforeReview&&!checked)render(list.scrollTop);
  else refresh();
 }
 search.oninput=()=>render();
 if(scopeInput)scopeInput.onchange=()=>render();
 review.onclick=toggleReview;
 list.onclick=e=>{
  if(e.target.type!=='checkbox')return;
  const i=visible.findIndex(a=>a.id===+e.target.value);
  const start=e.shiftKey&&anchor!==null?anchor:i;
  anchor=i;
  setChecked(visible.slice(Math.min(start,i),Math.max(start,i)+1),e.target.checked);
 };
 allBox.onchange=()=>{anchor=null;setChecked(visible,allBox.checked)};
 clear.onclick=()=>{anchor=null;setChecked(all,false)};
 dest.onchange=()=>{
  $('#moveNewName').hidden=dest.value!=='new';
  if(dest.value==='new')newName.focus();
  refresh();
 };
 newName.oninput=refresh;
 save.onclick=()=>{
  if(save.disabled)return;
  const group=target(),creating=dest.value==='new',ids=Array.from(chosen);
  const previous=new Map(all.filter(a=>chosen.has(a.id)&&a.group!==group).map(a=>[a.id,a.group]));
  const origin={group:state.group,filter:state.filter,selected:state.selected,tab:state.tab};
  const query=$('#search').value;
  const done=(count,token)=>{
   modal.close();
   if(state.group&&state.group!==group)state.group=group;
   if(!matched($('#search').value).some(a=>a.id===ids[0]))$('#search').value='';
   if(!batchSelection().some(a=>a.id===ids[0]))state.filter=0;
   state.selected=ids[0];state.tab=0;conceal();draw();
   $('#people [aria-pressed=true]')?.scrollIntoView({block:'nearest'});
   const restored=()=>{
    Object.assign(state,origin);$('#search').value=query;
    conceal();draw();
    $('#people [aria-pressed=true]')?.scrollIntoView({block:'nearest'});
    toast('已将 '+count+' 个账号恢复到原分组');
   };
   const undo=()=>{
    if(state.locked||modal.open)return;
    if(desktop)task(async()=>{
     await call('undoGroup',{token});
     if(ready)restored();
    });
    else{
     if(Array.from(previous).some(([id,old])=>accountById(id)?.group!==group||!groups.includes(old))){
      toast('账号或分组已变化，未撤销任何移动。');return;
     }
     for(const [id,old] of previous)accountById(id).group=old;
     if(creating&&!accounts.some(a=>a.group===group))modifyPreview('delete',group);
     restored();
    }
   };
   toast('已将 '+count+' 个账号移至「'+group+'」',count?undo:null,'撤销本次批量改分组',10000);
  };
  if(desktop)task(async()=>{
   save.disabled=true;
   try{
    const result=await call('moveGroup',{ids,group:creating?'':group,newGroup:creating?group:''});
    if(ready)done(result.changed,result.undo);
   }finally{save.disabled=false}
  });
  else{
   if(creating)modifyPreview('create','',group);
   for(const id of previous.keys())accountById(id).group=group;
   done(previous.size);
  }
 };
 render();search.focus();
}
function validateGroup(name,old){
 if(!name||name==='全部分组'||name.length>24)return '请输入 1 到 24 个字符的有效分组名。';
 if(groups.some(g=>g!==old&&g.toLowerCase()===name.toLowerCase()))return '分组名称已存在。';
 return '';
}
function modifyPreview(operation,old,name){
 if(operation==='create'){groups.splice(groups.indexOf(ungrouped),0,name);return}
 if(operation==='delete')groups.splice(groups.indexOf(old),1);
 else groups[groups.indexOf(old)]=name;
 for(const a of accounts)if(a.group===old)a.group=operation==='delete'?ungrouped:name;
}
function groupEditor(operation,index){
 const old=operation==='create'?'':groups[index];
 if(old===ungrouped||old===undefined)return;
 const deleting=operation==='delete';
 const title={create:'新建分组',rename:'重命名分组',delete:'删除分组'}[operation];
 const body=deleting?
  `<p class="group-help">确认删除「${esc(old)}」？该组的 ${groupCount(old)} 个账号将移到「未分组」，账号、备注和登录状态都会保留。</p>`:
  `<label>分组名称<input name="title" value="${esc(old)}" required maxlength="24" placeholder="例如：助理账号"></label>`;
 dialog(title,'<form class="group-form" id="groupEditor" autocomplete="off">'+body+'<p class="group-error" role="alert"></p></form>',
  button('filter','返回')+`<button type="submit" form="groupEditor" class="${deleting?'danger':'primary'}">${deleting?'确认删除':'保存'}</button>`);
 const formEl=$('#groupEditor'),input=formEl.querySelector('input');
 input?.select();
 formEl.onsubmit=e=>{
  e.preventDefault();
  const name=input?.value.trim()||'';
  const error=deleting?'':validateGroup(name,old);
  if(error){$('.group-error').textContent=error;input.focus();return}
  const finish=()=>{
   if(old&&state.group===old)state.group=deleting?'':name;
   draw();groupMenu();
  };
  if(desktop)task(async()=>{
   await call('group',{operation,old,name});
   finish();
  });
  else {modifyPreview(operation,old,name);finish()}
 };
}
function afterProfile(id){
 const account=accountById(id);
 if(state.group&&state.group!==account.group)state.group=account.group;
 if(!matched($('#search').value).includes(account))$('#search').value='';
 state.selected=id;
 modal.close();draw();
 $('#people [aria-pressed=true]')?.scrollIntoView({block:'nearest'});
}
