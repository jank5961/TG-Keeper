const samples=[
 ['香港主号','+852','1286','常用','home','ok'],
 ['英国备用','+44','3912','备用','spare','timeout'],
 ['工作账号','+65','6308','工作','office','ok'],
 ['美国备用','+1','7560','备用','','expired'],
 ['香港副号','+852','2719','常用','second','ok'],
 ['项目联络','+81','8461','工作','team','ok']
];
const statuses={ok:'登录正常',cached:'上次正常',timeout:'网络异常',proxy:'代理异常',expired:'登录失效',locked:'待解锁',limited:'请求受限',unknown:'待检测'};
if(!desktop)statuses.timeout='网络超时';
const modes=['手动运行','常驻托盘','定时检查'];
const ungrouped='未分组';
const groups=['常用','工作','备用',ungrouped];
const themeNames=['跟随系统','浅色','深色'];
const prefs={mode:2,days:15,theme:0,proxy:0,unlock:0,idle:0,compact:false,atLogin:false,backup:false,showAvatars:true,checkOnStart:true};
const avatarPrefKey='tg-keeper.preview.showAvatars';
try { prefs.showAvatars=localStorage.getItem(avatarPrefKey)!=='false'; }
catch { /* In restricted browsers this preference lasts for the current page only. */ }
const state={count:6,filter:0,group:'',selected:0,tab:0,shown:'',busy:[],securityPage:0,locked:false};
const dayMs=24*60*60*1000;
function sampleSessions(id){
 const now=Date.now();
 const list=[{id:0,current:true,name:'Windows · TG Keeper',icon:'screen',created:now-(id===2?18:72)*3600000}];
 if(id%6!==5)list.push({id:1,name:'iPhone · Telegram',icon:'phone',active:now-2*3600000});
 if(id%6===0||id%6===4)list.push({id:2,name:id%6===4?'Linux · 客户端':'Telegram Desktop',icon:'screen',active:now-26*3600000,muse:id===4});
 return list;
}
function sample(id) {
 const [name,zone,tail,group,alias,status]=samples[id]||['测试账号 '+String(id+1).padStart(2,'0'),'+44',String(9000+id),groups[id%3],'demo'+(id+1),['ok','ok','proxy','ok','locked'][id%5]];
 const success=Date.now()-[3,4319,58,23040,1390,2560][id%6]*60000;
 const attempt=status==='ok'?success:Date.now()-8*60000;
 return {id,name,zone,tail,group:groups.includes(group)?group:ungrouped,phoneNote:['香港卡 · 卡槽 1','英国保号卡','工作手机 · eSIM'][id]||'',email:alias?alias+'@example.com':'',status,muse:id===1||id===4||id%7===6,
   success,attempt,demoMessageAt:id===0?success:null,photoData:null,
   devices:sampleSessions(id),reminded:id!==2,
   events:[[status==='ok'?'检测通过':'检测结果 · '+statuses[status],date(attempt)],['安全通知 · 新设备登录','示例 · Telegram Desktop']]};
}
// The vault keeps signed-out profiles for re-login, so IDs may have gaps.
const accountById=id=>accounts.find(a=>a.id===id);
const selected=()=>accountById(state.selected);
const listedAccounts=()=>accounts.slice(0,state.count).filter(a=>a.status!=='signedOut');
const number=a=>a.zone+' •••• '+a.tail;
const single=a=>a.status==='ok'&&a.devices.length===1;
const unreadFilter=3;
const hasUnread=a=>a.status==='ok'&&a.official?.status==='ok'&&(a.official.hasNew||a.official.unread>0);
function stats(list){
 const buckets=[list,list.filter(a=>!['ok','cached'].includes(a.status)||single(a)),list.filter(a=>a.muse)];
 if(desktop)buckets[unreadFilter]=list.filter(hasUnread);
 return buckets;
}
const eligibleAt=a=>a.devices.find(d=>d.current).created+dayMs;
const canEnd=(a,d)=>!!d&&!d.current&&a.status==='ok'&&Date.now()>=eligibleAt(a);
function startLogin(a){
 a.status='ok';
 a.devices=a.devices.filter(d=>!d.current);
 a.devices.unshift({id:0,current:true,name:'Windows · TG Keeper',icon:'screen',created:Date.now()});
 a.reminded=false;
 check(a);
}
function orderedAccounts(){
 return listedAccounts().sort((a,b)=>(a.listPosition??a.id)-(b.listPosition??b.id));
}
function matched(query) {
 const term=query.toLowerCase().trim();
 return orderedAccounts().filter(a=>(!state.group||state.group===a.group)&&
 [a.name,a.zone,a.tail,a.email,a.phoneNote||'',a.group].some(s=>s.toLowerCase().includes(term)));
}
const two=x=>String(x).padStart(2,'0');
function date(ts) {
 const t=new Date(ts),today=new Date();
 return (t.toDateString()===today.toDateString()?'今天':two(t.getMonth()+1)+' 月 '+two(t.getDate())+' 日')+' '+two(t.getHours())+':'+two(t.getMinutes());
}
function nextCheck(a) {
 if(a.status==='expired')return '重新登录后';
 if(desktop){
  if(state.busy.includes(a.id))return '正在检测';
  if(a.status==='limited')return '稍后手动检测';
  if(prefs.interval){
   if(pausedSchedule)return '定期检测已暂停';
   const due=a.attempt+prefs.interval*dayMs;
   return due<=Date.now()?'待补检':date(due);
  }
  return prefs.checkOnStart?'下次启动时':'手动检测';
 }
 if(prefs.mode===0)return '手动检测';
 if(a.status==='locked')return '解锁后补检';
 if(a.status!=='ok')return '下次启动重试';
 const d=new Date(a.success);d.setDate(d.getDate()+prefs.days);
 return d.getTime()<Date.now()?'待补检':date(d);
}
function check(a) {
 a.attempt=Date.now();
 if(a.status==='ok')a.success=a.attempt;
 a.events.unshift(['本机模拟检测 · '+statuses[a.status],date(a.attempt)]);
}
const accounts=desktop?[]:Array.from({length:50},(_,i)=>sample(i));
if(desktop){state.count=0;prefs.mode=0}
