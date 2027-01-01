// Reorder only the visible slots. Account IDs stay stable even during a check.
(()=>{
 const list=$('#people');
 const rows=()=>Array.from(list.querySelectorAll('.person'));
 const idOf=row=>Number(row.dataset.go.split(':')[1]);
 let drag=null,blockClick=false;

 async function saveOrder(before,order){
  const positions=orderedAccounts().map(a=>a.listPosition??a.id);
  function apply(ids){
   const ranks=new Map(ids.map((key,i)=>[key,positions[i]]));
   for(const a of accounts)if(ranks.has(a.id))a.listPosition=ranks.get(a.id);
   drawList();
  }
  apply(order);
  if(!desktop)return true;
  let saved=false;
  await task(async()=>{
   try{await call('reorder',{order});saved=ready}
   catch(error){
    if(ready)apply(before);
    throw error;
   }
  });
  return saved;
 }

 async function move(visible,from,to,keyboard=false){
  if(from===to||to<0||to>=visible.length||state.locked||modal.open||desktop&&running)return;
  const before=orderedAccounts().map(a=>a.id);
  const slots=new Set(visible);
  const [id]=visible.splice(from,1);
  visible.splice(to,0,id);
  let index=0;
  const order=before.map(key=>slots.has(key)?visible[index++]:key);
  if(await saveOrder(before,order)){
   toast('已调整账号顺序',async()=>{
    if(drag||state.locked||modal.open||desktop&&running)return;
    const current=orderedAccounts();
    if(current.length!==order.length||current.some((a,i)=>a.id!==order[i])){
     toast('账号列表已变化，无法撤销');return;
    }
    if(await saveOrder(order,before)){
     toast('已恢复原顺序');
     list.querySelector('[data-go="select:'+id+'"]')?.scrollIntoView({block:'nearest'});
    }
   });
  }
  if(keyboard){
   const row=list.querySelector('[data-go="select:'+id+'"]');
   row?.focus({preventScroll:true});
   row?.scrollIntoView({block:'nearest'});
  }
 }

 list.addEventListener('keydown',e=>{
  const row=e.target.closest('.person');
  if(!row||drag||!e.altKey||!['ArrowUp','ArrowDown'].includes(e.key))return;
  e.preventDefault();
  const items=rows(),from=items.indexOf(row);
  move(items.map(idOf),from,from+(e.key==='ArrowUp'?-1:1),true);
 });
 list.addEventListener('pointerdown',e=>{
  if(!e.isPrimary||e.button!==0||drag)return;
  blockClick=false;
  const row=e.target.closest('.person');
  if(!row||!row.querySelector('.grip')||e.pointerType==='touch'&&!e.target.closest('.grip'))return;
  row.setPointerCapture(e.pointerId);
  drag={row,pointer:e.pointerId,start:e.clientY,scroll:list.scrollTop,active:false};
 });

 function paint(released=false){
  const d=drag;
  if(!d.row.isConnected||state.locked||modal.open)return finish(false);
  const {top,bottom,left,right}=list.getBoundingClientRect();
  const inside=d.x>=left&&d.x<=right&&d.y>=top&&d.y<=bottom;
  const edge=Math.min(42,list.clientHeight/5);
  const speed=inside?Math.max(0,d.y-bottom+edge)-Math.max(0,top+edge-d.y):0;
  const oldScroll=list.scrollTop;
  if(speed&&!released)list.scrollTop+=Math.sign(speed)*Math.ceil(Math.abs(speed)/3);
  const delta=d.y-d.start+list.scrollTop-d.scroll;
  const center=d.centers[d.from]+delta;
  let to=d.from;
  if(inside){
   while(to>0&&center<(d.centers[to-1]+d.centers[to])/2)to--;
   while(to<d.items.length-1&&center>(d.centers[to]+d.centers[to+1])/2)to++;
  }
  if(to!==d.to){
   d.to=to;
   d.items.forEach((row,i)=>{
    if(i!==d.from)row.style.transform=i>d.from&&i<=to?'translateY(-'+d.step+'px)':
      i<d.from&&i>=to?'translateY('+d.step+'px)':'';
   });
  }
  const dy=Math.max(d.min,Math.min(delta,d.max));
  d.row.style.transform='translateY('+dy+'px)';
  cancelAnimationFrame(d.frame);
  if(list.scrollTop!==oldScroll)d.frame=requestAnimationFrame(()=>paint());
 }
 list.addEventListener('pointermove',e=>{
  const d=drag;
  if(!d||e.pointerId!==d.pointer)return;
  if(!d.active){
   if(Math.abs(e.clientY-d.start)<6)return;
   d.active=blockClick=true;
   // Resolve offscreen row sizes before measuring drag targets.
   list.classList.add('sorting');
   d.items=rows();
   d.from=d.to=d.items.indexOf(d.row);
   d.centers=d.items.map(row=>row.offsetTop+row.offsetHeight/2);
   d.step=d.row.offsetHeight+parseFloat(getComputedStyle(d.row).marginBottom);
   d.min=d.items[0].offsetTop-d.row.offsetTop;
   d.max=d.items.at(-1).offsetTop+d.items.at(-1).offsetHeight-d.row.offsetTop-d.row.offsetHeight;
   d.row.classList.add('dragging');
  }
  d.x=e.clientX;d.y=e.clientY;
  paint();
 });
 function finish(save){
  const d=drag;
  drag=null;
  if(!d?.active)return;
  cancelAnimationFrame(d.frame);
  list.classList.remove('sorting');
  d.row.classList.remove('dragging');
  for(const row of d.items)row.style.transform='';
  // An interrupted return animation otherwise shifts the hit area of the next drag.
  for(const animation of list.getAnimations({subtree:true})){
   if(animation.transitionProperty==='transform'&&animation.effect?.target?.classList.contains('person'))animation.cancel();
  }
  if(save&&d.items.length===list.children.length&&d.items.every((row,i)=>row===list.children[i]))
   move(d.items.map(idOf),d.from,d.to);
  else list.scrollTop=d.scroll;
 }
 list.addEventListener('pointerup',e=>{
  if(e.pointerId!==drag?.pointer)return;
  const rect=list.getBoundingClientRect();
  const inside=e.clientX>=rect.left&&e.clientX<=rect.right&&e.clientY>=rect.top&&e.clientY<=rect.bottom;
  // A fast release can arrive before the last pointermove is delivered.
  if(inside&&drag.active){
   drag.x=e.clientX;drag.y=e.clientY;
   paint(true);
  }
  finish(inside);
 });
 for(const type of ['pointercancel','lostpointercapture']){
  document.addEventListener(type,e=>{if(drag?.pointer===e.pointerId)finish(false)});
 }
 list.addEventListener('click',e=>{
  if(blockClick&&e.detail){e.preventDefault();e.stopPropagation()}
 },true);
 window.addEventListener('blur',()=>finish(false));
 window.addEventListener('keydown',e=>{
  if(drag&&e.key==='Escape'){e.preventDefault();e.stopPropagation();finish(false)}
 },true);
})();
