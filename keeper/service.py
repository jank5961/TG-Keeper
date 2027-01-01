"""Account management. Only explicitly authorized clients created here are used."""
import asyncio
import base64
import hashlib
import hmac
import secrets
from copy import deepcopy
from pathlib import Path
import io
import re
import time
from urllib.parse import urlsplit
from urllib.request import getproxies_registry
import qrcode
from telethon import TelegramClient, errors, functions, types
from telethon.sessions import StringSession
from python_socks import ProxyType, ProxyError, ProxyConnectionError, ProxyTimeoutError
from .vault import UNGROUPED,next_due
from .schedule import valid_time
from .version import VERSION
from . import backups, plugins, storage, hello, transfer, updates

DAY=86_400_000
TELEGRAM_NOTIFICATIONS=777000
PREF_OPTIONS={'idle':(0,1,5,10,15,30),'interval':(0,1,3,7,15,30),'theme':(0,1,2),'backupDays':(0,1,7,30),
              'trayNoticeMinutes':(0,-1,2,5,15,30)}

def now():
    return int(time.time()*1000)

class Problem(Exception):
    """A short, user-facing message that never contains credential data."""
    def __init__(self,message,*,code=None):
        super().__init__(message)
        self.code=code

def change_group(state,operation,old='',name=''):
    groups=state['groups']
    if operation not in ('create','rename','delete'):
        raise Problem('分组操作无效。')
    if operation!='create' and (old not in groups or old==UNGROUPED):
        raise Problem('该分组无法修改。')
    if operation!='delete':
        name=name.strip()
        if not 1<=len(name)<=24 or not name.isprintable() or name=='全部分组':
            raise Problem('请输入 1 到 24 个字符的有效分组名。')
        if any(g.casefold()==name.casefold() for g in groups if operation=='create' or g!=old):
            raise Problem('分组名称已存在。')
    if operation=='create':
        groups.insert(groups.index(UNGROUPED),name)
    else:
        if operation=='delete':
            groups.remove(old)
            name=UNGROUPED
        else:
            groups[groups.index(old)]=name
        for account in state['accounts']:
            if account['group']==old:
                account['group']=name
    return name

def proxy_for(config):
    kind = config['type']
    if kind == 'system':
        system = getproxies_registry()
        address = system.get('https') or system.get('http') or system.get('socks')
        if not address:
            if system:
                raise Problem('无法识别系统代理，请手动配置。')
            return None
        parsed = urlsplit(address)
        if parsed.scheme not in ('http','https','socks','socks5') or not parsed.hostname or not parsed.port:
            raise Problem('系统代理格式不受支持，请手动配置。')
        kind = 'socks5' if parsed.scheme.startswith('socks') else 'http'
        host, port = parsed.hostname, parsed.port
    else:
        host, port = config['host'], config['port']
    return dict(proxy_type=ProxyType.SOCKS5 if kind=='socks5' else ProxyType.HTTP,
                addr=host, port=port, rdns=True)

def client_for(state, session=None):
    app = state['app']
    if not app:
        raise Problem('请先配置自己的 Telegram 应用凭据。')
    return TelegramClient(StringSession(session), app['id'], app['hash'],
                          proxy=proxy_for(state['proxy']), device_model='Windows · TG Keeper',
                          app_version=VERSION, connection_retries=0, request_retries=1,
                          auto_reconnect=False, flood_sleep_threshold=0, timeout=10,
                          receive_updates=session is None, entity_cache_limit=100)

LOGIN_ISSUES={
    errors.SessionRevokedError:('SESSION_REVOKED','Telegram 已撤销本机登录'),
    errors.SessionExpiredError:('SESSION_EXPIRED','本机登录已过期'),
    errors.AuthKeyUnregisteredError:('AUTH_KEY_UNREGISTERED','Telegram 不再识别本机登录'),
    errors.AuthKeyInvalidError:('AUTH_KEY_INVALID','本机登录凭据无效'),
    errors.AuthKeyDuplicatedError:('AUTH_KEY_DUPLICATED','Telegram 检测到同一授权存在重复连接，登录已失效'),
}
LOGIN_ERRORS={kind:f'{text}（{code}）' for kind,(code,text) in LOGIN_ISSUES.items()}
LOGIN_CODES={LOGIN_ERRORS[kind]:code for kind,(code,_) in LOGIN_ISSUES.items()}

def failure(exc):
    if type(exc) in LOGIN_ERRORS:
        return 'expired'
    if isinstance(exc, (ProxyError,ProxyConnectionError,ProxyTimeoutError)):
        return 'proxy'
    if isinstance(exc, (errors.FloodWaitError,errors.FloodError)):
        return 'limited'
    if isinstance(exc, (TimeoutError,ConnectionError,OSError)):
        return 'timeout'
    return 'unknown'

def history(account, text):
    account['events'].insert(0,[text,now()])
    del account['events'][40:]

# The log contains only local account indexes, fixed codes and timestamps.
LOG_LIMIT=300
LOG_ACTIONS={'check':'手动检测','scheduledCheck':'定期检测','startupCheck':'启动检测',
             'finish':'登录账号','end':'退出其他设备','logoutHere':'退出本设备',
             'readOfficial':'读取官方通知','begin':'开始登录','moveGroup':'批量改分组',
             'undoGroup':'撤销批量改分组'}
LOG_RESULTS={'OK':'成功','TIMEOUT':'连接超时或网络中断','PROXY':'代理连接失败',
             'LIMITED':'请求受限','UNKNOWN':'未能核实','FAILED':'操作未完成',
             'EXPIRED':'本机授权失效','LOGIN_TIMEOUT':'登录已超时',
             'NOTICE_FAILED':'登录正常，官方通知暂不可用','TOO_NEW':'本机登录时间不足',
             'DISCONNECT_PENDING':'旧连接尚未确认断开','PHONE_CODE_EXPIRED':'登录码已过期'}
LOG_RESULTS.update(LOGIN_ISSUES.values())

def diagnostic(state,action,index=None,code='OK',count=None):
    entries=state.setdefault('diagnostics',[])
    entries.insert(0,dict(time=now(),action=action,id=index,code=code,count=count))
    del entries[LOG_LIMIT:]

def check_result_code(account,message,official=None):
    if message in LOGIN_CODES:
        return LOGIN_CODES[message]
    if account['status']!='ok':
        return account['status'].upper()
    if message:
        return 'TOO_NEW' if message.startswith('Telegram 暂不允许退出') else 'FAILED'
    if official and official.get('status') in ('limited','unavailable'):
        return 'NOTICE_FAILED'
    return 'OK'

def move_group(state,p):
    accounts=state['accounts']
    ids=p.get('ids')
    if (not isinstance(ids,list) or not ids or len(ids)>len(accounts)
            or any(type(i) is not int or not 0<=i<len(accounts) or
                   accounts[i]['status']=='signedOut' for i in ids)
            or len(set(ids))!=len(ids)):
        raise Problem('请重新选择要移动的账号。')
    group=p.get('group')
    if group=='' and isinstance(p.get('newGroup'),str):
        group=change_group(state,'create',name=p['newGroup'])
    if group not in state['groups']:
        raise Problem('请重新选择目标分组。')
    previous={i:(accounts[i]['uid'],accounts[i]['group']) for i in ids if accounts[i]['group']!=group}
    for i in previous:
        accounts[i]['group']=group
    if previous:
        diagnostic(state,'moveGroup',count=len(previous))
    return group,previous

