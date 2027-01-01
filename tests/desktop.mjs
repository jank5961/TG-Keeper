import {chromium} from 'playwright-core';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
await mkdir('test-results',{recursive:true});
const html=execFileSync('.venv/Scripts/python.exe',['-X','utf8','-c',"from desktop import render;print(render('test'))"],{encoding:'utf8'});
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage({viewport:{width:1140,height:755}});
 const errors=[];
 page.setDefaultTimeout(3500);
 page.on('pageerror',e=>errors.push(e.message));
 page.on('request',r=>errors.push(r.url()));
 await page.setContent(html);
 await page.evaluate(()=>{
  const view={accounts:[],groups:['常用','工作','备用','未分组'],proxy:{type:'system'},prefs:{mode:0},appId:null};
  function sample(id){
   const time=Date.now();
   return {id,name:'测试账号 '+id,zone:'+',tail:'000'+id,hasPhone:id===1,group:'常用',status:'ok',email:'',muse:false,
    devices:[{id:1,current:true,created:time-90000000,name:'TG Keeper',icon:'screen'},
    {id:2,current:false,active:time,name:'测试设备',icon:'phone'}],success:time,attempt:time,events:[]};
  }
  window.loginStarts=[];
  window.pywebview={api:{request:async(token,cmd,p)=>{
   if(token!=='test')throw new Error('unexpected capability');
   if(cmd==='config')view.appId=p.id;
   if(cmd==='gate')return {setup:true};
   if(cmd==='diagnostics')return {limit:300,entries:[
    {id:1,time:Date.now(),code:'SESSION_REVOKED',operation:'手动检测',detail:'Telegram 已撤销本机登录'},
    {id:0,time:Date.now()-120000,code:'TIMEOUT',operation:'启动检测',detail:'连接超时或网络中断'},
    {id:0,time:Date.now()-150000,code:'OK',operation:'登录账号',detail:'成功'}]};
   if(cmd==='lock')return {hello:!!view.windowsHello};
   if(cmd==='helloStatus')return {status:'available'};
   if(cmd==='helloSet')view.windowsHello=p.enabled;
   if(cmd==='helloUnlock'&&window.cancelHello)return {error:'已取消 Windows Hello 验证。'};
   if(cmd==='helloPhone'&&view.windowsHello){
    window.phonePrompts=(window.phonePrompts||0)+1;
    return {ticket:'mock-'+window.phonePrompts,validMs:window.shortWait?500:10000};
   }
   if(cmd==='cancelPhone')return {};
   if(cmd==='displayPhone'){
    if(!document.hasFocus()||document.hidden)throw new Error('phone requested in background');
    window.phoneDisplays=(window.phoneDisplays||0)+1;
    return {number:'+10000001',seen:Date.now()};
   }
   if(cmd==='unlock'&&p.password!=='test-pass')return {error:'应用密码错误。'};
   if(cmd==='revealPhone')return p.id===1&&p.password==='test-pass'?{number:'+10000001',seen:Date.now()}:{error:'查看密码错误。'};
   if(cmd==='begin'){
    window.loginStarts.push(p.method);
    return p.method==='qr'?{step:'qr',image:'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=='}:{step:'code'};
   }
   if(cmd==='finish'){
    if(p.value==='wrong-code')return {step:'code',retry:'登录码不正确，请核对后重新输入。'};
    if(p.value===undefined||p.value==='test-code')return {step:'password'};
    if(p.value==='wrong-pass')return {step:'password',retry:'两步验证密码错误，请重新输入。'};
    if(p.value!=='correct-pass')throw new Error('unexpected login input');
    const index=view.accounts.length;
    view.accounts.push(sample(index));
    return {step:'connected',view:structuredClone(view),index}
   }
   if(cmd==='check'){
    const checked=Date.now();
    view.accounts[p.id].official=window.noNotifications?{status:'unavailable',checked}:
     {status:'ok',unread:p.id===1?2:0,latest:checked-60000,checked};
    if(!p.partial)throw new Error('expected one-account update');
    return {updates:[structuredClone(view.accounts[p.id])]};
   }
   if(cmd==='profile'){
    if(!p.group){view.groups.splice(-1,0,p.newGroup);p.group=p.newGroup}
    Object.assign(view.accounts[p.id],p);
   }
   if(cmd==='group'){
    if(p.operation==='create')view.groups.splice(-1,0,p.name);
    else{
     const i=view.groups.indexOf(p.old);
     if(p.operation==='delete')view.groups.splice(i,1);else view.groups[i]=p.name;
     for(const account of view.accounts)if(account.group===p.old)account.group=p.operation==='delete'?'未分组':p.name;
    }
   }
   if(cmd==='prefs')Object.assign(view.prefs,p);
   if(cmd==='tag')view.accounts[p.id].devices[1].muse=true;
   if(cmd==='end'&&p.target.ack)view.accounts[p.id].devices.splice(1);
   if(cmd==='logoutHere'){
    if(window.failLogout)return {error:'模拟退出失败'};
    const a=view.accounts[p.id];
    if(p.device!==1||p.created!==a.devices[0].created||p.count!==a.devices.length||p.lastDeviceAck!==(p.id===1)||!p.confirmed)
     throw new Error('unexpected logout target');
    Object.assign(a,{status:'signedOut',devices:[]});
   }
   return {view:structuredClone({...view,hasProfiles:!!view.accounts.length,accounts:view.accounts.filter(a=>a.status!=='signedOut')})};
  }}};
  window.dispatchEvent(new Event('pywebviewready'));
 });
 const loc=s=>page.locator(s);
 const click=k=>loc('[data-go="'+k+'"]:visible').last().click();
 const submit=()=>loc('[form=localForm]').click();
 const enter=async(password,confirm)=>{
  await loc('#gateForm [name=password]').fill(password);
  if(confirm!==undefined)await loc('#gateForm [name=confirm]').fill(confirm);
  await loc('#gateForm button[type=submit]').click();
 };
 await loc('#gateForm').waitFor();
 assert.equal(await loc('#desk').isVisible(),false);
 await page.screenshot({path:'test-results/password-setup.png'});
 await enter('test-pass','mismatch');
 assert.match(await loc('.gate-error').innerText(),/不一致/);
 await enter('test-pass','test-pass');
 await loc('#startLocal').waitFor();await page.screenshot({path:'test-results/local.png'});
 const colorScheme=()=>page.evaluate(()=>getComputedStyle(document.documentElement).colorScheme);
 for(const system of ['light','dark']){
  const opposite=system==='light'?'dark':'light';
  await page.emulateMedia({colorScheme:system});
  assert.equal(await colorScheme(),system);
  await click('theme');assert.equal(await colorScheme(),opposite);
  await click('theme');assert.equal(await colorScheme(),system);
  await click('settings');
  await click('theme:2');assert.equal(await colorScheme(),'dark');
  await click('theme:1');assert.equal(await colorScheme(),'light');
  await click('theme:0');assert.equal(await colorScheme(),system);
  assert.equal(await loc('[data-go="theme:0"]').getAttribute('aria-pressed'),'true');
  await click('close');
 }
 await page.emulateMedia({colorScheme:'light'});
 assert.equal(await loc('.keeper-mark').evaluateAll(images=>images.every(i=>i.naturalWidth>0)&&images.length>=2),true);
 await click('proxy');await click('close');
 await loc('#modal').waitFor({state:'hidden'});
 await click('settings');await click('config');
 await loc('[name=hash]').fill('discard');
 await loc('#modal header [data-go=close]').click();
 await loc('#settingsGrid').waitFor();
 await click('config');assert.equal(await loc('[name=hash]').inputValue(),'');
 await click('close');await loc('#settingsGrid').waitFor();
 await click('proxy');await page.keyboard.press('Escape');await loc('#settingsGrid').waitFor();
 await click('proxy');await submit();await loc('#settingsGrid').waitFor();
 await page.keyboard.press('Escape');await loc('#modal').waitFor({state:'hidden'});
 await click('config');await loc('[name=id]').fill('123');await loc('[name=hash]').fill('a'.repeat(32));await submit();
 const loginInput=loc('#localForm [name=value]');
 const checkRetry=async(value,message)=>{
  await loginInput.fill(value);await submit();
  assert.match(await loc('.alert').innerText(),message);
  assert.equal(await loginInput.inputValue(),'');
  assert.ok(await loginInput.evaluate(el=>el===document.activeElement));
  assert.equal(await loc('[form=localForm]').innerText(),'重新验证');
 };
 for(let i=0;i<2;i++){
  await click('add');
  if(i===0){
   await click('phone');await loc('[name=phone]').fill('+10001234');await submit();
   await checkRetry('wrong-code',/登录码不正确/);
   await loginInput.fill('test-code');await submit();
  }else{
   await click('qr');await loc('#qr').waitFor();
  }
  await loginInput.waitFor();
  assert.equal(await loc('#dialogTitle').innerText(),'两步验证');
  await checkRetry('wrong-pass',/两步验证密码错误/);
  await loginInput.fill('correct-pass');await submit();
  assert.equal(await loc('.identity h2').innerText(),'测试账号 '+i);
  assert.equal(await loc('#people .new').count(),i);
  assert.match(await loc('.official').innerText(),i?/2 条未读/:/暂无未读/);
  assert.match(await loc('.official').innerText(),/最近一条/);
 }
 assert.equal(await loc('[data-go="select:1"] .new').innerText(),'官方 2');
 await page.screenshot({path:'test-results/official.png'});
 await click('tab:2');
 assert.match(await loc('.official').innerText(),/2 条未读/);
 await page.evaluate(()=>window.noNotifications=true);
 await click('check');
 assert.match(await loc('.official').innerText(),/暂时无法查询/);
 assert.equal(await loc('#people .new').count(),0);
 await page.evaluate(()=>window.noNotifications=false);
 await click('tab:0');
 assert.deepEqual(await page.evaluate(()=>window.loginStarts),['phone','qr']);
 await click('select:0');await click('revealPhone');
 await loc('[data-go=syncPhone]').waitFor();await click('close');
 await click('select:1');await click('revealPhone');
 await loc('[name=password]').fill('wrong');await submit();
 assert.match(await loc('.alert').innerText(),/错误/);
 assert.equal(await loc('[name=password]').inputValue(),'');
 assert.equal(await loc('#fullPhone').count(),0);
 await loc('[name=password]').fill('test-pass');await submit();
 assert.equal(await loc('#fullPhone').innerText(),'+10000001');
 await page.evaluate(()=>window.dispatchEvent(new Event('blur')));
 await loc('#fullPhone').waitFor({state:'detached'});
 assert.ok(!(await page.content()).includes('+10000001'));
 await click('revealPhone');await loc('[name=password]').fill('test-pass');await submit();
 await loc('#fullPhone').waitFor();
 await loc('#fullPhone').waitFor({state:'detached',timeout:17000});
 await click('settings');await click('helloSettings');
 await loc('#localForm [name=password]').waitFor();
 await page.screenshot({path:'test-results/hello-settings.png'});
 await loc('#localForm [name=password]').fill('test-pass');await submit();
 await loc('#settingsGrid').waitFor();await click('close');
 await loc('#modal').waitFor({state:'hidden'});
 await page.keyboard.press('Control+Shift+L');
 await loc('#helloUnlock').waitFor();
 await page.screenshot({path:'test-results/hello-lock.png'});
 await page.evaluate(()=>window.cancelHello=true);
 await loc('#helloUnlock').click();
 assert.match(await loc('.gate-error').innerText(),/取消/);
 assert.equal(await loc('#desk').isVisible(),false);
 await enter('test-pass');
 await click('lock');
 await page.evaluate(()=>window.cancelHello=false);
 await loc('#helloUnlock').click();
 await click('select:1');await click('revealPhone');
 // Reproduce the Hello result arriving before its native window yields focus.
 await page.evaluate(()=>{
  document.hasFocus=()=>!window.promptOwnsFocus;
  window.promptOwnsFocus=true;
 });
 await loc('.hello-alt').click();
 await loc('#phoneWait').waitFor();
 await page.evaluate(()=>window.dispatchEvent(new Event('blur')));
 await page.waitForTimeout(400);
 assert.equal(await loc('#fullPhone').count(),0);
 assert.equal(await page.evaluate(()=>window.phoneDisplays||0),0);
 await page.evaluate(()=>{window.promptOwnsFocus=false;window.dispatchEvent(new Event('focus'))});
 assert.equal(await loc('#fullPhone').innerText(),'+10000001');
 assert.deepEqual(await page.evaluate(()=>[window.phonePrompts,window.phoneDisplays]),[1,1]);
 await page.evaluate(()=>window.dispatchEvent(new Event('blur')));
 await loc('#fullPhone').waitFor({state:'detached'});
 await click('revealPhone');
 await page.evaluate(()=>window.promptOwnsFocus=true);
 await loc('.hello-alt').click();await loc('#phoneWait').waitFor();
 await click('close');
 await page.evaluate(()=>window.promptOwnsFocus=false);
 await page.waitForTimeout(400);
 assert.equal(await loc('#fullPhone').count(),0);
 await click('revealPhone');
 await page.evaluate(()=>{window.shortWait=true;window.promptOwnsFocus=true});
 await loc('.hello-alt').click();
 await loc('.alert').filter({hasText:'已超过等待时间'}).waitFor();
 assert.equal(await page.evaluate(()=>window.phoneDisplays),1);
 await page.evaluate(()=>{delete document.hasFocus;window.shortWait=false});
 await loc('.hello-alt').click();
 assert.equal(await loc('#fullPhone').innerText(),'+10000001');
 await click('close');
 await click('settings');await click('helloSettings');
 await loc('#localForm [name=password]').fill('test-pass');await submit();
 await loc('#settingsGrid').waitFor();await click('close');
 await loc('#modal').waitFor({state:'hidden'});
 await click('select:0');await click('tab:2');
 assert.match(await loc('.panel:not(.official)').innerText(),/本机登录与检查记录/);
 await click('accountLogs');await loc('#logEntries').waitFor();
 assert.equal(await loc('#logAccount').inputValue(),'0');
 assert.equal(await loc('#logEntries article').count(),2);
 await loc('#logErrors').check();
 assert.equal(await loc('#logEntries code').innerText(),'TIMEOUT');
 await loc('#logAccount').selectOption('');
 await loc('#refreshLogs').click();
 assert.equal(await loc('#logEntries article').count(),2);
 assert.equal(await loc('#logEntries code').first().innerText(),'SESSION_REVOKED');
 assert.equal(await loc('#logCode option').count(),3);
 await page.screenshot({path:'test-results/diagnostics.png'});
 await loc('#logCode').selectOption('SESSION_REVOKED');
 await loc('#refreshLogs').click();
 assert.equal(await loc('#logCode').inputValue(),'SESSION_REVOKED');
 assert.equal(await loc('#logEntries code').innerText(),'SESSION_REVOKED');
 await loc('#logAccount').selectOption('0');
 assert.equal(await loc('#logCode').inputValue(),'');
 assert.equal(await loc('#logEntries code').innerText(),'TIMEOUT');
 await loc('#logErrors').uncheck();
 assert.ok(await loc('#logCode').isHidden());
 assert.equal(await loc('#logEntries article').count(),2);
 await click('close');await loc('#modal').waitFor({state:'hidden'});
 await click('select:1');
 await click('museHelp');assert.match(await loc('#modal').innerText(),/单独授权/);
 await page.screenshot({path:'test-results/muse-guide.png'});
 await click('museDevices');assert.equal(await loc('.session').count(),2);
 await click('tab:0');
 await click('settings');await click('local:compact');
 assert.equal(await loc('[data-go="local:checkOnStart"]').getAttribute('aria-checked'),'true');
 await click('local:checkOnStart');
 assert.equal(await loc('[data-go="local:checkOnStart"]').getAttribute('aria-checked'),'false');
 await click('close');
 await click('batch');await click('edit');await loc('[name=email]').fill('abc@example.org');
 await loc('[name=phoneNote]').fill('香港卡 · 卡槽 2');await loc('[name=group]').selectOption('');
 await loc('[name=newGroup]').fill('助理账号');await page.screenshot({path:'test-results/profile-note.png'});await submit();
 assert.equal(await loc('.phone-note').innerText(),'香港卡 · 卡槽 2');
 await loc('#search').fill('卡槽 2');assert.equal(await loc('.person').count(),1);
 await loc('#search').fill('');await click('filter');await page.screenshot({path:'test-results/custom-groups.png'});
 await click('createGroup');await loc('[name=title]').fill('工作');await loc('[form=groupEditor]').click();
 assert.match(await loc('.group-error').innerText(),/已存在/);
 await loc('[name=title]').fill('独立组');await loc('[form=groupEditor]').click();
 await click('group:助理账号');assert.equal(await loc('.person').count(),1);
 await click('filter');await click('renameGroup:3');await loc('[name=title]').fill('助理: 手机卡');
 await loc('[form=groupEditor]').click();await click('close');assert.match(await loc('#activeFilter').innerText(),/助理: 手机卡/);
 await click('filter');await click('deleteGroup:3');await loc('[form=groupEditor]').click();await click('close');
 await click('select:1');assert.match(await loc('.identity').innerText(),/未分组/);
 assert.equal(await loc('#people .new').innerText(),'官方 2','Batch check restores the official badge after a failed query');
 await click('mail');assert.equal(await loc('.email').innerText(),'abc@example.org');
 await click('tab:1');await click('tag:2');await click('remove:2');
 await loc('#acceptRisk').check();await click('confirm:2');
 assert.equal(await loc('.session').count(),1);
 await click('logoutHere');
 assert.ok(await loc('#confirmLogoutHere').isDisabled());
 await page.screenshot({path:'test-results/logout-last-device.png'});
 await click('close');assert.equal(await loc('.session').count(),1);
 await click('logoutHere');await loc('#lastDeviceAck').check();
 await page.evaluate(()=>window.failLogout=true);
 await loc('#confirmLogoutHere').click();
 await loc('#modal .alert').filter({hasText:'模拟退出失败'}).waitFor();
 assert.equal(await loc('.person[aria-pressed=true]').getAttribute('data-go'),'select:1');
 assert.equal(await loc('.person').count(),2);
 await page.evaluate(()=>window.failLogout=false);
 await loc('#confirmLogoutHere').click();
 await loc('#modal').waitFor({state:'hidden'});
 assert.equal(await loc('.person').count(),1);
 assert.equal(await loc('[data-go="select:1"]').count(),0);
 assert.match(await loc('#toast').innerText(),/尾号 0001/);
 assert.match(await loc('.identity').innerText(),/测试账号 0/);
 assert.equal(await loc('[data-go=readOfficial]').count(),1);
 await click('select:0');await click('tab:1');
 assert.equal(await loc('.session').count(),2);
 await page.screenshot({path:'test-results/logout-here.png'});
 await click('lock');
 await loc('#gateForm').waitFor();
 assert.equal(await loc('#desk').isVisible(),false);
 assert.equal(await loc('.person').count(),0);
 assert.ok(!(await page.content()).includes('abc@example.org'));
 await page.screenshot({path:'test-results/password-lock.png'});
 await enter('incorrect');
 assert.match(await loc('.gate-error').innerText(),/错误/);
 assert.equal(await loc('#gateForm [name=password]').inputValue(),'');
 await enter('test-pass');
 await loc('.identity').waitFor();
 assert.equal(await loc('.person').count(),1);
 await click('tab:1');await click('logoutHere');
 await loc('#confirmLogoutHere').click();
 await loc('#startLocal').waitFor();
 assert.equal(await loc('.person,.identity,.session').count(),0);
 assert.equal(await loc('#startLocal').getAttribute('data-go'),'add');
 assert.equal(await loc('#batch').isDisabled(),true);
 await page.screenshot({path:'test-results/logout-empty.png'});
 await click('settings');await click('changePassword');
 await loc('[name=current]').fill('test-pass');
 await loc('[name=new]').fill('changed-pass');await loc('[name=confirm]').fill('changed-pass');await submit();
 await loc('#settingsGrid').waitFor();await click('close');
 await loc('#modal').waitFor({state:'hidden'});
 // The unread tab is scoped to the current results. Reading never opens a second account.
 await page.goto('about:blank');await page.setContent(html);
 await page.evaluate(()=>{
  const accounts=Array.from({length:105},(_,i)=>({
   id:i*2,name:'测试账号 '+(i+1),group:i===0?'工作':'常用',zone:'+86',tail:String(2000+i),
   status:i===3?'timeout':'ok',devices:[{id:0,current:true,created:Date.now()-90000000,name:'TG Keeper',icon:'screen'}],
   email:'',muse:true,events:[],success:Date.now(),attempt:Date.now(),
   official:i===1?{status:'ok',top:12,hasNew:true,unread:null}:{status:'ok',top:12,unread:i<4?4:0}
  }));
  const view={accounts,groups:['常用','工作','未分组'],prefs:{checkOnStart:false},appId:1234,proxy:{type:'system'}};
  window.reads=[];
  window.pywebview={api:{request:async(token,cmd,p)=>{
   if(cmd==='gate')return {setup:false};
   if(cmd==='unlock')return {view:structuredClone(view)};
   if(cmd==='readOfficial'){
    window.reads.push(p.id);
    if(window.readFailed)return {error:'读取失败'};
    return {messages:[{time:Date.now(),text:'模拟通知'}],latestId:12};
   }
   if(cmd==='seenOfficial'){
    if(window.seenFailed)return {error:'保存失败'};
    return {summary:{status:'ok',top:12,unread:0}};
   }
   if(cmd==='closeOfficial')return {};
   throw Error('unexpected request '+cmd);
  }}};
  window.dispatchEvent(new Event('pywebviewready'));
 });
 await enter('test-pass');
 const unreadCount=()=>loc('#filters [data-go="filter:3"] small').innerText();
 await loc('.identity').waitFor();
 assert.equal(await unreadCount(),'3');
 assert.ok(await loc('#filters,aside header').evaluateAll(els=>els.every(el=>el.scrollWidth<=el.clientWidth+1)));
 // Clearing a search restores the original buttons, including rows outside the viewport.
 const lastRow=await loc('.person').last().elementHandle();
 await loc('#search').fill('2000');
 assert.equal(await loc('.person').count(),1);
 assert.equal(await lastRow.evaluate(row=>row.isConnected),false);
 await loc('#search').fill('');
 assert.equal(await loc('.person').count(),105);
 assert.ok(await lastRow.evaluate(row=>row===document.querySelector('#people').lastElementChild));
 await lastRow.dispose();
 await click('filter:3');
 assert.equal(await loc('.person').count(),3);
 assert.deepEqual(await page.evaluate(()=>window.reads),[]);
 await click('filter');await click('group:常用');
 assert.equal(await unreadCount(),'2');
 await loc('#search').fill('2001');
 assert.equal(await unreadCount(),'1');
 assert.match(await loc('.person').innerText(),/新通知/);
 await page.evaluate(()=>window.readFailed=true);
 await click('readOfficial');await loc('#noticeFeed').filter({hasText:'读取失败'}).waitFor();
 await click('close');assert.equal(await unreadCount(),'1');
 await page.evaluate(()=>{window.readFailed=false;window.seenFailed=true});
 await click('readOfficial');await loc('.alert').filter({hasText:'未能保存'}).waitFor();
 await click('close');assert.equal(await unreadCount(),'1');
 await page.evaluate(()=>window.seenFailed=false);
 await loc('#search').fill('');
 await click('readOfficial');await loc('#noticeFeed article').waitFor();
 assert.equal(await unreadCount(),'1');
 await loc('#reloadNotices').click();await loc('#reloadNotices:enabled').waitFor();
 assert.deepEqual(await page.evaluate(()=>window.reads),[2,2,2,2]);
 await page.keyboard.press('Escape');await loc('#noticeReader').waitFor({state:'detached'});
 assert.equal(await loc('.identity h2').innerText(),'测试账号 3');
 assert.deepEqual(await page.evaluate(()=>window.reads),[2,2,2,2]);
 await loc('#search').fill('2002');
 await click('readOfficial');await loc('#noticeFeed article').waitFor();await click('close');
 await loc('.unread-empty').waitFor();
 await click('filter:0');
 assert.equal(await loc('#search').inputValue(),'2002');
 assert.match(await loc('#activeFilter').innerText(),/常用/);
 assert.equal(await loc('.person').count(),1);
 for(const mode of ['on','off','stop']){
  await page.goto('about:blank');await page.setContent(html);
  await page.evaluate(mode=>{
   const accounts=['cached','expired','limited','timeout'].map((status,id)=>({
    id,status,name:'账号 '+id,group:'常用',zone:'+',tail:'001'+id,devices:[],email:'',events:[],success:Date.now(),attempt:Date.now()
   }));
   if(mode==='off'){
    accounts.forEach(a=>a.id=a.id*2+1);
    accounts[1].loginIssue='Telegram 已撤销本机登录（SESSION_REVOKED）';
   }
   const view={accounts,prefs:{checkOnStart:mode!=='off',checkUpdatesOnStart:mode==='on',interval:mode==='stop'?7:0},appId:1234,proxy:{type:'system'}};
   window.releaseChecks=0;
   if(mode==='off')Object.assign(view,{portable:true,dataDir:'D:\\TG Keeper\\local-data',backupDir:'D:\\TG Keeper\\local-data\\资料备份'});
   window.calls=[];
   window.pywebview={api:{request:async(token,cmd,p)=>{
    if(cmd==='gate')return {setup:false,portable:view.portable};
    if(cmd==='updateStartup'){
     window.releaseChecks++;
     return {available:'0.4.3',prerelease:true};
    }
    if(cmd==='prefs')Object.assign(view.prefs,p);
    if(cmd==='updateInfo')return {version:'0.3.1',notes:['模拟记录'],repository:window.offline?'':'example/test',localUpdates:!window.previewCheck,
     ...(window.updateReady?{pendingVersion:'0.4.0',undoToken:'reopened'}:{})};
    if(cmd==='updateLocal'){
     if(window.localCase==='cancel')return {cancelled:true};
     if(window.localCase==='failed')return {error:'签名验证失败'};
     if(window.localCase==='old')return {version:'0.3.0',newer:false};
     const notes=window.localCase==='verifyOnly'?'离线版本\n<img src="bad">':'支持离线校验更新包。\n便携版升级后，可在退出前撤销本次更新。';
     return {version:'0.5.0',newer:true,notes,name:'TG-Keeper-0.5.0-x64-portable.zip',
      size:10485760,installToken:window.localCase==='verifyOnly'?null:'local-once'};
    }
    if(cmd==='updateOpen'){window.pageRequest=p;return {}}
    if(cmd==='updateCheck'&&window.previewCheck){
     if(window.previewCheck==='failed')return {error:'网络连接失败'};
     return {version:window.previewCheck,newer:window.previewCheck==='0.4.0',prerelease:true,previewOnly:true};
    }
    if(cmd==='updateCheck')return {version:'0.4.0',newer:true,notes:window.secondCheck?'支持便携版独立安装。\n启动时自动校验程序文件，损坏时可回到上一版。':'模拟版本\n<img src="bad">',token:'verified',name:'TG-Keeper-0.4.0-x64-portable.zip',size:10485760};
    if(cmd==='updateDownload'){
     if(p.confirmed!==true||p.token!=='verified')throw Error('missing confirmation');
     return {path:'D:\\Downloads\\TG-Keeper-0.4.0-x64-portable.zip',installToken:'install-once'};
    }
    if(cmd==='updateInstall'){
     if(p.confirmed!==true||p.token!==(window.offline?'local-once':'install-once'))throw Error('missing install confirmation');
     window.updateReady=true;
     return {staged:true,pendingVersion:window.offline?'0.5.0':'0.4.0',undoToken:'initial'};
    }
    if(cmd==='updateUndo'){
     if(!window.updateReady||!p.confirmed||p.token!=='reopened')throw Error('missing undo confirmation');
     window.updateReady=false;
     return {undone:true};
    }
    if(cmd==='updateCancel')return {};
    if(cmd==='unlock'&&p.password!=='test-pass')return {error:'应用密码错误。'};
    if(cmd==='reorder'){
     if(p.order.join(',')!=='3,1,5,7')throw new Error('wrong visible account IDs');
     return {};
    }
    if(cmd==='startupCheck'){
     window.calls.push(p.id);
     if(!p.partial)throw new Error('expected partial startup result');
     if(mode==='stop')return new Promise(resolve=>window.cancelJob=()=>resolve({skipped:true}));
     if(p.id===3)window.unchangedPanel=document.querySelector('.profile-fields');
     accounts[p.id].status='ok';
     accounts[p.id].devices=[{current:true,created:Date.now(),name:'TG Keeper',icon:'screen'}];
     return {updates:[structuredClone(accounts[p.id])]};
    }
    if(cmd==='stopStartup')window.cancelJob();
    return {view:structuredClone(view)};
   }}};
   window.dispatchEvent(new Event('pywebviewready'));
   window.dispatchEvent(new Event('pywebviewready'));
  },mode);
  await loc('#gateForm').waitFor();
  assert.equal((await loc('.gate-brand').innerText()).includes('便携模式'),mode==='off');
  await enter('incorrect');
  assert.equal(await page.evaluate(()=>window.releaseChecks),0);
  assert.deepEqual(await page.evaluate(()=>window.calls),[]);
  assert.equal(await loc('.person').count(),0);
  await enter('test-pass');
  await loc('.identity').waitFor();
  if(mode==='off'){
   assert.match(await loc('.toolbar h1').innerText(),/便携/);
   await click('settings');
   assert.match(await loc('#settingsGrid').innerText(),/便携模式/);
   await page.evaluate(()=>window.previewCheck='0.4.0');
   await click('updates');
   assert.ok(await loc('#localRelease').isHidden());
   for(const [version,expected] of [['0.4.0',/发现新版本.*测试版 0\.4\.0/s],['0.3.1',/已是最新版本/],['0.3.0',/本机版本较新/],['failed',/网络连接失败/]]){
    await page.evaluate(v=>window.previewCheck=v,version);
    await loc('#checkRelease').click();
    assert.match(await loc('#modal').innerText(),expected);
    assert.equal(await loc('#checkRelease').innerText(),'检查更新');
    if(version==='0.4.0')await page.screenshot({path:'test-results/github-update.png'});
   }
   await loc('#openRelease').click();
   assert.deepEqual(await page.evaluate(()=>window.pageRequest),{confirmed:true});
   await click('close');await loc('#settingsGrid').waitFor();
   await page.evaluate(()=>window.previewCheck=null);
   await click('updates');await loc('#checkRelease').click();
   assert.match(await loc('#releaseNotes').innerText(),/0\.4\.0/);
   assert.equal(await loc('#releaseNotes img').count(),0);
   assert.match(await loc('#updateStatus').innerText(),/签名已验证/);
   await click('close');await loc('#settingsGrid').waitFor();
   await page.evaluate(()=>window.secondCheck=true);
   await click('updates');await loc('#checkRelease').click();
   await loc('#checkRelease').click();
   assert.match(await loc('#updateStatus').innerText(),/已保存更新包/);
   assert.match(await loc('#checkRelease').innerText(),/确认安装便携版/);
   await page.screenshot({path:'test-results/portable-update-confirm.png'});
   await loc('#checkRelease').click();
   assert.match(await loc('#updateStatus').innerText(),/自检通过/);
   assert.ok(await loc('#checkRelease').isHidden());
   await loc('#undoUpdate').click();
   assert.equal(await loc('#undoUpdate').innerText(),'确认撤销');
   await click('close');await loc('#settingsGrid').waitFor();
   await click('updates');
   assert.match(await loc('#updateStatus').innerText(),/0\.4\.0 自检通过/);
   assert.equal(await loc('#undoUpdate').innerText(),'撤销本次更新');
   await page.screenshot({path:'test-results/portable-update-pending.png'});
   await loc('#undoUpdate').click();
   assert.equal(await page.evaluate(()=>window.updateReady),true);
   await loc('#undoUpdate').click();
   await loc('#checkRelease').waitFor();
   assert.match(await loc('#updateStatus').innerText(),/已撤销/);
   assert.equal(await page.evaluate(()=>window.updateReady),false);
   await click('close');await loc('#settingsGrid').waitFor();
   await page.evaluate(()=>window.offline=true);
   await click('updates');
   assert.ok(await loc('#checkRelease').isHidden());
   for(const [value,selector,message] of [
    ['cancel','#updateStatus',/不会连接 GitHub/],['failed','#modal .alert',/签名验证失败/],
    ['old','#updateStatus',/无需更新/],['verifyOnly','#updateStatus',/源码版仅校验/]
   ]){
    await page.evaluate(value=>window.localCase=value,value);
    await loc('#localRelease').click();
    await loc(selector).filter({hasText:message}).waitFor();
    assert.ok(await loc('#checkRelease').isHidden());
    assert.equal(await loc('#releaseNotes img').count(),0);
   }
   await page.evaluate(()=>window.localCase='valid');
   await loc('#localRelease').click();
   await loc('#checkRelease').waitFor();
   assert.equal(await loc('#releaseNotes img').count(),0);
   assert.match(await loc('#updateStatus').innerText(),/本地签名和文件已验证/);
   assert.equal(await page.evaluate(()=>window.updateReady),false);
   await page.screenshot({path:'test-results/offline-update.png'});
   await loc('#checkRelease').click();
   await loc('#undoUpdate').waitFor();
   assert.match(await loc('#updateStatus').innerText(),/0\.5\.0 自检通过/);
   assert.ok(await loc('#localRelease').isHidden());
   await click('close');await loc('#settingsGrid').waitFor();
   await click('storage');
   await loc('#activeVault').waitFor();
   assert.match(await loc('#activeVault').innerText(),/local-data\\accounts\.vault/);
   assert.equal(await loc('[data-go="storagePick"]').count(),0);
   await loc('[data-go="storageEnhance"]').waitFor();
   await page.screenshot({path:'test-results/portable-settings.png'});
   await click('close');await loc('#settingsGrid').waitFor();await click('close');
  }
  if(mode==='stop'){
   await click('select:3');await click('stopStartup');
  }
  await loc('#startupBar').waitFor({state:'hidden'});
  assert.equal(await page.evaluate(()=>window.releaseChecks),mode==='on'?1:0);
  assert.equal(await loc('#updateBadge').isVisible(),mode==='on');
  assert.deepEqual(await page.evaluate(()=>window.calls),mode==='on'?[0,3]:mode==='stop'?[0]:[]);
  if(mode==='on'){
   assert.equal(await page.evaluate(()=>window.unchangedPanel?.isConnected),true);
   assert.equal(await loc('.identity [data-go=check]').isEnabled(),true);
   assert.equal(await loc('#batch').isEnabled(),true);
   assert.equal(await loc('[data-go="select:3"] .dot.ok').count(),1);
   await page.screenshot({path:'test-results/update-badge.png'});
   await click('settings');
   assert.match(await loc('.version-label').innerText(),/测试版 0\.4\.3/);
   await click('updates');
   assert.match(await loc('#availableUpdate').innerText(),/0\.4\.3/);
   await loc('#autoUpdateCheck').click();
   await loc('#autoUpdateCheck[aria-checked=false]').waitFor();
   assert.ok(await loc('#availableUpdate').isHidden());
   assert.ok(await loc('#updateBadge').isHidden());
   await click('close');await loc('#settingsGrid').waitFor();await click('close');
  }
  if(mode==='off'){
   assert.match(await loc('.identity').innerText(),/上次正常/);
   await click('select:3');
   assert.match(await loc('.identity').innerText(),/登录失效/);
   assert.match(await loc('.connection').innerText(),/SESSION_REVOKED/);
   assert.equal(await loc('.identity h2').innerText(),'账号 1');
   await loc('[data-go="select:3"]').press('Alt+ArrowUp');
   assert.equal(await loc('.person').first().getAttribute('data-go'),'select:3');
   assert.equal(await loc('.identity h2').innerText(),'账号 1');
  }
  if(mode==='stop'){
   await click('settings');await click('resumeSchedule');
   assert.equal(await loc('[data-go=resumeSchedule]').count(),0);
   await click('close');
  }
 }
 // Keep the selected scope fixed even when the user changes filters mid-check.
 await page.goto('about:blank');await page.setContent(html);
 await page.evaluate(()=>{
  const accounts=['个人主号','项目联络','备用号码','工作账号'].map((name,id)=>({
   id,name,group:id%2?'工作':'常用',zone:'+1',tail:'200'+id,phoneNote:'',email:'',
   status:'cached',devices:[],events:[],success:Date.now(),attempt:Date.now(),listPosition:[0,3,2,1][id]
  }));
  const view={accounts,groups:['常用','工作','未分组'],prefs:{checkOnStart:false,interval:7},
    appId:1234,proxy:{type:'system'}};
  window.calls=[];
  window.pywebview={api:{request:async(token,cmd,p)=>{
   if(cmd==='gate')return {setup:false};
   if(cmd==='profile')Object.assign(accounts[p.id],p);
   if(cmd==='readOfficial'&&p.id===0)return {messages:[]};
   if(cmd==='closeOfficial')return {};
   if(cmd==='check'){
    window.calls.push(p.id);
    return new Promise(resolve=>{
     window.stopCheck=()=>resolve({skipped:true});
     window.completeCheck=(outcome=p.id===3?'timeout':'single')=>{
      const a=accounts[p.id];
      a.devices=[];
      a.status=outcome==='single'?'ok':outcome;
      if(a.status==='ok'){
       a.devices=[{current:true,created:Date.now(),name:'TG Keeper',icon:'screen'}];
       if(outcome==='ok')a.devices.push({current:false,name:'手机',icon:'phone',active:Date.now()});
      }
      resolve({updates:[structuredClone(a)]});
     };
    });
   }
   if(cmd==='stopStartup'||cmd==='lock'){window.stopCheck();return {}}
   return {view:structuredClone(view)};
  }}};
  window.dispatchEvent(new Event('pywebviewready'));
 });
 await enter('test-pass');
 await loc('#search').fill('不存在的账号');
 assert.ok(await loc('#batch').isDisabled());
 await loc('#search').fill('工作');
 assert.match(await loc('#batch').innerText(),/检测当前 2 个/);
 await click('batch');await loc('#startupBar').waitFor();
 assert.equal(await loc('#modal').isVisible(),false);
 assert.equal(await loc('#desk').evaluate(el=>el.inert),false);
 assert.equal(await loc('#checkingName').innerText(),'工作账号');
 await loc('#search').fill('');await click('select:0');
 await click('edit');await loc('[name=phoneNote]').fill('检测期间编辑');await submit();
 await loc('#modal').waitFor({state:'hidden'});
 await page.evaluate(()=>window.completeCheck());
 await loc('#startupProgress').filter({hasText:'已完成 1 / 2'}).waitFor();
 assert.equal(await loc('#checkingName').innerText(),'项目联络');
 assert.equal(await loc('#checkMeter').evaluate(el=>el.value),1);
 assert.equal(await loc('.identity h2').innerText(),'个人主号');
 await page.screenshot({path:'test-results/manual-check.png'});
 await click('readOfficial');
 await loc('#noticeFeed').filter({hasText:'暂无官方文字通知'}).waitFor();
 await page.evaluate(()=>window.completeCheck());
 await loc('#checkSummary').waitFor();
 assert.match(await loc('.notice-head').innerText(),/个人主号/);
 await click('close');
 assert.deepEqual(await page.evaluate(()=>window.calls),[3,1]);
 assert.match(await loc('#summaryText').innerText(),/2 个待处理/);
 await click('showReport');
 assert.equal(await loc('#modal .addon-find').count(),2);
 assert.match(await loc('#modal').innerText(),/网络异常/);
 assert.match(await loc('#modal').innerText(),/仅剩本机登录/);
 await page.screenshot({path:'test-results/manual-results.png'});
 await click('reportAccount:3');
 assert.equal(await loc('.identity h2').innerText(),'工作账号');
 await click('dismissReport');assert.equal(await loc('#checkSummary').isVisible(),false);
 await click('batch');await click('stopStartup');
 await loc('#startupBar').waitFor({state:'hidden'});
 assert.deepEqual(await page.evaluate(()=>window.calls),[3,1,0]);
 await click('settings');assert.equal(await loc('[data-go=resumeSchedule]').count(),0);await click('close');
 const complete=async(name,outcome)=>{
  await loc('#checkingName').filter({hasText:name}).waitFor();
  await page.evaluate(value=>window.completeCheck(value),outcome);
 };
 await click('showReport');
 assert.equal(await loc('#checkFindings .pending button').count(),4);
 await click('resumeReport');
 await complete('个人主号','expired');
 await complete('工作账号','proxy');
 await loc('#checkingName').filter({hasText:'备用号码'}).waitFor();
 await click('stopStartup');await loc('#checkSummary').waitFor();
 await loc('#search').fill('个人主号');
 await click('showReport');
 assert.equal(await loc('#checkFindings .pending button').count(),2);
 assert.match(await loc('#checkFindings .retry').innerText(),/代理异常/);
 assert.match(await loc('#checkFindings .review').innerText(),/登录失效/);
 await page.screenshot({path:'test-results/paused-results.png'});
 await click('retryReport');await complete('工作账号','ok');
 await loc('#checkSummary').waitFor();
 assert.match(await loc('#summaryText').innerText(),/已检测 2 \/ 4，2 个未检测，1 个待处理，1 个已恢复/);
 await click('showReport');
 assert.equal(await loc('[data-go=retryReport]').count(),0);
 assert.match(await loc('#checkFindings .recovered').innerText(),/工作账号/);
 await click('resumeReport');
 await complete('备用号码','limited');await complete('项目联络','single');
 await loc('#checkSummary').waitFor();
 assert.deepEqual(await page.evaluate(()=>window.calls),[3,1,0,0,3,2,3,2,1]);
 assert.equal(await loc('#search').inputValue(),'个人主号');
 await click('showReport');
 assert.equal(await loc('#checkFindings .review button').count(),3);
 assert.equal(await loc('[data-go=resumeReport],[data-go=retryReport]').count(),0);
 await click('reportAccount:1');await click('check');await complete('项目联络','ok');
 await loc('#checkSummary').waitFor();
 assert.match(await loc('#summaryText').innerText(),/2 个待处理，2 个已恢复/);
 await loc('#search').fill('工作账号');
 await click('batch');await complete('工作账号','timeout');
 await click('showReport');await click('retryReport');await complete('工作账号','ok');
 await loc('#checkSummary.resolved').waitFor();
 assert.match(await loc('#summaryText').innerText(),/已检测 1 \/ 1，1 个已恢复/);
 await loc('#search').fill('');
 await click('batch');await click('lock');await loc('#gateForm').waitFor();
 assert.equal(await loc('#summaryText').textContent(),'');
 assert.equal(await loc('#checkingName').textContent(),'');
 assert.equal(await loc('.person').count(),0);
 // In the tray, a due check runs while unlocked. A clock jump simulates waking
 // after the idle deadline before WebView2 has delivered the idle timer.
 await page.goto('about:blank');await page.clock.install();await page.setContent(html);
 await page.evaluate(()=>{
  const a={id:0,group:'常用',name:'托盘测试',tail:'3456',zone:'+',devices:[],events:[],
   status:'cached',success:0,attempt:0,email:''};
  const view={accounts:[a],groups:['常用'],appId:1,proxy:{type:'system'},
    prefs:{closeToTray:true,checkOnStart:false,idle:5,interval:1}};
  window.calls=[];
  window.pywebview={api:{request:async(token,cmd,p)=>{
   if(cmd==='gate')return {setup:false};
   if(cmd==='unlock')return {view:structuredClone(view)};
   window.calls.push(cmd);
   if(cmd==='scheduledCheck'){
    a.attempt=Date.now();a.status='timeout';
    return {updates:[structuredClone(a)]};
   }
   if(cmd==='lock')return {setup:false};
   throw new Error(cmd);
  }}};
  window.dispatchEvent(new Event('pywebviewready'));
 });
 await enter('test-pass');await loc('.identity').waitFor();
 await click('settings');
 await page.evaluate(()=>window.dispatchEvent(new Event('keeper-tray-hide')));
 await loc('#modal').waitFor({state:'hidden'});
 await page.clock.fastForward(1500);
 assert.deepEqual(await page.evaluate(()=>window.calls),['scheduledCheck']);
 await page.evaluate(()=>{
  const now=Date.now.bind(Date);
  Date.now=()=>now()+2*86400000;
 });
 await page.clock.fastForward(61000);
 await loc('#gateForm').waitFor();
 assert.deepEqual(await page.evaluate(()=>window.calls),['scheduledCheck','lock']);
 await page.clock.fastForward(120000);
 assert.deepEqual(await page.evaluate(()=>window.calls),['scheduledCheck','lock']);
 await enter('test-pass');await loc('.identity').waitFor();
 await page.clock.fastForward(1500);
 await page.clock.fastForward(61000);
 assert.deepEqual(await page.evaluate(()=>window.calls),['scheduledCheck','lock','scheduledCheck']);
 await page.evaluate(()=>window.dispatchEvent(new Event('keeper-tray-lock')));
 await loc('#gateForm').waitFor();
 assert.equal(await loc('.person').count(),0);
 await page.goto('about:blank');await page.setContent(html);
 await page.evaluate(()=>{
  const accounts=['ok','limited','expired','cached'].map((status,id)=>({
   id,status,group:'常用',name:'提醒测试 '+id,tail:'2345',zone:'+86',email:'',events:[],
   devices:[{current:true,created:Date.now()-90000000}],success:Date.now(),attempt:Date.now()}));
  const view={accounts,groups:['常用'],appId:1,proxy:{type:'system'},
   prefs:{closeToTray:true,trayNoticeMinutes:2,checkOnStart:false,idle:5,interval:0}};
  window.calls=[];
  window.pywebview={api:{request:async(token,cmd,p)=>{
   if(cmd==='gate')return {setup:false};
   if(cmd==='unlock')return {view:structuredClone(view)};
   window.calls.push([cmd,p.id??null]);
   if(cmd==='trayRefresh'){
    accounts[p.id].official={status:'ok',top:80,unread:2,checked:Date.now()};
    return {updates:[structuredClone(accounts[p.id])]};
   }
   if(cmd==='stopTrayRefresh'||cmd==='lock')return {};
   throw Error(cmd);
  }}};
  window.dispatchEvent(new Event('pywebviewready'));
 });
 await enter('test-pass');await loc('.identity').waitFor();
 await page.clock.fastForward(120001);
 assert.deepEqual(await page.evaluate(()=>window.calls),[]);
 await page.evaluate(()=>window.dispatchEvent(new Event('keeper-tray-hide')));
 await page.clock.fastForward(120001);
 assert.deepEqual(await page.evaluate(()=>window.calls),[['trayRefresh',0]]);
 assert.match(await loc('.official').innerText(),/2 条未读/);
 await page.evaluate(()=>window.dispatchEvent(new Event('keeper-tray-show')));
 await page.clock.fastForward(120001);
 await loc('#gateForm').waitFor();
 assert.deepEqual(await page.evaluate(()=>window.calls),[['trayRefresh',0],['stopTrayRefresh',null],['lock',null]]);
 for(const stay of [true,false]){
  await page.goto('about:blank');await page.setContent(html);
  await page.evaluate(()=>{
   const accounts=['cached','expired','limited','cached'].map((status,id)=>({
    id,status,group:'常用',name:'定期账号 '+id,tail:'3456',zone:'+',devices:[],events:[],
    success:0,attempt:id===3?Date.now():0,email:''}));
   const view={accounts,groups:['常用'],appId:1,proxy:{type:'system'},wakeTime:'08:30',
    prefs:{checkOnStart:true,idle:5,interval:1}};
   window.calls=[];
   window.pywebview={api:{request:async(token,cmd,p)=>{
    if(cmd==='gate')return {setup:false,dueLaunch:true};
    if(cmd==='unlock')return {view:structuredClone(view)};
    window.calls.push([cmd,p.id??null]);
    if(cmd==='scheduledCheck'){
     const a=accounts[p.id];a.attempt=Date.now();a.status='timeout';
     return {updates:[structuredClone(a)]};
    }
    if(cmd==='finishDue')return {exitDue:true};
    throw new Error(cmd);
   }}};
   window.dispatchEvent(new Event('pywebviewready'));
  });
  await loc('#gateForm').waitFor();
  assert.match(await loc('#gateForm').innerText(),/等待解锁/);
  await page.clock.fastForward(120000);
  assert.deepEqual(await page.evaluate(()=>window.calls),[]);
  await enter('test-pass');await loc('#dueExit').waitFor();
  assert.deepEqual(await page.evaluate(()=>window.calls),[['scheduledCheck',0]]);
  if(stay)await click('keepOpen');
  await page.clock.runFor(11000);
  assert.deepEqual(await page.evaluate(()=>window.calls),stay?[['scheduledCheck',0]]:[['scheduledCheck',0],['finishDue',null]]);
 }
 assert.deepEqual(errors,[]);
 console.log('PASS desktop UI: empty, settings, second account, check, profile, guarded device action; offline mock bridge.');
}finally{await browser.close()}