def undo_group(state,undo,token):
    if not undo or undo['token']!=token or time.monotonic()>=undo['until']:
        raise Problem('撤销已过期，请重新选择分组。')
    accounts=state['accounts']
    previous=undo['previous']
    target=undo['target']
    for i,(uid,old) in previous.items():
        if (i>=len(accounts) or accounts[i]['uid']!=uid or accounts[i]['status']=='signedOut'
                or accounts[i]['group']!=target or old not in state['groups']):
            raise Problem('账号或分组已变化，未撤销任何移动。')
    for i,(_,old) in previous.items():
        accounts[i]['group']=old
    if undo['created'] and not any(a['group']==target for a in accounts):
        state['groups'].remove(target)
    diagnostic(state,'undoGroup',count=len(previous))

def reminder_due(a):
    if a['status']!='ok':
        return None
    current=next((d for d in a['devices'] if d['current']),None)
    if not current or a.get('remindedFor')==current['created']:
        return None
    return current['created']+DAY

def scheduled_due(state,a):
    days=state['prefs'].get('interval',0)
    return (days and a.get('session') and a['status'] not in ('expired','limited','locked')
            and now()>=a['attempt']+days*DAY)

def session_list(account, result):
    # The GUI only sees short local identifiers, never Telegram authorization hashes.
    previous={item['hash']:item for item in account['devices']}
    items=[]
    for auth in result.authorizations:
        old=previous.get(auth.hash,{})
        name=' · '.join(filter(None,[auth.device_model,auth.app_name]))
        items.append(dict(id=old.get('id',secrets.randbelow(2**48)+1),hash=auth.hash,
                          name=name[:100] or '未命名设备',current=bool(auth.current),
                          icon='phone' if re.search('iPhone|Android|iOS',name,re.I) else 'screen',
                          created=int(auth.date_created.timestamp()*1000),
                          active=int(auth.date_active.timestamp()*1000),
                          muse=old.get('muse',False)))
    if sum(item['current'] for item in items)!=1:
        raise Problem('无法核实本机登录设备。')
    return sorted(items,key=lambda item:not item['current'])

labels=dict(ok='设备列表已更新', expired='本机登录失效',proxy='代理连接异常',
            limited='请求过于频繁，请稍后重试',timeout='网络连接失败',unknown='未能核实设备')

def remember_phone(a,user):
    # Use only the authenticated user's profile, never the submitted login form.
    phone=(user.phone or '').removeprefix('+')
    if re.fullmatch(r'[1-9][0-9]{6,14}',phone):
        a.update(phone='+'+phone,tail=phone[-4:],phoneSeen=now())

def password_digest(password,salt):
    if not isinstance(password,str) or len(password)>128:
        raise Problem('应用密码格式无效。')
    return hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),600_000).hex()

async def inspect(client,a,photos):
    user=await client.get_me()
    if not user:
        # Telethon get_me() maps multiple 401s to None. Only report a specific
        # login failure if Telegram confirms it on the device-list request.
        await client(functions.account.GetAuthorizationsRequest())
        raise Problem('未能核实当前登录身份，请稍后重新检测。')
    if user.id!=a['uid']:
        raise Problem('当前登录与所选账号不符。')
    remember_phone(a,user)
    result=await client(functions.account.GetAuthorizationsRequest())
    a['devices']=session_list(a,result)
    a['session']=client.session.save()
    a['success']=now()
    if photos and user.photo:
        try:
            data=await asyncio.wait_for(client.download_profile_photo(user,bytes,download_big=False),5)
            if data and len(data)<200_000:
                a['photoData']='data:image/jpeg;base64,'+base64.b64encode(data).decode('ascii')
        except Exception:
            pass
    else:
        a['photoData']=None

async def official_peer(client):
    try:
        peer=await client.get_input_entity(types.PeerUser(TELEGRAM_NOTIFICATIONS))
    except (TypeError,ValueError):
        return None
    if isinstance(peer,types.InputPeerUser) and peer.user_id==TELEGRAM_NOTIFICATIONS:
        return peer
    return None


async def official_status(client,peer):
    if peer is None:
        return {'status':'unavailable'}
    result=await client(functions.messages.GetPeerDialogsRequest([types.InputDialogPeer(peer)]))
    if not result.dialogs:
        return {'status':'missing'}
    def official(p):
        return isinstance(p,types.PeerUser) and p.user_id==TELEGRAM_NOTIFICATIONS
    dialog=next((d for d in result.dialogs if official(getattr(d,'peer',None))),None)
    if dialog is None:
        return {'status':'unavailable'}
    latest=next((m.date for m in result.messages if m.id==dialog.top_message
                 and official(m.peer_id) and getattr(m,'date',None)),None)
    return dict(status='ok',unread=dialog.unread_count,top=dialog.top_message,
                serverRead=getattr(dialog,'read_inbox_max_id',0),
                latest=int(latest.timestamp()*1000) if latest else None)

def notice_summary(a,info):
    if not info or info.get('status')!='ok':
        return info
    seen=a.get('noticeSeen',{})
    unread=info['unread']
    if info['top']<=seen.get('top',0):
        unread=0
    elif unread and seen and info.get('serverRead',0)<seen['top']:
        # Partial reads on another device make the exact local count ambiguous.
        if seen.get('serverRead')!=info.get('serverRead',0) or unread<=seen['count']:
            return dict(info,unread=None,hasNew=True)
        unread-=seen['count']
    return dict(info,unread=unread)

async def check_account(state,a,factory=client_for, *, end=None,keep=None):
    client=None
    message=''
    official=None
    try:
        async with asyncio.timeout(35) as budget:
            client=factory(state,a['session'])
            await client.connect()
            if end is not None:
                await inspect(client,a,False)
                current=a['devices'][0]
                target=next((d for d in a['devices'] if d['id']==end['id']),None)
                if (not target or target['current'] or current['created']+86400000>now()
                    or end['count']!=len(a['devices']) or end['name']!=target['name']
                    or (target['muse'] or a['muse']) and end.get('ack') is not True):
                    raise Problem('设备状态有变化，请重新核对。')
                if not await client(functions.account.ResetAuthorizationRequest(hash=target['hash'])):
                    raise Problem('Telegram 未确认退出操作，请稍后再检测。')
                history(a,'已请求退出指定设备')
            await inspect(client,a,state['prefs']['showAvatars'])
            if end is not None and any(d['id']==end['id'] for d in a['devices']):
                raise Problem('目标设备仍在登录，请稍后重新检测。')
            a['status']='ok'
            if end is None:
                # Optional metadata must not turn a successful device check into a timeout.
                remaining=budget.when()-asyncio.get_running_loop().time()-0.5
                official={'status':'unavailable'}
                if remaining>0:
                    try:
                        async with asyncio.timeout(min(5,remaining)):
                            peer=await official_peer(client)
                            official=await official_status(client,peer)
                    except (errors.RPCError,ValueError,TimeoutError,OSError) as exc:
                        reason=failure(exc)
                        if reason=='expired':
                            raise
                        if reason=='limited':
                            official={'status':'limited'}
                official['checked']=now()
                if keep and official['status']=='ok' and keep(a['uid'],a['session'],client,peer):
                    client=None
    except errors.FreshResetAuthorisationForbiddenError:
        a['status']='ok'
        message='Telegram 暂不允许退出其他设备，请稍后再试。'
    except Exception as exc:
        a['status']=failure(exc)
        if a['status']=='timeout' and state['proxy']['type']!='system':
            a['status']='proxy'
        message=str(exc) if isinstance(exc,Problem) else LOGIN_ERRORS.get(type(exc),labels[a['status']])
    finally:
        if client:
            await client.disconnect()
    a['attempt']=now()
    history(a,message or labels[a['status']])
    return message,official

class Manager:
    def __init__(self, vault):
        self.vault=vault
        self.updates=updates.UpdateSession(vault.portable)
        self.unlocked=False
        self.pick_folder=None
        self.pick_transfer_file=None
        self.transfer_job=None
        self.window_handle=None
        self.startup_link=None
        self.wake_task=None
        self.due_launch=False
        self.hello_busy=False
        self.phone_approval=None
        self.official={}
        self.tray_hidden=lambda:False
        self.tray_task=None
        self.tray_attempts={}
        self.tray_limited_until={}
        self.notice_task=None
        self.notice_request=None
        self.notice_receipt=None
        self.warm_clients={}
        self.closing_clients={}  # disconnect task -> account ID
        self.network_locks={}
        self.restore_preview=None
        self.move_preview=None
        self.group_undo=None
        self.startup_task=None
        self.check_kind=None
        self.startup_ids=set()
        self.pending=None
        self.lock=asyncio.Lock()
        self.initialized=False
        if not vault.sealed:
            self.initialize_accounts()

    def initialize_accounts(self):
        vault=self.vault
        # A previous run's snapshot is not proof of current access.
        for a in vault.data['accounts']:
            # Retired local chat preferences disappear on the next normal save.
            a.pop('chats',None)
            if a['status']=='ok':
                a['status']='cached'
        if not self.initialized:
            self.startup_ids={i for i,a in enumerate(vault.data['accounts'])
                              if vault.data['prefs']['checkOnStart'] and a.get('session')
                              and a['status'] not in ('expired','limited','locked')}
            self.initialized=True

    def require_unlock(self):
        if not self.unlocked:
            raise Problem('请先解锁 TG Keeper。')

    def gate(self):
        data=self.vault.data
        gate=dict(setup='phoneGuard' not in data)
        if self.vault.portable:
            gate['portable']=True
        if self.due_launch:
            gate['dueLaunch']=True
        if not gate['setup'] and not self.vault.enhanced and data.get('windowsHello') is True:
            gate['hello']=True
        if self.vault.enhanced:
            gate['enhanced']=True
        return gate

    async def confirm_hello(self,message):
        if self.window_handle is None:
            raise Problem('当前窗口无法使用 Windows Hello，请用应用密码。')
        self.hello_busy=True
        try:
            handle=self.window_handle()
            status=await asyncio.to_thread(hello.verify,handle,message)
        finally:
            self.hello_busy=False
        if status!='verified':
            raise Problem({'cancelled':'已取消 Windows Hello 验证。','busy':'验证设备正在使用中，请稍后重试。',
                'exhausted':'验证次数过多，请使用应用密码。','notConfigured':'请先在 Windows 设置中配置登录选项。'
                }.get(status,'Windows Hello 验证未通过，请使用应用密码。'))

    def _account_view(self,index,a):
        public={k:a[k] for k in ('name','zone','tail','group','phoneNote','email','status','muse',
               'success','attempt','events','photoData')}
        public['devices']=[{k:v for k,v in d.items() if k!='hash'} for d in a['devices']]
        if a['status']=='expired' and a['events'] and a['events'][0][0] in LOGIN_ERRORS.values():
            public['loginIssue']=a['events'][0][0]
        if a['status']=='ok' and self.official.get(a['uid']):
            public['official']=notice_summary(a,self.official[a['uid']])
        return dict(public,id=index,listPosition=a.get('listPosition',index),
                    hasPhone=bool(a.get('phone')),reminderDue=reminder_due(a))

    def _check_result(self,indices,partial):
        if not partial:
            return dict(view=self.view())
        self.require_unlock()
        accounts=self.vault.data['accounts']
        return dict(updates=[self._account_view(i,accounts[i]) for i in indices
                             if accounts[i]['status']!='signedOut'])

    def view(self):
        self.require_unlock()
        data=self.vault.data
        accounts=[self._account_view(i,a) for i,a in enumerate(data['accounts']) if a['status']!='signedOut']
        return dict(accounts=accounts,appVersion=VERSION,hasProfiles=bool(data['accounts']),groups=data['groups'],appId=data['app'].get('id'),proxy=data['proxy'],
                    prefs=data['prefs'],wakeTime=data.get('wakeTime',''),dataDir=str(self.vault.path.parent),plugins=plugins.catalog(data),
                    backupStatus=data.get('backupStatus',{}),enhanced=self.vault.enhanced,portable=self.vault.portable,
                    backupDir=str(backups.folder(self.vault)),windowsHello=data.get('windowsHello') is True)

    def storage_action(self,cmd,p):
        if self.vault.portable and cmd in ('storagePick','storageMove'):
            raise Problem('便携模式的账号库固定在程序目录下。')
        if self.startup_task:
            raise Problem('请先等待检测完成或停止检测。')
        if cmd=='storagePick':
            self.move_preview=None
            if not self.pick_folder:
                raise Problem('当前无法打开目录选择框。')
            parent=self.pick_folder()
            if not parent:
                return dict(cancelled=True)
            plan=storage.preview(self.vault,parent)
            self.move_preview=(secrets.token_hex(16),plan)
            return dict(token=self.move_preview[0],plan=plan)
        if cmd=='storageMove':
            if not self.move_preview or p.get('token')!=self.move_preview[0]:
                raise Problem('请重新选择并确认目标目录。')
            self.verify_password(deepcopy(self.vault.data),p.get('password',''))
            _,plan=self.move_preview
            self.move_preview=None
            remaining=storage.relocate(self.vault,plan,p.get('removeOriginal') is True)
            self.restore_preview=None
            return dict(view=self.view(),remaining=remaining)
        if self.vault.enhanced:
            raise Problem('账号库已启用加强加密。')
        password=p.get('password','')
        self.verify_password(deepcopy(self.vault.data),password)
        self.vault.commit(deepcopy(self.vault.data),rekey=password)
        return dict(view=self.view())

    def profile_backups(self,cmd,p):
        state=deepcopy(self.vault.data)
        if cmd=='backupList':
            return backups.inventory(self.vault)
        if cmd=='backupFolder':
            if not self.pick_folder:
                raise Problem('当前无法打开文件夹选择框。')
            selected=self.pick_folder()
            if not selected:
                return dict(cancelled=True)
            state['backupDir']=selected
            state.pop('backupStatus',None)
            state['prefs']['backupDays']=0
            self.restore_preview=None
        elif cmd=='backupCreate':
            timestamp=now()
            status=state.setdefault('backupStatus',{})
            if p.get('automatic'):
                days=state['prefs']['backupDays']
                if (not days or not state['accounts'] or
                        timestamp<status.get('success',0)+days*DAY or
                        timestamp<status.get('attempt',0)+3600000):
                    return dict(skipped=True)
            status['attempt']=timestamp
            try:
                backups.write(self.vault,timestamp)
            except (OSError,ValueError) as exc:
                status['error']=str(exc) if isinstance(exc,ValueError) else '无法写入备份，请检查目录权限和磁盘空间。'
                self.vault.commit(state)
                return dict(view=self.view(),message=status['error'])
            status.update(success=timestamp,error='')
        elif cmd=='backupPreview':
            preview=backups.plan(self.vault,p.get('id'),state)
            self.restore_preview=(preview['id'],preview['digest'])
            return dict(preview=preview)
        elif cmd=='backupRestore':
            if self.restore_preview!=(p.get('id'),p.get('digest')):
                raise Problem('请先预览备份。')
            self.verify_password(state,p.get('password',''))
            state=deepcopy(self.vault.data)
            preview=backups.plan(self.vault,p['id'],state)
            if preview['digest']!=p['digest']:
                raise Problem('资料或备份已改变，请重新预览。')
            self.restore_preview=None
        self.vault.commit(state)
        return dict(view=self.view())

    def clear_transfer(self):
        if self.transfer_job:
            self.transfer_job['timer'].cancel()
            self.transfer_job=None

    async def choose_transfer(self,p):
        direction=p.get('direction')
        async with self.lock:
            self.require_unlock()
            picker={'export':self.pick_folder,'import':self.pick_transfer_file}.get(direction)
            if not picker or self.pending:
                raise Problem('当前无法选择迁移文件。')
            self.clear_transfer()
            token=secrets.token_hex(16)
            self.transfer_job=dict(token=token,direction=direction,
                                   timer=asyncio.get_running_loop().call_later(300,self.clear_transfer))
        selected=await asyncio.to_thread(picker)
        async with self.lock:
            self.require_unlock()
            if not self.transfer_job or self.transfer_job['token']!=token:
                raise Problem('操作已过期，请重新选择。')
            if not selected:
                self.clear_transfer()
                return dict(cancelled=True)
            self.transfer_job['path']=Path(selected)
            return dict(token=token,path=str(selected))

    async def transfer_action(self,cmd,p):
        job=self.transfer_job
        if cmd=='transferCancel':
            if job and job['token']==p.get('token'):
                self.clear_transfer()
            return {}
        if (not job or job['token']!=p.get('token') or 'path' not in job or
                job['direction']!=('export' if cmd=='transferExport' else 'import')):
            raise Problem('操作已过期，请重新选择文件或文件夹。')
        if cmd=='transferPreview':
            job.pop('plan',None)
            info,plan=await asyncio.to_thread(transfer.preview,job['path'],self.vault.data,p.get('passphrase'))
            job['plan']=plan
            return dict(preview=info)
        if cmd=='transferApply' and 'plan' not in job:
            raise Problem('请先预览迁移文件。')
        password=p.get('password','')
        self.verify_password(deepcopy(self.vault.data),password)
        state=deepcopy(self.vault.data)
        ids=p.get('ids')
        if cmd=='transferExport':
            secret=p.get('passphrase')
            if secret!=p.get('repeat') or secret==password:
                raise Problem('请两次输入相同的迁移密码，并与本机应用密码区分。')
            dest=await asyncio.to_thread(transfer.export,job['path'],state,ids,secret)
            self.clear_transfer()
            return dict(path=str(dest),count=len(ids))
        transfer.apply(job['path'],state,job['plan'],ids)
        if p.get('backup') is not False:
            timestamp=now()
            backups.write(self.vault,timestamp)
            state['backupStatus']=dict(success=timestamp,attempt=timestamp,error='')
        self.vault.commit(state)
        self.clear_transfer()
        self.restore_preview=None
        self.group_undo=None
        return dict(view=self.view(),count=len(ids))

    def verify_password(self,state,password):
        guard=state.get('phoneGuard')
        if not guard:
            raise Problem('请先设置应用密码。')
        remaining=guard.get('until',0)-now()
        if remaining>0:
            raise Problem(f'尝试次数过多，请在 {(remaining+999)//1000} 秒后重试。')
        if not hmac.compare_digest(password_digest(password,guard['salt']),guard['digest']):
            attempts=guard.get('attempts',0)+1
            guard['attempts']=attempts
            if attempts>=5:
                guard['until']=now()+min(900,30*2**min(attempts-5,5))*1000
            self.vault.commit(state)
            raise Problem('应用密码错误。' if attempts<5 else '连续输错密码，请稍后重试。')
        if guard.get('attempts'):
            guard.update(attempts=0,until=0)
            self.vault.commit(state)

    def save_password(self,state,password):
        if not isinstance(password,str) or not 8<=len(password.strip())<=128 or len(password)>128:
            raise Problem('请设置 8 至 128 个字符的应用密码。')
        salt=secrets.token_hex(16)
        # Keep the vault key used by 0.3.0, including existing cooldowns.
        state['phoneGuard']=dict(salt=salt,digest=password_digest(password,salt))
        self.vault.commit(state,rekey=password if self.vault.enhanced else None)

    async def cancel(self):
        p,self.pending=self.pending,None
        if not p:
            return
        if p.get('task'):
            p['task'].cancel()
            await asyncio.gather(p['task'],return_exceptions=True)
        await p['client'].disconnect()

    async def begin(self,p):
        await self.cancel()
        c=client_for(self.vault.data)
        self.pending={'client':c,'expires':time.monotonic()+180,'stage':p['method']}
        async with asyncio.timeout(25):
            await c.connect()
            if p['method']=='qr':
                qr=await c.qr_login()
                mem=io.BytesIO()
                qrcode.make(qr.url).save(mem,format='PNG')
                self.pending['task']=asyncio.create_task(qr.wait())
                return dict(step='qr',image='data:image/png;base64,'+base64.b64encode(mem.getvalue()).decode())
            number=p['phone'].strip()
            if not re.fullmatch(r'\+[1-9]\d{6,14}',number):
                raise Problem('请输入含国家区号的手机号。')
            await c.send_code_request(number)
            self.pending.update(phone=number,stage='code')
            return dict(step='code')

    async def finish(self,p):
        s=self.pending
        if not s or time.monotonic()>s['expires']:
            raise Problem('登录已超时，请重新开始。',code='LOGIN_TIMEOUT')
        c=s['client']
        try:
            async with asyncio.timeout(25):
                if s['stage']=='qr':
                    if not s['task'].done():
                        return dict(step='waiting')
                    await s['task']
                elif s['stage']=='code':
                    code=p['value'].strip()
                    # Telethon treats a phone with no code as a new code request.
                    if not code:
                        return dict(step='code',retry='请输入已收到的登录码。')
                    try:
                        await c.sign_in(s['phone'],code)
                    except (errors.PhoneCodeInvalidError,errors.PhoneCodeEmptyError):
                        return dict(step='code',retry='登录码不正确，请核对后重新输入。')
                elif s['stage']=='password':
                    if not p['value']:
                        return dict(step='password',retry='请输入 Telegram 两步验证密码。')
                    try:
                        await c.sign_in(password=p['value'])
                    except errors.PasswordHashInvalidError:
                        return dict(step='password',retry='两步验证密码错误，请重新输入。无需重新扫码或获取登录码。')
                user=await c.get_me()
                if not user or user.bot:
                    raise Problem('请使用自己的个人账号。')
        except errors.SessionPasswordNeededError:
            s.pop('task',None)
            s['stage']='password'
            return dict(step='password')
        state=deepcopy(self.vault.data)
        accounts=state['accounts']
        a=next((a for a in accounts if a['uid']==user.id),None)
        if a and a['status'] not in ('expired','signedOut'):
            if not await c.log_out():
                raise Problem('发现重复登录，请在 Telegram 设备列表核对本次新会话。')
            raise Problem('账号已经添加，已取消本次重复登录。')
        if not a:
            name=' '.join(filter(None,(user.first_name,user.last_name))).strip()
            a=dict(uid=user.id,name=name[:24] or '新账号',zone='+',tail='',
                   group='常用' if '常用' in state['groups'] else UNGROUPED,
                   phoneNote='',email='',muse=False,devices=[],events=[],photoData=None)
            accounts.append(a)
        remember_phone(a,user)
        a.update(session=c.session.save(),success=now(),attempt=now(),status='unknown',devices=[])
        history(a,'已在本机登录')
        diagnostic(state,'finish',accounts.index(a))
        try:
            self.vault.commit(state)
        except OSError:
            await c.log_out()
            raise Problem('本机保存失败，已尝试结束本次新会话。请核对设备列表。')
        await self.cancel()
        return dict(step='connected',index=accounts.index(a),view=self.view())

    def stop_startup(self):
        self.startup_ids.clear()
        if self.startup_task:
            self.startup_task.cancel()

    def account_network(self,uid):
        return self.network_locks.setdefault(uid,asyncio.Lock())

    async def logout_here(self,state,a,p):
        current=next((d for d in a['devices'] if d['current']),None)
        if (a['status']!='ok' or not a.get('session') or not current
                or p.get('device')!=current['id'] or p.get('created')!=current['created']
                or p.get('count')!=len(a['devices']) or p.get('confirmed') is not True):
            raise Problem('本机登录信息已变化，请重新检测并确认。')
        if len(a['devices'])==1 and p.get('lastDeviceAck') is not True:
            raise Problem('仅剩本机登录，请先确认可以重新登录。')
        uid=a['uid']
        async with self.account_network(uid):
            await self.close_previous(uid)
            client=client_for(state,a['session'])
            logged_out=False
            try:
                async with asyncio.timeout(30):
                    # Revalidate both the owner and the last-device warning before logout.
                    await client.connect()
                    snapshot=dict(a)
                    await inspect(client,snapshot,False)
                    live=snapshot['devices'][0]
                    if (live['id']!=current['id'] or live['created']!=current['created']
                            or len(snapshot['devices'])!=p['count']):
                        raise Problem('设备列表已变化，请重新检测后再退出。')
                    logged_out=await client.log_out()
                    if not logged_out:
                        raise Problem('Telegram 未确认本机退出，请重新检测。')
            except (TimeoutError,ConnectionError,OSError) as exc:
                raise Problem('未能确认退出结果，请恢复连接后重新检测。') from exc
            finally:
                # Successful Telethon logout already disconnects and disposes the session.
                if not logged_out:
                    await client.disconnect()
        self.official.pop(uid,None)
        self.tray_attempts.pop(uid,None)
        self.phone_approval=None
        self.startup_ids.discard(p['id'])
        a.update(session=None,status='signedOut',devices=[],attempt=now())
        a.pop('remindedFor',None)
        history(a,'已退出本设备 · TG Keeper')
        diagnostic(state,'logoutHere',p['id'])

    def retire_client(self,uid):
        entry=self.warm_clients.pop(uid,None)
        if entry:
            _,client,_,timer=entry
            timer.cancel()
            async def close():
                try:
                    await client.disconnect()
                    return True
                except Exception:
                    return False
            job=asyncio.create_task(close())
            self.closing_clients[job]=uid
            job.add_done_callback(self.closing_clients.pop)

    async def close_previous(self,uid):
        # The idle timer or a proxy change may already have started a disconnect.
        # asyncio.wait leaves it running if this check is cancelled or times out.
        self.retire_client(uid)
        jobs=[job for job,owner in self.closing_clients.items() if owner==uid]
        if jobs:
            done,pending=await asyncio.wait(jobs,timeout=8)
            if pending or any(job.cancelled() or not job.result() for job in done):
                raise Problem('尚未确认旧连接已断开，请稍后重新检测。',code='DISCONNECT_PENDING')

    def clear_clients(self):
        self.stop_tray_refresh()
        for uid in list(self.warm_clients):
            self.retire_client(uid)

    def keep_client(self,uid,session,client,peer):
        # Retain only verified, update-disabled connections. Never retain history.
        if not self.unlocked or not getattr(client,'is_connected',lambda:False)():
            return False
        self.retire_client(uid)
        if len(self.warm_clients)>=2:
            self.retire_client(next(iter(self.warm_clients)))
        timer=asyncio.get_running_loop().call_later(45,self.retire_client,uid)
        self.warm_clients[uid]=(session,client,peer,timer)
        return True

    async def background_check(self,state,account):
        async with self.account_network(account['uid']):
            await self.close_previous(account['uid'])
            return await check_account(state,account,keep=self.keep_client)

    def stop_tray_refresh(self):
        if self.tray_task and not self.tray_task.done():
            self.tray_task.cancel()

    async def fetch_tray_summary(self,settings,uid,session):
        # Fetch the official dialog summary only. Never open history or mark it seen.
        async with self.account_network(uid):
            await self.close_previous(uid)
            client=client_for(settings,session)
            try:
                async with asyncio.timeout(12):
                    await client.connect()
                    me=await client.get_me()
                    if not me or me.id!=uid:
                        return None
                    return await official_status(client,await official_peer(client))
            finally:
                await client.disconnect()

    async def refresh_tray(self,index):
        async with self.lock:
            self.require_unlock()
            data=self.vault.data
            prefs=data['prefs']
            minutes=prefs['trayNoticeMinutes']
            if (not self.tray_hidden() or not prefs['closeToTray'] or minutes<=0
                    or self.pending or self.startup_task or self.notice_task or self.tray_task
                    or type(index) is not int or not 0<=index<len(data['accounts'])):
                return dict(skipped=True)
            account=data['accounts'][index]
            uid=account['uid']
            previous=self.official.get(uid) or {}
            timestamp=now()
            if (account['status']!='ok' or not account.get('session')
                    or previous.get('status')=='limited'
                    or timestamp<self.tray_limited_until.get(uid,0)
                    or timestamp<max(previous.get('checked',0),self.tray_attempts.get(uid,0))+minutes*60000):
                return dict(skipped=True)
            settings=deepcopy({key:data[key] for key in ('app','proxy')})
            session=account['session']
            self.tray_attempts[uid]=timestamp
            task=self.tray_task=asyncio.create_task(self.fetch_tray_summary(settings,uid,session))
        try:
            info=await task
        except errors.FloodWaitError as exc:
            self.tray_limited_until[uid]=now()+exc.seconds*1000
            return dict(skipped=True)
        except (asyncio.CancelledError,Problem,errors.RPCError,OSError,ValueError,
                ProxyError,ProxyConnectionError,ProxyTimeoutError):
            return dict(skipped=True)
        finally:
            self.tray_task=None
        async with self.lock:
            if not self.unlocked or not self.tray_hidden() or not info or info['status']!='ok':
                return dict(skipped=True)
            data=self.vault.data
            current=data['accounts'][index]
            if (current['uid']!=uid or current['session']!=session or current['status']!='ok'
                    or data['proxy']!=settings['proxy'] or data['prefs']['trayNoticeMinutes']!=minutes
                    or (self.official.get(uid) or {}).get('checked',0)>timestamp):
                return dict(skipped=True)
            self.official[uid]=dict(info,checked=now())
            return self._check_result([index],True)

    async def run_check(self,index,kind,partial=False):
        # The network wait must not block editing notes or changing settings.
        async with self.lock:
            self.require_unlock()
            data=self.vault.data
            if type(index) is not int or not 0<=index<len(data['accounts']):
                if kind=='check':
                    raise Problem('请重新选择账号。')
                return dict(skipped=True)
            if self.pending or self.startup_task:
                return dict(skipped=True)
            account=data['accounts'][index]
            if kind=='check':
                if not account.get('session') or account['status']=='signedOut':
                    raise Problem('本设备已退出，请重新登录。')
            elif kind=='scheduledCheck':
                if not scheduled_due(data,account):
                    return dict(skipped=True)
            elif index not in self.startup_ids or not data['prefs']['checkOnStart']:
                return dict(skipped=True)
            self.startup_ids.discard(index)
            snapshot=deepcopy({key:data[key] for key in ('app','proxy','prefs')})
            a=deepcopy(account)
            original=a['session']
            self.check_kind=kind
            self.startup_task=asyncio.create_task(self.background_check(snapshot,a))
        try:
            message,official=await self.startup_task
        except asyncio.CancelledError:
            return dict(skipped=True)
        finally:
            self.startup_task=None
            self.check_kind=None
        async with self.lock:
            self.require_unlock()
            state=deepcopy(self.vault.data)
            current=state['accounts'][index]
            if current['session']!=original or current['uid']!=a['uid'] or state['proxy']!=snapshot['proxy']:
                return dict(skipped=True)
            marks={d['hash']:d['muse'] for d in current['devices']}
            for device in a['devices']:
                device['muse']=marks.get(device['hash'],False)
            for key in ('session','success','attempt','status','devices'):
                current[key]=a[key]
            if a['events'] and a['events'][0] not in current['events']:
                current['events'].insert(0,a['events'][0])
                del current['events'][40:]
            if a.get('phone'):
                for key in ('phone','tail','phoneSeen'):
                    current[key]=a[key]
            if state['prefs']['showAvatars']:
                current['photoData']=a['photoData']
            diagnostic(state,kind,index,check_result_code(a,message,official))
            self.vault.commit(state)
            self.official[current['uid']]=official
            return dict(self._check_result([index],partial),message=message)

    async def fetch_official(self,settings,uid,session):
        # Only serialize network operations that use the same Telegram session.
        async with self.account_network(uid):
            entry=self.warm_clients.get(uid)
            reuse=bool(entry and entry[0]==session and entry[1].is_connected())
            if reuse:
                _,client,peer,timer=self.warm_clients.pop(uid)
                timer.cancel()
            else:
                await self.close_previous(uid)
                client=client_for(settings,session)
            try:
                async with asyncio.timeout(16):
                    if not reuse:
                        await client.connect()
                        me,peer=await asyncio.gather(client.get_me(),official_peer(client))
                        if not me or me.id!=uid:
                            raise Problem('无法核实当前账号，请重新检测。')
                    if peer is None:
                        raise Problem('未能找到官方通知，请稍后刷新。')
                    rows=[]
                    top=0
                    async for msg in client.iter_messages(peer,limit=20):
                        if msg.chat_id!=TELEGRAM_NOTIFICATIONS:
                            raise Problem('无法核实通知来源，请重新检测。')
                        top=max(top,msg.id)
                        text=getattr(msg,'message',None)
                        if text and text.strip():
                            rows.append(dict(text=text,time=int(msg.date.timestamp()*1000)))
                    if self.keep_client(uid,session,client,peer):
                        client=None
                    return dict(messages=rows,top=top)
            except (errors.PeerIdInvalidError,errors.UserIdInvalidError):
                raise Problem('该账号暂时无法访问 Telegram 官方通知。')
            except tuple(LOGIN_ERRORS) as exc:
                raise Problem(LOGIN_ERRORS[type(exc)]+'，请重新登录该账号。') from exc
            except TimeoutError as exc:
                raise Problem('读取通知超时，请检查网络或代理后重试。') from exc
            finally:
                if client:
                    await client.disconnect()

    def stop_notices(self):
        self.notice_receipt=None
        if self.notice_task and not self.notice_task.done():
            self.notice_task.cancel()
        self.notice_task=None
        self.notice_request=None

    async def read_official(self,p):
        async with self.lock:
            self.require_unlock()
            data=self.vault.data
            index=p.get('id')
            request=p.get('request')
            if (type(index) is not int or not 0<=index<len(data['accounts'])
                    or type(request) is not int or request<1):
                raise Problem('请重新选择账号。')
            if self.pending:
                raise Problem('请先完成或取消当前登录。')
            a=data['accounts'][index]
            if not a.get('session') or a['status']=='expired':
                raise Problem('本机登录已失效，请重新登录该账号。')
            self.stop_notices()
            self.notice_request=request
            settings=dict(app=data['app'],proxy=data['proxy'])
            task=self.notice_task=asyncio.create_task(self.fetch_official(settings,a['uid'],a['session']))
        try:
            result=await task
            if self.notice_task is not task or not self.unlocked:
                return dict(cancelled=True)
            top=result.pop('top')
            if result['messages'] and top:
                self.notice_receipt=(request,index,a['uid'],top)
                result['latestId']=top
            return result
        except asyncio.CancelledError:
            return dict(cancelled=True)
        finally:
            if self.notice_task is task:
                self.notice_task=None
                self.notice_request=None

    async def execute(self,cmd,p):
        try:
            return await self._execute(cmd,p)
        except Exception as exc:
            if self.unlocked and cmd in LOG_ACTIONS and cmd not in ('moveGroup','undoGroup'):
                await self.log_failure(cmd,p,exc)
            raise

    async def log_failure(self,cmd,p,exc):
        # Never serialize exception text, supplied form fields or message bodies.
        code=exc.code if isinstance(exc,Problem) else None
        if isinstance(exc,Problem) and not code and not exc.__cause__:
            return  # Validation did not start a new operation.
        source=exc.__cause__ if isinstance(exc,Problem) and exc.__cause__ else exc
        if type(source) in LOGIN_ISSUES:
            code=LOGIN_ISSUES[type(source)][0]
        elif isinstance(source,errors.PhoneCodeExpiredError):
            code='PHONE_CODE_EXPIRED'
        elif not code:
            code=failure(source).upper()
            if code=='UNKNOWN':
                code='FAILED'
        async with self.lock:
            if not self.unlocked:
                return
            data=self.vault.data
            index=None if cmd in ('begin','finish') else p.get('id')
            if cmd not in ('begin','finish') and (type(index) is not int or not 0<=index<len(data['accounts'])):
                return
            state=dict(data,diagnostics=list(data.get('diagnostics',[])))
            diagnostic(state,cmd,index,code)
            try:
                self.vault.commit(state)
            except (OSError,ValueError):
                pass  # Preserve the original operation failure.

    async def wake_settings(self,cmd,p):
        if not self.wake_task:
            raise Problem('此环境未接入 Windows 任务计划程序。')
        data=self.vault.data
        try:
            if cmd=='wakeStatus':
                current=await asyncio.to_thread(self.wake_task.configure)
                return dict(current=current,saved=data.get('wakeTime',''),due=next_due(data))
            clock=p.get('time')
            if (p.get('confirmed') is not True or not valid_time(clock)
                    or clock and not data['prefs']['interval']):
                raise Problem('请先设置检测间隔，并确认唤起时间。')
            expected=p.get('expected')
            if expected=='conflict' or expected is None:
                raise Problem('无法确认原有任务，请重新打开设置。')
            state=dict(data)
            if clock:
                state['wakeTime']=clock
            else:
                state.pop('wakeTime',None)
            self.vault.commit(state)
            try:
                await asyncio.to_thread(self.wake_task.configure,clock,expected)
            except Exception:
                self.vault.commit(data)
                raise
            return dict(view=self.view())
        except ValueError as exc:
            raise Problem(str(exc)) from exc

    async def _execute(self,cmd,p):
        if cmd=='updateStartup':
            self.require_unlock()
            if self.due_launch or not self.vault.data['prefs'].get('checkUpdatesOnStart'):
                return {}
            return await self.updates.startup_check()
        if cmd=='trayRefresh':
            return await self.refresh_tray(p.get('id'))
        if cmd=='stopTrayRefresh':
            self.stop_tray_refresh()
            return {}
        if cmd in ('updateInfo','updateCheck','updateOpen','updateLocal','updateDownload','updateCancel','updateInstall','updateUndo'):
            self.require_unlock()
            if cmd in ('updateInstall','updateUndo') and (self.startup_task or self.pending or self.lock.locked()):
                raise Problem('请先完成或停止正在进行的操作。')
            try:
                return await self.updates.run(cmd,p,self.pick_folder)
            except updates.UpdateError as exc:
                raise Problem(str(exc)) from exc
        if cmd=='transferPick':
            return await self.choose_transfer(p)
        if cmd=='readOfficial':
            return await self.read_official(p)
        if cmd=='closeOfficial':
            if self.notice_request==p.get('request'):
                self.stop_notices()
            elif self.notice_receipt and self.notice_receipt[0]==p.get('request'):
                self.notice_receipt=None
            return {}
        if self.hello_busy and cmd in ('helloUnlock','helloSet','helloPhone'):
            raise Problem('Windows Hello 验证正在进行中。')
        if cmd in ('check','startupCheck','scheduledCheck'):
            return await self.run_check(p.get('id'),cmd,partial=p.get('partial') is True)
        async with self.lock:
            if cmd=='gate':
                return self.gate()
            if cmd=='helloUnlock':
                if self.unlocked or not self.gate().get('hello'):
                    raise Problem('请使用应用密码解锁。')
                await self.confirm_hello('解锁 TG Keeper')
                self.unlocked=True
                return dict(view=self.view())
            if cmd=='setupPassword':
                if 'phoneGuard' in self.vault.data:
                    raise Problem('已设置应用密码，请使用原密码解锁。')
                if p.get('password')!=p.get('confirm'):
                    raise Problem('两次输入的密码不一致。')
                self.save_password(deepcopy(self.vault.data),p.get('password'))
                self.unlocked=True
                return dict(view=self.view())
            if cmd=='unlock':
                password=p.get('password')
                self.verify_password(deepcopy(self.vault.data),password)
                if self.vault.sealed:
                    self.vault.unlock(password)
                    self.initialize_accounts()
                self.unlocked=True
                return dict(view=self.view())
            self.require_unlock()
            if cmd in ('wakeStatus','wakeSet'):
                return await self.wake_settings(cmd,p)
            if cmd=='finishDue':
                if not self.due_launch or self.startup_task or self.pending:
                    raise Problem('当前无法自动退出。')
                self.due_launch=False
                return dict(exitDue=True)
            if cmd=='diagnostics':
                entries=self.vault.data.get('diagnostics',[])
                return dict(limit=LOG_LIMIT,entries=[
                    dict(entry,operation=LOG_ACTIONS[entry['action']],detail=LOG_RESULTS[entry['code']])
                    for entry in entries if entry['action'] in LOG_ACTIONS and entry['code'] in LOG_RESULTS])
            if cmd=='clearDiagnostics':
                if p.get('confirmed') is not True:
                    raise Problem('请先确认清空诊断日志。')
                self.vault.commit(dict(self.vault.data,diagnostics=[]))
                return {}
            if cmd=='seenOfficial':
                receipt=self.notice_receipt
                if not receipt or receipt[:2]!=(p.get('request'),p.get('id')):
                    return dict(skipped=True)
                _,index,uid,top=receipt
                self.notice_receipt=None
                account=self.vault.data['accounts'][index]
                if account['uid']!=uid:
                    return dict(skipped=True)
                info=self.official.get(uid)
                if top>account.get('noticeSeen',{}).get('top',0):
                    matched=info and info.get('top')==top
                    state=deepcopy(self.vault.data)
                    account=state['accounts'][index]
                    account['noticeSeen']=dict(top=top,count=info['unread'] if matched else 0,
                                               serverRead=info.get('serverRead',0) if matched else None)
                    self.vault.commit(state)
                return dict(summary=notice_summary(account,info))
            if cmd=='lock':
                self.updates.cancel()
                self.stop_notices()
                self.clear_clients()
                self.unlocked=False
                self.clear_transfer()
                self.official.clear()
                self.phone_approval=None
                self.restore_preview=None
                self.move_preview=None
                self.group_undo=None
                self.stop_startup()
                try:
                    await self.cancel()
                finally:
                    self.vault.seal()
                return self.gate()
            if cmd=='view':
                return dict(view=self.view())
            if cmd=='stopStartup':
                self.stop_startup()
                return {}
            if cmd=='cancel':
                await self.cancel()
                return {}
            if cmd=='cancelPhone':
                if self.phone_approval and self.phone_approval[0]==p.get('ticket'):
                    self.phone_approval=None
                return {}
            if cmd in ('begin','finish'):
                self.stop_startup()
                try:
                    return await (self.begin(p) if cmd=='begin' else self.finish(p))
                except Exception:
                    await self.cancel()
                    raise
            if self.pending:
                raise Problem('请先完成或取消当前登录。')
            if cmd in ('startupStatus','startupSet'):
                if self.startup_link is None:
                    raise Problem('此运行环境不支持 Windows 启动项。')
                try:
                    if cmd=='startupStatus':
                        return await asyncio.to_thread(self.startup_link.configure)
                    if p.get('confirmed') is not True or p.get('mode') not in ('off','window','tray'):
                        raise Problem('请确认 Windows 启动方式。')
                    return await asyncio.to_thread(self.startup_link.configure,p['mode'],p.get('expected'))
                except ValueError as exc:
                    raise Problem(str(exc)) from exc
            if cmd=='helloStatus':
                status=await asyncio.to_thread(hello.availability) if self.window_handle else 'unavailable'
                return dict(status=status)
            if cmd=='helloSet':
                self.phone_approval=None
                enabled=p.get('enabled')
                if type(enabled) is not bool:
                    raise Problem('请检查 Windows Hello 设置。')
                self.verify_password(deepcopy(self.vault.data),p.get('password',''))
                if enabled:
                    await self.confirm_hello('为 TG Keeper 开启 Windows Hello 验证')
                self.vault.commit(dict(self.vault.data,windowsHello=enabled))
                return dict(view=self.view())
            if cmd in ('storagePick','storageMove','storageEnhance'):
                try:
                    return self.storage_action(cmd,p)
                except ValueError as exc:
                    raise Problem(str(exc)) from exc
                except OSError as exc:
                    raise Problem('未能更新存储，请检查目录权限、剩余空间及磁盘状态。原库已保留。') from exc
            if cmd in ('transferExport','transferPreview','transferApply','transferCancel'):
                try:
                    return await self.transfer_action(cmd,p)
                except ValueError as exc:
                    raise Problem(str(exc)) from exc
                except OSError as exc:
                    raise Problem('文件读写失败，请检查所选位置、备份目录权限和磁盘空间。原资料未更改。') from exc
            if cmd in ('backupList','backupFolder','backupCreate','backupPreview','backupRestore'):
                try:
                    return self.profile_backups(cmd,p)
                except ValueError as exc:
                    raise Problem(str(exc)) from exc
            state=deepcopy(self.vault.data)
            accounts=state['accounts']
            message=''
            if cmd=='reorder':
                # The account array also indexes in-flight checks and device actions.
                # Store display ranks separately so those targets never change.
                order=p.get('order')
                visible=[i for i,a in enumerate(accounts) if a['status']!='signedOut']
                if (not isinstance(order,list) or len(order)!=len(visible)
                        or any(type(i) is not int for i in order)
                        or sorted(order)!=visible):
                    raise Problem('账号列表已变化，请重新排序。')
                # Leave the positions of archived profiles available for re-login.
                positions=sorted(accounts[i].get('listPosition',i) for i in visible)
                for position,index in zip(positions,order):
                    accounts[index]['listPosition']=position
                self.vault.commit(state)
                return {}
            if cmd=='plugin':
                try:
                    report=plugins.manage(state,p,now())
                except ValueError as exc:
                    raise Problem(str(exc)) from exc
                self.vault.commit(state)
                return dict(view=self.view(),report=report)
            if cmd=='reminders':
                due=[]
                for i,a in enumerate(accounts):
                    deadline=reminder_due(a)
                    if deadline is not None and deadline<=now():
                        a['remindedFor']=deadline-DAY
                        history(a,'本机登录已满 24 小时')
                        due.append(i)
                if due:
                    self.vault.commit(state)
                return dict(self._check_result(due,p.get('partial') is True),due=due)
            if cmd=='changePassword':
                self.phone_approval=None
                self.verify_password(state,p.get('current',''))
                self.save_password(deepcopy(state),p.get('new'))
                return {}
            elif cmd=='config':
                if accounts:
                    raise Problem('已有账号时不允许替换应用凭据。')
                if not re.fullmatch(r'[1-9]\d{0,9}',p['id']) or int(p['id'])>=2**31 or not re.fullmatch('[a-fA-F0-9]{32}',p['hash']):
                    raise Problem('请检查 API ID 和 API Hash 格式。')
                state['app']=dict(id=int(p['id']),hash=p['hash'])
            elif cmd=='proxy':
                cfg={'type':p['type']}
                if cfg['type']!='system':
                    if (cfg['type'] not in ('socks5','http') or not re.fullmatch(r'[a-zA-Z0-9.:-]{1,253}',p['host'])
                        or not 0<int(p['port'])<65536):
                        raise Problem('请检查代理地址和端口。')
                    cfg.update(host=p['host'],port=int(p['port']))
                state['proxy']=cfg
                self.stop_notices()
                self.clear_clients()
                self.stop_startup()
            elif cmd=='group':
                change_group(state,p['operation'],p.get('old',''),p.get('name',''))
            elif cmd=='moveGroup':
                group,previous=move_group(state,p)
                token=None
                if previous:
                    token=secrets.token_hex(16)
                    self.vault.commit(state)
                    # Keep only the last move in this unlocked session. No profile snapshots.
                    self.group_undo=dict(token=token,until=time.monotonic()+15,previous=previous,
                                         target=group,created=p['group']=='')
                return dict(view=self.view(),changed=len(previous),undo=token)
            elif cmd=='undoGroup':
                undo_group(state,self.group_undo,p.get('token'))
                self.vault.commit(state)
                self.group_undo=None
                return dict(view=self.view())
            elif cmd=='prefs':
                if p.get('interval')==0 and state.get('wakeTime'):
                    raise Problem('请先在「定时唤起」中关闭 Windows 任务，再关闭定期检测。')
                for key,value in p.items():
                    if (key not in state['prefs'] or type(value)!=type(state['prefs'][key])
                            or value not in PREF_OPTIONS.get(key,(True,False))):
                        raise Problem('设置无效。')
                    state['prefs'][key]=value
                if not state['prefs']['closeToTray']:
                    state['prefs']['trayNoticeMinutes']=0
                if not state['prefs']['trayNoticeMinutes'] or 'trayNoticeMinutes' in p:
                    self.stop_tray_refresh()
                if self.check_kind!='check' and (p.get('checkOnStart') is False or 'interval' in p):
                    self.stop_startup()
                if not state['prefs']['showAvatars']:
                    for a in accounts:
                        a['photoData']=None
            else:
                if type(p.get('id')) is not int or not 0<=p['id']<len(accounts):
                    raise Problem('请重新选择账号。')
                a=accounts[p['id']]
                if a['status']=='signedOut':
                    raise Problem('此账号已退出本设备，请重新添加账号。')
                if cmd in ('revealPhone','helloPhone','displayPhone'):
                    if not a.get('phone'):
                        raise Problem('尚未保存完整号码。请在登录有效时检测这个账号。')
                    approval,self.phone_approval=self.phone_approval,None
                    if cmd=='helloPhone':
                        if state.get('windowsHello') is not True:
                            raise Problem('请在设置中开启 Windows Hello。')
                        await self.confirm_hello('查看 TG Keeper 尾号 '+a['tail']+' 的手机号')
                        # The native prompt can still own focus after verification.
                        # Wait for the original dialog before releasing any digits.
                        ticket=secrets.token_urlsafe(24)
                        self.phone_approval=(ticket,a['uid'],a['phone'],time.monotonic()+10)
                        return dict(ticket=ticket,validMs=10000)
                    elif cmd=='displayPhone':
                        if (not approval or not state.get('windowsHello') or
                                approval[:3]!=(p.get('ticket'),a['uid'],a['phone']) or
                                time.monotonic()>=approval[3]):
                            raise Problem('本次验证已失效，请重新验证。')
                    else:
                        self.verify_password(state,p.get('password',''))
                    return dict(number=a['phone'],seen=a['phoneSeen'])
                elif cmd=='profile':
                    group=p['group']
                    if not group:
                        group=change_group(state,'create',name=p.get('newGroup',''))
                    note=p.get('phoneNote',a['phoneNote']).strip()
                    if len(note)>60 or any(c in note for c in '\r\n\x00'):
                        raise Problem('手机号备注限 60 个字符，请使用单行文字。')
                    if not 1<=len(p['name'].strip())<=24 or group not in state['groups']:
                        raise Problem('请核对备注与分组。')
                    if p['email'] and (len(p['email'])>254 or not re.fullmatch(r'[^@\s]+@[^@\s]+',p['email'])):
                        raise Problem('邮箱格式有误。')
                    a.update(name=p['name'].strip(),group=group,phoneNote=note,email=p['email'])
                elif cmd=='muse':
                    a['muse']=not a['muse']
                elif cmd=='tag':
                    target=next(d for d in a['devices'] if not d['current'] and d['id']==p['device'])
                    target['muse']=not target['muse']
                    a['muse']=a['muse'] or target['muse']
                elif cmd=='logoutHere':
                    if self.startup_task or self.pending:
                        raise Problem('请先完成当前检测或登录。')
                    await self.logout_here(state,a,p)
                    try:
                        self.vault.commit(state)
                    except (OSError,ValueError):
                        # Remote logout cannot be rolled back. Never reuse the old login.
                        self.vault.data['accounts'][p['id']]=a
                        message='Telegram 已退出本设备，但本地保存失败。请检查数据目录，重启后重新核对登录状态。'
                    return dict(view=self.view(),message=message)
                elif cmd=='end':
                    if not a.get('session'):
                        raise Problem('本设备已退出，请重新登录。')
                    if self.startup_task:
                        raise Problem('检测进行中，请稍后再试。')
                    self.startup_ids.discard(p['id'])
                    async with self.account_network(a['uid']):
                        await self.close_previous(a['uid'])
                        message,_=await check_account(state,a,end=p.get('target'))
                    diagnostic(state,'end',p['id'],check_result_code(a,message))
                else:
                    raise Problem('不支持此操作。')
            self.vault.commit(state)
            if cmd=='prefs' and p.get('checkUpdatesOnStart') is False:
                self.updates.stop_probe()
            return dict(view=self.view(),message=message)

