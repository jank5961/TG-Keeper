import asyncio
import base64
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch
from telethon import types
from keeper.vault import Vault
from keeper import backups,transfer
from keeper.autostart import StartupLink
from keeper.vault import protect
from keeper.service import Manager, Problem, functions, errors, proxy_for, check_account, client_for
from desktop import Bridge,launch,data_directory
from keeper.schedule import DailyReminder
from keeper.tray import Tray
from keeper.service import diagnostic, LOG_LIMIT

class MockClient:
    def __init__(self):
        self.session=Obj(save=lambda:'fake-login-value')
        self.account=Obj(id=42,phone='10001234',first_name='Example',last_name='',photo=None,bot=False)
        self.gone=False
        self.fail=None
        self.disconnects=0
        self.received=[]
        self.inbox=Obj(dialogs=[],messages=[])
        self.created=datetime.now(timezone.utc)-timedelta(days=2)
    async def connect(self):
        if self.fail:
            raise self.fail
    async def send_code_request(self,phone):
        self.received.append(phone)
    async def sign_in(self,*args,**kwargs):
        if 'password' not in kwargs:
            raise errors.SessionPasswordNeededError(None)
    async def get_me(self):
        return self.account
    async def get_input_entity(self,peer):
        assert isinstance(peer,types.PeerUser) and peer.user_id==777000
        return types.InputPeerUser(777000,123)
    async def qr_login(self):
        return Obj(url='local-offline-test',wait=lambda:asyncio.sleep(0))
    async def disconnect(self):
        self.disconnects+=1
    async def log_out(self):
        self.gone=True
        return True
    async def __call__(self,request):
        if isinstance(request,functions.messages.GetPeerDialogsRequest):
            assert len(request.peers)==1 and request.peers[0].peer.user_id==777000
            if isinstance(self.inbox,Exception):
                raise self.inbox
            return self.inbox
        if isinstance(request,functions.account.ResetAuthorizationRequest):
            assert request.hash==123456789
            self.gone=True
            return True
        assert isinstance(request,functions.account.GetAuthorizationsRequest)
        return Obj(authorizations=[
            Obj(current=i==0,hash=i*123456789,device_model='Device '+str(i),app_name='App',
                date_created=self.created,date_active=self.created)
            for i in range(1 if self.gone else 2)
        ])

class LocalTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory=TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.v=Vault(self.directory.name)
        self.addCleanup(self.v.close)
        self.manager=Manager(self.v)
        self.client=MockClient()

    def test_portable_startup_is_independent(self):
        root=Path(self.directory.name)
        with patch.dict('os.environ',LOCALAPPDATA=str(root)),patch('desktop.ROOT',root/'app'):
            self.assertEqual(data_directory(),root/'TG Keeper')
            self.assertEqual(data_directory(True),root/'app'/'local-data')
        with patch('sys.frozen',True,create=True),patch('sys.executable',str(root/'Keeper.exe')):
            self.assertEqual(data_directory(True),root.resolve()/'local-data')
            self.assertEqual(StartupLink(portable=True).args,['--portable'])
        normal=StartupLink(root)
        portable=StartupLink(root,portable=True)
        regular_path=Path(normal.configure('window','off')['path'])
        saved=regular_path.read_bytes()
        self.assertEqual(portable.configure()['mode'],'off')
        link=portable.configure('tray','off')
        self.assertEqual(link['mode'],'tray')
        self.assertNotEqual(Path(link['path']),regular_path)
        self.assertIn('--portable',portable._args('tray'))
        self.assertNotIn('--portable',normal._args('window'))
        portable.configure('off','tray')
        self.assertEqual(regular_path.read_bytes(),saved)
        reminder=DailyReminder(portable=True)
        self.assertTrue(reminder.arguments.endswith('--portable --due-check'))
        names=[]
        for item in (DailyReminder(),reminder):
            with patch.object(item,'_read',side_effect=lambda folder,name:names.append(name)):
                item._configure(Obj(GetFolder=lambda path:None),'test-user',None,None)
        self.assertNotEqual(*names)

    async def test_portable_vault_backup_and_move(self):
        account=deepcopy(await self.add())
        original=self.v.path.read_bytes()
        app=Path(self.directory.name)/'便携目录'
        app.mkdir()
        home=app/'local-data'
        v=Vault(home,portable=True)
        self.addCleanup(v.close)
        with self.assertRaises(OSError):
            Vault(home,portable=True)
        manager=Manager(v)
        run=manager.execute
        self.assertEqual(manager.gate(),dict(setup=True,portable=True))
        password='portable-pass'
        await run('setupPassword',dict(password=password,confirm=password))
        self.assertTrue(manager.view()['portable'])
        self.assertEqual(manager.view()['accounts'],[])
        for cmd in ('storagePick','storageMove'):
            with self.assertRaisesRegex(Problem,'便携'):
                await run(cmd,{})
        v.commit(dict(v.data,accounts=[dict(account,name='便携资料')]))
        await run('prefs',dict(backupDays=7))
        await run('backupCreate',dict(automatic=True))
        inventory=await run('backupList',{})
        self.assertEqual(Path(inventory['folder']),home/'资料备份')
        self.assertEqual(len(inventory['files']),1)
        key=inventory['files'][0]['id']
        await run('backupCreate',{})
        self.assertEqual(len((await run('backupList',{}))['files']),2)
        await run('profile',dict(id=0,name='新备注',phoneNote='',email='',group='备用'))
        digest=(await run('backupPreview',dict(id=key)))['preview']['digest']
        with self.assertRaises(Problem):
            await run('backupRestore',dict(id=key,password='wrong',digest=digest))
        self.assertEqual(v.read()['accounts'][0]['name'],'新备注')
        await run('backupRestore',dict(id=key,password=password,digest=digest))
        self.assertEqual(v.read()['accounts'][0]['name'],'便携资料')
        (home/'资料备份'/key).write_bytes(b'invalid')
        saved=v.path.read_bytes()
        with self.assertRaises(Problem):
            await run('backupPreview',dict(id=key))
        self.assertEqual(v.path.read_bytes(),saved)
        await run('storageEnhance',dict(password=password))
        self.assertTrue((await run('lock',{}))['portable'])
        v.close()
        moved=app.rename(app.with_name('移动后'))
        reopened=Vault(moved/'local-data',portable=True)
        self.addCleanup(reopened.close)
        await Manager(reopened).execute('unlock',dict(password=password))
        self.assertEqual(reopened.data['accounts'][0]['name'],'便携资料')
        self.assertEqual(backups.folder(reopened),moved/'local-data'/'资料备份')
        self.assertEqual(self.v.path.read_bytes(),original)

    def test_portable_refuses_shared_storage(self):
        root=Path(self.directory.name)
        for name in ('location.dat','storage.id','accounts.vault'):
            home=root/name.split('.')[0]
            home.mkdir()
            if name=='accounts.vault':
                self.v.commit(self.v.data)
                (home/name).hardlink_to(self.v.path)
            else:
                (home/name).write_bytes(b'foreign')
            with self.assertRaises(OSError):
                Vault(home,portable=True)
            self.assertFalse((home/'keeper.lock').exists())

    def test_atomic_encrypted_store(self):
        with self.assertRaises(OSError):
            Vault(self.directory.name)
        state=deepcopy(self.v.data)
        state['app']={'id':3,'hash':'sample-hash-for-test'}
        self.v.commit(state)
        original=self.v.path.read_bytes()
        self.assertNotIn(b'sample-hash-for-test',original)
        with patch('keeper.vault.os.replace',side_effect=OSError):
            with self.assertRaises(OSError):
                self.v.commit(dict(state,app={}))
        self.assertEqual(self.v.read(),state)
        self.assertEqual(self.v.path.read_bytes(),original)
        self.assertFalse(list(Path(self.directory.name).glob('*.tmp')))
        self.v.close()
        self.v.path.write_bytes(original[:-16])
        with self.assertRaises(OSError):
            Vault(self.directory.name)
        self.assertEqual(self.v.path.read_bytes(),original[:-16])

    async def add(self,method='phone'):
        run=self.manager.execute
        await run('setupPassword',dict(password='first-pass',confirm='first-pass'))
        with patch('keeper.service.client_for',return_value=self.client):
            reply=await run('begin',{'method':method,'phone':'+10001234'})
            if method=='phone':
                self.assertEqual(reply['step'],'code')
                self.assertEqual((await run('finish',{'value':'test-otp'}))['step'],'password')
            else:
                self.assertIn('data:image/png',reply['image'])
                await asyncio.sleep(.02)
            result=await run('finish',{'value':'test-password'})
        self.assertEqual(result['step'],'connected')
        return self.v.data['accounts'][0]

    async def test_batch_group_is_atomic_and_preserves_identity(self):
        a=await self.add()
        state=deepcopy(self.v.data)
        state['accounts']=[dict(a,uid=i,name=str(i),session='mock-'+str(i),listPosition=3-i) for i in range(4)]
        state['accounts'][1].update(status='signedOut',session='')
        self.v.commit(state)
        run=self.manager.execute
        for ids in (None,[],[0,0],[2,1],[3,-1],[0,4],[True],[0,'3']):
            with self.assertRaises(Problem):
                await run('moveGroup',dict(ids=ids,group='',newGroup='测试组'))
        for group,new in (('不存在',''),('','常用'),('','  ')):
            with self.assertRaises(Problem):
                await run('moveGroup',dict(ids=[0,2],group=group,newGroup=new))
        self.assertEqual(self.v.read(),state)
        with patch.object(self.v,'commit',side_effect=OSError):
            with self.assertRaises(OSError):
                await run('moveGroup',dict(ids=[2,0],group='',newGroup='测试组'))
        self.assertEqual(self.v.data,state)
        result=await run('moveGroup',dict(ids=[2,0],group='',newGroup='测试组'))
        self.assertEqual(result['changed'],2)
        for i in (0,2):
            state['accounts'][i]['group']='测试组'
        self.assertEqual(self.v.read()['accounts'],state['accounts'])
        self.assertEqual((await run('moveGroup',dict(ids=[2,3],group='测试组')))['changed'],1)
        self.assertEqual((await run('moveGroup',dict(ids=[0,3],group='测试组')))['changed'],0)
        logs=(await run('diagnostics',{}))['entries']
        self.assertEqual([e['count'] for e in logs if e['action']=='moveGroup'],[1,2])

    async def test_undo_group_recovers_only_moved_accounts(self):
        a=await self.add()
        state=deepcopy(self.v.data)
        state['accounts']=[dict(a,uid=i,group=g) for i,g in enumerate(['常用','备用','工作'])]
        self.v.commit(state)
        run=self.manager.execute
        moved=await run('moveGroup',dict(ids=[0,1],group='',newGroup='临时组'))
        undo=dict(token=moved['undo'])
        self.assertNotIn(moved['undo'],json.dumps(self.v.read()))
        await run('profile',dict(id=0,name='新备注',email='',group='临时组'))
        await run('reorder',dict(order=[2,1,0]))
        before=deepcopy(self.v.data)
        with self.assertRaises(Problem):
            await run('undoGroup',dict(token='wrong'))
        with patch.object(self.v,'commit',side_effect=OSError):
            with self.assertRaises(OSError):
                await run('undoGroup',undo)
        self.assertEqual(self.v.data,before)
        await run('undoGroup',undo)
        saved=self.v.read()
        self.assertEqual(saved['groups'],state['groups'])
        self.assertEqual([a['group'] for a in saved['accounts']],['常用','备用','工作'])
        self.assertEqual([a['listPosition'] for a in saved['accounts']],[2,1,0])
        self.assertEqual(saved['accounts'][0]['name'],'新备注')
        self.assertEqual(saved['diagnostics'][0]['action'],'undoGroup')
        with self.assertRaises(Problem):
            await run('undoGroup',undo)
        moved=await run('moveGroup',dict(ids=[0,1,2],group='工作'))
        self.assertEqual(moved['changed'],2)
        await run('profile',dict(id=1,name='变更',email='',group='常用'))
        with self.assertRaisesRegex(Problem,'已变化'):
            await run('undoGroup',dict(token=moved['undo']))
        self.assertEqual([a['group'] for a in self.v.read()['accounts']],['工作','常用','工作'])
        moved=await run('moveGroup',dict(ids=[0],group='备用'))
        self.manager.group_undo['until']=0
        with self.assertRaisesRegex(Problem,'过期'):
            await run('undoGroup',dict(token=moved['undo']))
        await run('lock',{})
        self.assertIsNone(self.manager.group_undo)

    async def test_diagnostics_classify_notice_errors_without_message_text(self):
        await self.add()
        run=self.manager.execute
        async def interrupted(peer,limit):
            yield Obj(id=1,chat_id=777000,message='secret-body',date=self.client.created)
            raise errors.AuthKeyUnregisteredError(None)
        self.client.iter_messages=interrupted
        with patch('keeper.service.client_for',return_value=self.client):
            with self.assertRaisesRegex(Problem,'AUTH_KEY_UNREGISTERED'):
                await run('readOfficial',dict(id=0,request=1))
            self.client.fail=TimeoutError('secret-error')
            with self.assertRaisesRegex(Problem,'超时'):
                await run('readOfficial',dict(id=0,request=2))
        logs=(await run('diagnostics',{}))['entries']
        self.assertEqual([e['code'] for e in logs if e['action']=='readOfficial'],['TIMEOUT','AUTH_KEY_UNREGISTERED'])
        self.assertNotIn('secret-',json.dumps(self.v.read()))

    async def test_diagnostics_safe_bounded_and_locked(self):
        await self.add()
        run=self.manager.execute
        async def mock_check(state,a,**kwargs):
            return await check_account(state,a,lambda *_:self.client,**kwargs)
        with patch('keeper.service.check_account',side_effect=mock_check):
            for exc in (TimeoutError('raw-secret'),errors.SessionRevokedError(None)):
                self.client.fail=exc
                await run('check',dict(id=0))
        logs=(await run('diagnostics',{}))['entries']
        self.assertEqual([(e['id'],e['code']) for e in logs],[(0,'SESSION_REVOKED'),(0,'TIMEOUT'),(0,'OK')])
        self.assertNotIn('diagnostics',self.manager.view())
        self.assertNotIn(b'SESSION_REVOKED',self.v.path.read_bytes())
        for secret in ('10001234','Example','test-password','test-otp','fake-login-value','raw-secret'):
            self.assertNotIn(secret,json.dumps(logs))
        state=self.v.read()
        self.assertEqual(state['diagnostics'][0]['code'],'SESSION_REVOKED')
        for i in range(LOG_LIMIT+3):
            diagnostic(state,'check',i)
        self.assertEqual(len(state['diagnostics']),LOG_LIMIT)
        self.assertEqual(state['diagnostics'][-1]['id'],3)
        with self.assertRaises(Problem):
            await run('clearDiagnostics',{})
        before=deepcopy(self.v.data['accounts'])
        await run('clearDiagnostics',dict(confirmed=True))
        self.assertEqual(self.v.read()['diagnostics'],[])
        self.assertEqual(self.v.read()['accounts'],before)
        await run('lock',{})
        for command in ('diagnostics','clearDiagnostics','moveGroup'):
            with self.assertRaises(Problem):
                await run(command,dict(confirmed=True))

    async def test_list_order_persists_without_changing_account_targets(self):
        a=await self.add()
        state=deepcopy(self.v.data)
        state['accounts']=[dict(a,uid=i,name=str(i),session='mock-'+str(i)) for i in (42,77,88)]
        self.v.commit(state)
        run=self.manager.execute
        for invalid in (None,[0,0,2],[0,1],[0,1,3],[True,0,2],[2,-1,0]):
            with self.assertRaises(Problem):
                await run('reorder',dict(order=invalid))
        self.assertNotIn('listPosition',self.v.read()['accounts'][0])
        await run('reorder',dict(order=[2,0,1]))
        self.assertEqual([a['session'] for a in self.v.read()['accounts']],['mock-42','mock-77','mock-88'])
        await run('profile',dict(id=1,name='changed',group='常用',email=''))
        self.v.close()
        with_vault=Vault(self.directory.name)
        self.addCleanup(with_vault.close)
        manager=Manager(with_vault)
        view=(await manager.execute('unlock',dict(password='first-pass')))['view']
        self.assertEqual([a['id'] for a in sorted(view['accounts'],key=lambda x:x['listPosition'])],[2,0,1])
        self.assertEqual(view['accounts'][1]['name'],'changed')
        self.assertEqual(with_vault.data['accounts'][1]['uid'],77)

    async def test_logout_here_retains_profile_and_allows_relogin(self):
        a=await self.add()
        a.update(name='本地备注',group='工作',phoneNote='保留')
        await check_account(self.v.data,a,lambda *_:self.client)
        self.v.commit(self.v.data)
        current=a['devices'][0]
        payload=dict(id=0,device=current['id'],created=current['created'],count=2,confirmed=True)
        run=self.manager.execute
        self.manager.official[a['uid']]={'status':'ok'}
        self.client.log_out=AsyncMock(return_value=True)
        with patch('keeper.service.client_for',return_value=self.client):
            reply=await run('logoutHere',payload)
        self.client.log_out.assert_awaited_once_with()
        self.assertEqual(reply['view']['accounts'],[])
        self.assertNotIn('本地备注',str(reply['view']))
        self.assertEqual(self.v.read()['accounts'][0]['devices'],[])
        self.assertNotIn(a['uid'],self.manager.official)
        self.assertIsNone(self.v.read()['accounts'][0]['session'])
        for cmd in ('check','end','readOfficial','logoutHere'):
            with self.assertRaises(Problem):
                await run(cmd,dict(payload,request=1))
        with patch('keeper.service.client_for',return_value=self.client):
            await run('begin',dict(method='phone',phone='+10001234'))
            await run('finish',dict(value='test-otp'))
            result=await run('finish',dict(value='test-password'))
        self.assertEqual(result['index'],0)
        self.assertEqual(result['view']['accounts'][0]['name'],'本地备注')
        saved,=self.v.read()['accounts']
        self.assertEqual((saved['name'],saved['group'],saved['phoneNote']),('本地备注','工作','保留'))
        self.assertTrue(saved['session'])

    async def test_relogin_reclaims_position_after_visible_accounts_move(self):
        a=await self.add()
        state=deepcopy(self.v.data)
        state['accounts']=[dict(a,status='signedOut',session=None,listPosition=1),
                           dict(a,uid=71,listPosition=0),dict(a,uid=72,listPosition=2)]
        self.v.commit(state)
        run=self.manager.execute
        await run('reorder',dict(order=[2,1]))
        with patch('keeper.service.client_for',return_value=self.client):
            await run('begin',dict(method='phone',phone='+10001234'))
            await run('finish',dict(value='test-otp'))
            result=await run('finish',dict(value='test-password'))
        self.assertEqual(result['index'],0)
        ordered=sorted(result['view']['accounts'],key=lambda row:row['listPosition'])
        self.assertEqual([row['id'] for row in ordered],[2,0,1])

    async def test_logout_here_requires_current_device_and_live_confirmation(self):
        a=await self.add()
        self.client.created=datetime.now(timezone.utc)
        await check_account(self.v.data,a,lambda *_:self.client)
        self.v.commit(self.v.data)
        current,other=a['devices']
        p=dict(id=0,device=current['id'],created=current['created'],count=2,confirmed=True)
        run=self.manager.execute
        self.client.log_out=AsyncMock(return_value=False)
        with patch('keeper.service.client_for',return_value=self.client):
            saved=self.v.path.read_bytes()
            for change in (dict(confirmed=False),dict(device=other['id']),dict(created=0),dict(count=1)):
                with self.assertRaises(Problem):
                    await run('logoutHere',dict(p,**change))
            self.assertEqual(self.v.path.read_bytes(),saved)
            self.client.account.id=777
            with self.assertRaisesRegex(Problem,'账号不符'):
                await run('logoutHere',p)
            self.client.account.id=a['uid']
            self.client.gone=True
            with self.assertRaisesRegex(Problem,'设备列表已变化'):
                await run('logoutHere',p)
            a['devices']=[current]
            self.v.commit(self.v.data)
            p['count']=1
            with self.assertRaisesRegex(Problem,'仅剩本机'):
                await run('logoutHere',p)
            self.client.log_out.assert_not_awaited()
            p['lastDeviceAck']=True
            with self.assertRaisesRegex(Problem,'未确认'):
                await run('logoutHere',p)
            self.assertTrue(self.v.read()['accounts'][0]['session'])
            self.client.log_out.return_value=True
            await run('logoutHere',p)
            self.assertIsNone(self.v.read()['accounts'][0]['session'])

    async def test_logout_here_warns_if_persistence_fails(self):
        a=await self.add()
        await check_account(self.v.data,a,lambda *_:self.client)
        current=a['devices'][0]
        p=dict(id=0,device=current['id'],created=current['created'],count=2,confirmed=True)
        with patch('keeper.service.client_for',return_value=self.client),patch.object(self.v,'commit',side_effect=OSError):
            reply=await self.manager.execute('logoutHere',p)
        self.assertIn('本地保存失败',reply['message'])
        self.assertEqual(reply['view']['accounts'],[])
        self.assertIsNone(self.v.data['accounts'][0]['session'])

    async def test_hidden_profiles_keep_stable_ids_and_positions(self):
        a=await self.add()
        state=deepcopy(self.v.data)
        state['accounts']=[dict(a,uid=i,status=status,session=None if status=='signedOut' else 'mock')
                           for i,status in enumerate(('signedOut','expired','signedOut','cached'),101)]
        state['plugins']={'profile':dict(enabled=True,uids=[101,102,103,104],option='note',log=[])}
        self.v.commit(state)
        manager=Manager(self.v)
        run=manager.execute
        view=(await run('unlock',dict(password='first-pass')))['view']
        self.assertEqual([a['id'] for a in view['accounts']],[1,3])
        self.assertEqual(view['plugins'][0]['scope'],[1,3])
        result=await run('plugin',dict(key='profile',action='run'))
        self.assertEqual(result['report']['total'],2)
        with self.assertRaises(Problem):
            await run('reorder',dict(order=[3,1,0,2]))
        await run('reorder',dict(order=[3,1]))
        self.assertEqual([a['listPosition'] for a in manager.view()['accounts']],[3,1])
        with self.assertRaises(Problem):
            await run('muse',dict(id=2))
        await run('profile',dict(id=3,name='正确账号',group='常用',email=''))
        self.assertEqual(self.v.read()['accounts'][3]['name'],'正确账号')

    async def test_phone_retry_code_and_password_in_place(self):
        run=self.manager.execute
        await run('setupPassword',dict(password='first-pass',confirm='first-pass'))
        self.client.sign_in=AsyncMock(side_effect=[
            errors.PhoneCodeInvalidError(None),errors.SessionPasswordNeededError(None),
            errors.PasswordHashInvalidError(None),None])
        with patch('keeper.service.client_for',return_value=self.client) as factory:
            await run('begin',dict(method='phone',phone='+10001234'))
            deadline=self.manager.pending['expires']
            for code in ('   ','wrong-code'):
                reply=await run('finish',dict(value=code))
                self.assertEqual(reply['step'],'code')
                self.assertIn('登录码',reply['retry'])
            self.assertEqual(self.client.sign_in.await_count,1)
            self.assertEqual(await run('finish',dict(value='test-otp')),dict(step='password'))
            reply=await run('finish',dict(value='wrong-pass'))
            self.assertEqual(reply['step'],'password')
            self.assertIn('密码错误',reply['retry'])
            self.assertEqual(self.client.disconnects,0)
            self.assertEqual(self.manager.pending['expires'],deadline)
            self.assertEqual(self.v.data['accounts'],[])
            self.assertEqual((await run('finish',dict(value=' correct-pass ')))['step'],'connected')
            self.client.sign_in.assert_awaited_with(password=' correct-pass ')
            factory.assert_called_once()
        self.assertEqual(self.client.received,['+10001234'])
        self.assertIsNone(self.manager.pending)
        saved=json.dumps(self.v.read())
        for secret in ('wrong-code','test-otp','wrong-pass','correct-pass'):
            self.assertNotIn(secret,saved)

    async def test_qr_retry_password_without_rescan(self):
        run=self.manager.execute
        await run('setupPassword',dict(password='first-pass',confirm='first-pass'))
        wait=AsyncMock(side_effect=errors.SessionPasswordNeededError(None))
        self.client.qr_login=AsyncMock(return_value=Obj(url='offline',wait=wait))
        self.client.sign_in=AsyncMock(side_effect=[errors.PasswordHashInvalidError(None),None])
        with patch('keeper.service.client_for',return_value=self.client) as factory:
            self.assertEqual((await run('begin',dict(method='qr')))['step'],'qr')
            await asyncio.sleep(0)
            self.assertEqual(await run('finish',{}),dict(step='password'))
            reply=await run('finish',dict(value='wrong-pass'))
            self.assertEqual(reply['step'],'password')
            self.assertIn('密码错误',reply['retry'])
            self.assertEqual(self.client.disconnects,0)
            self.assertEqual(self.client.sign_in.await_count,1)
            self.assertEqual((await run('finish',dict(value='correct-pass')))['step'],'connected')
            factory.assert_called_once()
        wait.assert_awaited_once()
        self.client.qr_login.assert_awaited_once()
        self.assertEqual(self.client.received,[])
        self.assertIsNone(self.manager.pending)

    async def test_login_retry_stops_on_expiry_limit_or_cancel(self):
        run=self.manager.execute
        await run('setupPassword',dict(password='first-pass',confirm='first-pass'))
        with patch('keeper.service.client_for',return_value=self.client):
            for exc in (errors.PhoneCodeExpiredError(None),errors.FloodWaitError(None,capture=5)):
                await run('begin',dict(method='phone',phone='+10001234'))
                self.client.sign_in=AsyncMock(side_effect=exc)
                with self.assertRaises(type(exc)):
                    await run('finish',dict(value='test-otp'))
                self.assertIsNone(self.manager.pending)
            for cancel in (True,False):
                await run('begin',dict(method='phone',phone='+10001234'))
                self.client.sign_in=AsyncMock(side_effect=[
                    errors.SessionPasswordNeededError(None),errors.PasswordHashInvalidError(None)])
                await run('finish',dict(value='test-otp'))
                await run('finish',dict(value='wrong-pass'))
                if cancel:
                    await run('cancel',{})
                else:
                    self.manager.pending['expires']=0
                with self.assertRaisesRegex(Problem,'超时'):
                    await run('finish',dict(value='late-pass'))
                self.assertIsNone(self.manager.pending)
        self.assertEqual(self.client.disconnects,4)
        self.assertEqual(self.v.data['accounts'],[])

    async def test_phone_profile_and_redaction(self):
        await self.add()
        await self.manager.execute('profile',dict(id=0,email='demo@example.org',name='测试',group='备用'))
        data=json.dumps(self.v.read())
        self.assertNotIn('test-otp',data)
        self.assertNotIn('test-password',data)
        self.assertEqual(self.v.read()['accounts'][0]['name'],'测试')
        view=json.dumps(self.manager.view())
        self.assertNotIn('fake-login-value',view)
        self.assertNotIn('10001234',view)

    def test_hello_only_accepts_completed_verification(self):
        from keeper import hello
        with patch('keeper.hello.invoke',return_value=0) as native:
            self.assertEqual(hello.verify(0,'message'),'unavailable')
            self.assertEqual(hello.verify(1,''),'unavailable')
            native.assert_not_called()
            self.assertEqual(hello.verify(1,'message'),'verified')
            for result in (-1,1,2,3,4,5,6,7):
                native.return_value=result
                self.assertNotEqual(hello.verify(1,'message'),'verified')
            native.side_effect=TimeoutError
            self.assertEqual(hello.verify(1,'message'),'unavailable')

    async def test_hello_enrollment_unlock_and_fallback(self):
        await self.add()
        run=self.manager.execute
        self.manager.window_handle=lambda:123
        setup=dict(enabled=True,password='first-pass')
        with patch('keeper.hello.verify',return_value='verified') as verify:
            with self.assertRaises(Problem):
                await run('helloPhone',dict(id=0,verified=True))
            with self.assertRaises(Problem):
                await run('prefs',dict(windowsHello=True))
            with self.assertRaises(Problem):
                await run('helloSet',dict(setup,password='wrong'))
            verify.assert_not_called()
            verify.return_value='cancelled'
            with self.assertRaises(Problem):
                await run('helloSet',setup)
            self.assertFalse(self.manager.view()['windowsHello'])
            verify.return_value='verified'
            await run('helloSet',setup)
            self.assertTrue(self.v.read()['windowsHello'])
            self.assertTrue((await run('lock',{}))['hello'])
            for reason in ('cancelled','busy','notConfigured','unavailable','exhausted',True,None):
                verify.return_value=reason
                with self.assertRaises(Problem):
                    await run('helloUnlock',dict(verified=True))
                with self.assertRaises(Problem):
                    await run('view',{})
            verify.return_value='verified'
            self.assertIn('view',await run('helloUnlock',{}))
            verify.assert_called_with(123,'解锁 TG Keeper')
            approval=await run('helloPhone',dict(id=0))
            self.assertNotIn('number',approval)
            self.assertEqual((await run('displayPhone',dict(id=0,**approval)))['number'],'+10001234')
            verify.return_value='cancelled'
            with self.assertRaises(Problem):
                await run('helloPhone',dict(id=0))
            await run('lock',{})
            await run('unlock',dict(password='first-pass'))
            self.manager.window_handle=None
            await run('helloSet',dict(enabled=False,password='first-pass'))
            self.assertFalse(self.v.read()['windowsHello'])
            await run('lock',{})
            with self.assertRaises(Problem):
                await run('helloUnlock',{})

    async def test_hello_cannot_decrypt_protected_vault(self):
        await self.add()
        run=self.manager.execute
        self.manager.window_handle=lambda:321
        with patch('keeper.hello.verify',return_value='verified') as verify:
            await run('helloSet',dict(enabled=True,password='first-pass'))
            await run('storageEnhance',dict(password='first-pass'))
            gate=await run('lock',{})
            self.assertTrue(gate['enhanced'])
            self.assertNotIn('hello',gate)
            with self.assertRaises(Problem):
                await run('helloUnlock',{})
            self.assertTrue(self.v.sealed)
            self.assertEqual(verify.call_count,1)
            await run('unlock',dict(password='first-pass'))
            approval=await run('helloPhone',dict(id=0))
            self.assertEqual((await run('displayPhone',dict(id=0,**approval)))['number'],'+10001234')

    async def test_hello_phone_wait_for_foreground(self):
        await self.add()
        self.manager.window_handle=lambda:123
        run=self.manager.execute
        self.v.data['accounts'].append(dict(self.v.data['accounts'][0],uid=88,phone='+10009999'))
        with patch('keeper.hello.verify',return_value='verified'):
            await run('helloSet',dict(enabled=True,password='first-pass'))
            async def approve():
                reply=await run('helloPhone',dict(id=0))
                self.assertEqual(set(reply),{'ticket','validMs'})
                self.assertEqual(reply['validMs'],10000)
                return dict(id=0,ticket=reply['ticket'])
            item=await approve()
            with self.assertRaises(Problem):
                await run('displayPhone',dict(item,id=1))
            item=await approve()
            await run('cancelPhone',item)
            with self.assertRaises(Problem):
                await run('displayPhone',item)
            item=await approve()
            with patch('keeper.service.time.monotonic',return_value=self.manager.phone_approval[3]+1):
                with self.assertRaises(Problem):
                    await run('displayPhone',item)
            item=await approve()
            await run('lock',{})
            await run('unlock',dict(password='first-pass'))
            with self.assertRaises(Problem):
                await run('displayPhone',item)
            item=await approve()
            self.v.data['accounts'][0]['phoneSeen']+=1
            self.assertEqual((await run('displayPhone',item))['number'],'+10001234')
            with self.assertRaises(Problem):
                await run('displayPhone',item)

    async def test_hello_reopen_and_system_status(self):
        await self.add()
        self.manager.window_handle=lambda:123
        with patch('keeper.hello.verify',return_value='verified'):
            await self.manager.execute('helloSet',dict(enabled=True,password='first-pass'))
        self.v.close()
        v=Vault(self.directory.name)
        self.addCleanup(v.close)
        manager=Manager(v)
        self.assertTrue((await manager.execute('gate',{}))['hello'])
        with self.assertRaises(Problem):
            await manager.execute('helloUnlock',{})
        manager.window_handle=lambda:456
        with patch('keeper.hello.verify',return_value='verified'):
            result=await manager.execute('helloUnlock',{})
        self.assertTrue(result['view']['windowsHello'])
        with patch('keeper.hello.availability',return_value='disabled'):
            self.assertEqual(await manager.execute('helloStatus',{}),dict(status='disabled'))

    async def test_vault_encryption_and_rekey(self):
        await self.add()
        run=self.manager.execute
        original=self.v.path.read_bytes()
        with patch('keeper.vault.os.replace',side_effect=OSError):
            with self.assertRaises(Problem):
                await run('storageEnhance',dict(password='first-pass'))
        self.assertFalse(self.v.enhanced)
        self.assertEqual(original,self.v.path.read_bytes())
        with self.assertRaises(Problem):
            await run('storageEnhance',dict(password='wrong'))
        await run('storageEnhance',dict(password='first-pass'))
        envelope=json.loads(protect(self.v.path.read_bytes(),decrypt=True))
        self.assertNotIn('accounts',envelope)
        self.assertNotIn('first-pass',json.dumps(envelope))
        payload=base64.b64decode(envelope['payload'])
        with self.assertRaises(OSError):
            protect(payload,decrypt=True)
        await run('lock',{})
        self.assertIsNone(self.v.key)
        self.assertEqual(self.v.data['accounts'],[])
        with self.assertRaises(Problem):
            await run('storagePick',{})
        with self.assertRaises(Problem):
            await run('unlock',dict(password='wrong'))
        await run('unlock',dict(password='first-pass'))
        await run('changePassword',dict(current='first-pass',new='新密码-abc123'))
        self.v.close()
        vault=Vault(self.directory.name)
        self.addCleanup(vault.close)
        manager=Manager(vault)
        self.assertTrue(vault.sealed)
        self.assertFalse((await manager.execute('gate',{}))['setup'])
        with self.assertRaises(Problem):
            await manager.execute('unlock',dict(password='first-pass'))
        self.assertEqual(vault.data['accounts'],[])
        result=await manager.execute('unlock',dict(password='新密码-abc123'))
        self.assertTrue(result['view']['enhanced'])
        self.assertEqual(vault.read()['accounts'][0]['session'],'fake-login-value')
        self.assertIn(0,manager.startup_ids)

    async def test_storage_directory_and_restart(self):
        await self.add()
        run=self.manager.execute
        await run('backupCreate',{})
        await run('storageEnhance',dict(password='first-pass'))
        original=self.v.path
        old=original.read_bytes()
        with TemporaryDirectory() as root:
            dest=Path(root)/'资料 测试'
            dest.mkdir()
            self.manager.pick_folder=lambda:str(dest)
            plan=await run('storagePick',{})
            self.assertEqual(plan['plan']['backups'],1)
            with self.assertRaises(Problem):
                await run('storageMove',dict(token='fake',password='first-pass'))
            result=await run('storageMove',dict(token=plan['token'],password='first-pass'))
            self.assertEqual(result['view']['dataDir'],plan['plan']['path'])
            self.assertEqual(original.read_bytes(),old)
            self.assertEqual(old,self.v.path.read_bytes())
            self.assertEqual(len((await run('backupList',{}))['files']),1)
            with self.assertRaises(OSError):
                Vault(self.directory.name)
            with self.assertRaises(OSError):
                Vault(self.v.path.parent)
            await run('prefs',dict(idle=30))
            self.assertEqual(original.read_bytes(),old)
            self.v.close()
            fresh=Vault(self.directory.name)
            try:
                self.assertTrue(fresh.sealed)
                answer=await Manager(fresh).execute('unlock',dict(password='first-pass'))
                self.assertEqual(answer['view']['prefs']['idle'],30)
                self.assertEqual(fresh.path,self.v.path)
            finally:
                fresh.close()
            self.v.path.rename(self.v.path.with_suffix('.offline'))
            with self.assertRaises(OSError):
                Vault(self.directory.name)
            self.assertFalse(self.v.path.exists())

    async def test_migration_failure_no_overwrite(self):
        await self.add()
        run=self.manager.execute
        original=self.v.path
        with TemporaryDirectory() as root:
            self.manager.pick_folder=lambda:root
            plan=await run('storagePick',{})
            target=Path(plan['plan']['path'])
            payload=dict(token=plan['token'],password='first-pass',removeOriginal=True)
            with patch('keeper.storage.atomic_write',side_effect=OSError):
                with self.assertRaises(Problem):
                    await run('storageMove',payload)
            self.assertEqual(self.v.path,original)
            self.assertTrue(original.exists())
            self.assertFalse(target.exists())
            plan=await run('storagePick',{})
            target.mkdir()
            other=target/'accounts.vault'
            other.write_bytes(b'existing')
            with self.assertRaises(Problem):
                await run('storageMove',dict(payload,token=plan['token']))
            self.assertEqual(other.read_bytes(),b'existing')
            self.assertTrue(original.exists())
            self.manager.pick_folder=lambda:None
            self.assertTrue((await run('storagePick',{}))['cancelled'])
            self.manager.pick_folder=lambda:self.directory.name
            with self.assertRaises(Problem):
                await run('storagePick',{})

    async def test_modified_source_blocks_migration(self):
        await self.add()
        run=self.manager.execute
        with TemporaryDirectory() as root:
            self.manager.pick_folder=lambda:root
            plan=await run('storagePick',{})
            damaged=self.v.path.read_bytes()[:-2]
            self.v.path.write_bytes(damaged)
            with self.assertRaises(Problem):
                await run('storageMove',dict(token=plan['token'],password='first-pass',removeOriginal=True))
            self.assertEqual(self.v.path.read_bytes(),damaged)
            self.assertFalse(Path(plan['plan']['path']).exists())
            self.assertFalse((self.v.home/'location.dat').exists())
            with self.assertRaises(OSError):
                await run('prefs',dict(idle=15))

    async def test_move_remove_only_verified_files(self):
        await self.add()
        run=self.manager.execute
        original=self.v.path
        untouched=original.parent/'keep.txt'
        untouched.write_text('keep')
        await run('backupCreate',{})
        saved=next((original.parent/'资料备份').glob('*.tkp'))
        with TemporaryDirectory() as root:
            self.manager.pick_folder=lambda:root
            plan=await run('storagePick',{})
            await run('storageMove',dict(token=plan['token'],password='first-pass',removeOriginal=True))
            self.assertFalse(original.exists())
            self.assertFalse(saved.exists())
            self.assertEqual(untouched.read_text(),'keep')
            self.assertEqual(len((await run('backupList',{}))['files']),1)
            self.v.close()
            fresh=Vault(self.directory.name)
            try:
                self.assertEqual(fresh.data['accounts'][0]['uid'],42)
            finally:
                fresh.close()

    async def test_scoped_plugins(self):
        a=await self.add()
        run=self.manager.execute
        self.v.data['accounts'].append(dict(a,uid=888,name='第二个'))
        async def operation(action,**kwargs):
            return await run('plugin',dict(key='profile',action=action,**kwargs))
        with self.assertRaises(Problem):
            await run('plugin',dict(key='../other',action='install'))
        first=(await operation('install'))['view']['plugins'][0]
        self.assertFalse(first['enabled'])
        self.assertEqual(first['scope'],[])
        await operation('enable')
        with self.assertRaises(Problem):
            await operation('run')
        for scope in ([1,1],[2],[True],[-1]):
            with self.assertRaises(Problem):
                await operation('configure',scope=scope,option='note')
        await operation('configure',scope=[1],option='note')
        self.v.data['accounts'].reverse()
        result=await operation('run',scope=[1])
        self.assertEqual(result['report'],dict(total=1,findings=[dict(id=0,reason='缺少手机号备注')]))
        self.assertEqual(result['view']['plugins'][0]['scope'],[0])
        self.assertNotIn('fake-login-value',json.dumps(result))
        self.assertNotIn('10001234',json.dumps(result))
        await operation('disable')
        with self.assertRaises(Problem):
            await operation('run')
        await operation('remove')
        self.assertNotIn('profile',self.v.read()['plugins'])
        self.assertEqual(len(self.v.read()['accounts']),2)
        for action in ('install','enable','configure','run'):
            result=await run('plugin',dict(key='devices',action=action,scope=[1],option='3'))
        self.assertEqual(result['report']['findings'][0]['reason'],'设备数量待核实')
        self.assertEqual(len(self.v.read()['plugins']['devices']['log']),1)

    async def test_cross_pc_selected_profiles_and_rollback_backup(self):
        a=await self.add()
        run=self.manager.execute
        state=deepcopy(self.v.data)
        state['groups'].insert(0,'客户组')
        state['accounts']=[dict(a,name='原账号',group='客户组',email='old@example.org',phoneNote='原备注'),
                           dict(a,uid=43,name='未勾选更新'),dict(a,uid=44,name='未匹配'),
                           dict(a,uid=45,status='signedOut',session=None)]
        self.v.commit(state)
        self.manager.pick_folder=lambda:self.directory.name
        pick=await run('transferPick',{'direction':'export'})
        phrase='仅用于测试的独立迁移密码-2026'
        export=dict(token=pick['token'],ids=[0,1,2],passphrase=phrase,repeat=phrase,password='first-pass')
        for invalid in (dict(ids=[3]),dict(ids=[0,0]),dict(ids=[False]),dict(repeat='different'),
                        dict(passphrase='short',repeat='short'),dict(token='not-issued')):
            with self.assertRaises(Problem):
                await run('transferExport',dict(export,**invalid))
        self.assertFalse(list(Path(self.directory.name).glob('*.tkm')))
        path=Path((await run('transferExport',export))['path'])
        self.assertIsNone(self.manager.transfer_job)
        for secret in (phrase,'原备注','example.org','fake-login-value','first-pass'):
            self.assertNotIn(secret.encode(),path.read_bytes())
        data=transfer._snapshot(state,[0,1,2])
        self.assertEqual(set(data['profiles'][0]),{'uid','name','group','phoneNote','email'})
        self.assertEqual(len(data['profiles']),3)
        # Different library, different order, different app password and sessions.
        new=Vault(Path(self.directory.name)/'target')
        self.addCleanup(new.close)
        target=Manager(new)
        apply=target.execute
        target.pick_transfer_file=lambda:path
        await apply('setupPassword',dict(password='new-machine',confirm='new-machine'))
        current=deepcopy(new.data)
        current['accounts']=[dict(a,uid=43,name='本机 43',session='target-first'),
                             dict(a,name='本机 42',session='target-second',muse=True,listPosition=0),
                             dict(a,uid=44,status='signedOut',session=None)]
        new.commit(current)
        await apply('storageEnhance',dict(password='new-machine'))
        selected=await apply('transferPick',dict(direction='import'))
        params=dict(token=selected['token'],passphrase=phrase)
        preview=(await apply('transferPreview',params))['preview']
        self.assertEqual([c['id'] for c in preview['changes']],[1,0])
        self.assertEqual(preview['skipped'],1)
        self.assertNotIn('old@example.org',str(preview))
        self.assertNotIn(phrase,str(target.transfer_job))
        confirm=dict(token=selected['token'],ids=[1],password='new-machine')
        for invalid in (dict(ids=[0,2]),dict(ids=[1,1]),dict(password='first-pass')):
            with self.assertRaises(Problem):
                await apply('transferApply',dict(confirm,**invalid))
        with patch('keeper.backups.write',side_effect=OSError):
            with self.assertRaises(Problem):
                await apply('transferApply',confirm)
        self.assertEqual(new.read()['accounts'],current['accounts'])
        result=await apply('transferApply',confirm)
        self.assertEqual(result['count'],1)
        stored=new.read()
        expected=deepcopy(current['accounts'])
        expected[1].update(name='原账号',group='客户组',email='old@example.org',phoneNote='原备注')
        self.assertEqual(stored['accounts'],expected)
        self.assertIn('客户组',stored['groups'])
        self.assertIsNone(target.transfer_job)
        backup=backups.inventory(new)['files'][0]['id']
        backups.plan(new,backup,stored)
        self.assertEqual(stored['accounts'],current['accounts'])
        with self.assertRaises(Problem):
            await apply('transferApply',confirm)

    async def test_cross_pc_rejects_tampering_and_stale_preview(self):
        await self.add()
        run=self.manager.execute
        folder=Path(self.directory.name)
        phrase='sample-transfer-pass'
        path=transfer.export(folder,self.v.data,[0],phrase)
        original=path.read_bytes()
        self.manager.pick_transfer_file=lambda:path
        await run('profile',dict(id=0,name='本机变更',email='user@example.org',group='常用'))
        token=(await run('transferPick',dict(direction='import')))['token']
        params=dict(token=token,passphrase=phrase)
        confirm=dict(token=token,ids=[0],password='first-pass',backup=False)
        before=self.v.path.read_bytes()
        with self.assertRaises(Problem):
            await run('transferPreview',dict(params,passphrase='incorrect-code'))
        for blob in (original[:-3],original[:22]+bytes([original[22]^1])+original[23:],b'unsupported'):
            path.write_bytes(blob)
            with self.assertRaises(Problem):
                await run('transferPreview',params)
        self.assertEqual(self.v.path.read_bytes(),before)
        path.write_bytes(original)
        plan=await run('transferPreview',params)
        self.assertEqual(plan['preview']['changes'][0]['cleared'],['绑定邮箱'])
        path.write_bytes(original[:-1]+bytes([original[-1]^1]))
        with self.assertRaisesRegex(Problem,'重新预览'):
            await run('transferApply',confirm)
        path.write_bytes(original)
        await run('profile',dict(id=0,name='再次修改',email='',group='常用'))
        with self.assertRaisesRegex(Problem,'重新预览'):
            await run('transferApply',confirm)
        self.assertEqual(self.v.read()['accounts'][0]['name'],'再次修改')
        await run('transferCancel',dict(token=token))
        self.assertIsNone(self.manager.transfer_job)
        token=(await run('transferPick',dict(direction='import')))['token']
        await run('transferPreview',dict(params,token=token))
        await run('lock',{})
        self.assertIsNone(self.manager.transfer_job)
        with self.assertRaises(Problem):
            await run('transferPick',dict(direction='export'))

    async def test_profile_backup_preview_and_restore(self):
        await self.add()
        run=self.manager.execute
        await run('profile',dict(id=0,name='原始资料',phoneNote='备用卡',email='demo@example.org',group='备用'))
        await run('backupCreate',{})
        result=await run('backupList',{})
        self.assertEqual(len(result['files']),1)
        key=result['files'][0]['id']
        raw=(Path(result['folder'])/key).read_bytes()
        self.assertNotIn(b'example.org',raw)
        saved=json.loads(protect(raw,decrypt=True))
        self.assertEqual(set(saved),{'groups','profiles','format'})
        self.assertEqual(set(saved['profiles'][0]),{'uid','name','phoneNote','email','group'})
        await run('profile',dict(id=0,name='已改名',phoneNote='',email='',group='常用'))
        original=self.v.read()
        input_data=dict(id=key,password='first-pass')
        with self.assertRaises(Problem):
            await run('backupRestore',input_data)
        preview=(await run('backupPreview',input_data))['preview']
        self.assertEqual(len(preview['changes'][0]['fields']),4)
        self.assertEqual(self.v.read(),original)
        input_data['digest']=preview['digest']
        with self.assertRaises(Problem):
            await run('backupRestore',dict(input_data,password='wrong'))
        self.assertEqual(self.v.read()['accounts'],original['accounts'])
        await run('group',dict(operation='create',name='新分组'))
        with self.assertRaisesRegex(Problem,'重新预览'):
            await run('backupRestore',input_data)
        input_data['digest']=(await run('backupPreview',input_data))['preview']['digest']
        await run('backupRestore',input_data)
        after=self.v.read()
        self.assertEqual(after['accounts'][0]['name'],'原始资料')
        self.assertEqual(after['accounts'][0]['session'],original['accounts'][0]['session'])
        self.assertIn('新分组',after['groups'])
        self.assertEqual(after['phoneGuard']['digest'],original['phoneGuard']['digest'])
        for bad in ('../accounts.vault',key+'x',''):
            with self.assertRaises(Problem):
                await run('backupPreview',dict(id=bad))
        (Path(result['folder'])/key).write_bytes(raw[:-5])
        with self.assertRaises(Problem):
            await run('backupPreview',dict(id=key))
        self.assertEqual(self.v.read(),after)

    async def test_auto_backup(self):
        await self.add()
        run=self.manager.execute
        automatic=dict(automatic=True)
        self.assertTrue((await run('backupCreate',automatic))['skipped'])
        await run('prefs',dict(backupDays=7))
        with patch('keeper.backups.write',side_effect=OSError):
            error=await run('backupCreate',automatic)
            self.assertIn('无法写入',error['message'])
        self.assertTrue((await run('backupCreate',automatic))['skipped'])
        with TemporaryDirectory() as directory:
            self.manager.pick_folder=lambda:directory
            await run('backupFolder',dict(path='ignored'))
            self.assertEqual(self.v.data['prefs']['backupDays'],0)
            await run('prefs',dict(backupDays=7))
            await run('backupCreate',automatic)
            self.assertTrue((await run('backupCreate',automatic))['skipped'])
            self.assertEqual(len(list(Path(directory).glob('*.tkp'))),1)
            await run('lock',{})
            with self.assertRaises(Problem):
                await run('backupList',{})

    async def test_wake_only_when_due_and_never_unlocks(self):
        await self.add()
        run=self.manager.execute
        saved=[]
        def configure(clock=None,expected=None):
            if clock is not None:
                if expected!=(saved[-1] if saved else ''):
                    raise ValueError('已变化')
                saved.append(clock)
            return saved[-1] if saved else ''
        self.manager.wake_task=Obj(configure=configure)
        payload=dict(time='08:30',expected='',confirmed=True)
        with self.assertRaises(Problem):
            await run('wakeSet',payload)
        await run('prefs',dict(interval=3))
        for invalid in (dict(time='25:61'),dict(time='6:9'),dict(confirmed=False),dict(time=None)):
            with self.assertRaises(Problem):
                await run('wakeSet',dict(payload,**invalid))
        self.assertFalse(saved)
        await run('wakeSet',payload)
        due=(await run('wakeStatus',{}))['due']
        self.assertFalse(self.v.wake_due(due-1))
        self.assertTrue(self.v.wake_due(due))
        with self.assertRaises(Problem):
            await run('prefs',dict(interval=0))
        with self.assertRaisesRegex(Problem,'已变化'):
            await run('wakeSet',dict(payload,time='12:00'))
        self.assertEqual(self.v.read()['wakeTime'],'08:30')
        await run('storageEnhance',dict(password='first-pass'))
        await run('lock',{})
        self.assertTrue(self.v.sealed)
        self.assertFalse(self.v.wake_due(due-1))
        self.assertTrue(self.v.wake_due(due))
        self.assertEqual(self.v.data['accounts'],[])
        for cmd in ('wakeStatus','wakeSet','finishDue','scheduledCheck'):
            with self.assertRaises(Problem):
                await run(cmd,payload)
        await run('unlock',dict(password='first-pass'))
        with self.assertRaises(Problem):
            await run('finishDue',{})
        await run('wakeSet',dict(payload,expected='08:30',time=''))
        self.assertFalse(self.v.wake_due(due))
        self.assertEqual(saved,['08:30',''])
        # Locked file and disabled schedules should both exit before opening WebView.
        with patch('desktop.Bridge',side_effect=AssertionError('unexpected window')):
            launch(self.directory.name,due_check=True)
            self.v.close()
            launch(self.directory.name,due_check=True)

    def test_wake_task_definition_and_conflict(self):
        from keeper.schedule import SOURCE
        reminder=DailyReminder()
        action=Obj(Type=0)
        trigger=Obj(Type=2,Enabled=True)
        def collection(item):
            return Obj(Create=lambda kind:item,Count=1,Item=lambda i:item)
        task=Obj(RegistrationInfo=Obj(),Principal=Obj(),Settings=Obj(),Actions=collection(action),
                 Triggers=collection(trigger))
        service=Obj(NewTask=lambda flags:task)
        reminder._definition(service,'test-user','08:30')
        self.assertTrue(task.Settings.StartWhenAvailable)
        self.assertFalse(task.Settings.WakeToRun)
        self.assertEqual(task.Principal.LogonType,3)
        self.assertEqual(task.Principal.RunLevel,0)
        self.assertTrue(action.Arguments.endswith('--due-check'))
        fixture=Obj(Definition=task,Enabled=True)
        folder=Obj(GetTask=lambda name:fixture)
        self.assertEqual(reminder._read(folder,'test'),'08:30')
        fixture.Enabled=False
        self.assertEqual(reminder._read(folder,'test'),'disabled')
        self.assertEqual(task.RegistrationInfo.Source,SOURCE)
        action.Arguments='other program'
        self.assertEqual(reminder._read(folder,'test'),'conflict')
        with self.assertRaises(ValueError):
            reminder._configure(Obj(GetFolder=lambda path:folder),'test-user','','disabled')

    async def test_scheduled_checks(self):
        await self.add()
        run=self.manager.execute
        for edit in [dict(interval=-1),dict(idle=True),dict(idle=999),dict(interval=2)]:
            with self.assertRaises(Problem):
                await run('prefs',edit)
        await run('prefs',dict(interval=7,idle=15,checkOnStart=False))
        async def inspect_mock(state,a,**kwargs):
            return await check_account(state,a,lambda *_:self.client)
        with patch('keeper.service.check_account',side_effect=inspect_mock) as check:
            self.assertTrue((await run('scheduledCheck',dict(id=0)))['skipped'])
            self.v.data['accounts'][0]['attempt']=0
            await run('lock',{})
            with self.assertRaises(Problem):
                await run('scheduledCheck',dict(id=0))
            await run('unlock',dict(password='first-pass'))
            self.assertIn('view',await run('scheduledCheck',dict(id=0)))
            self.assertTrue((await run('scheduledCheck',dict(id=0)))['skipped'])
            for status in ['expired','limited','locked']:
                self.v.data['accounts'][0].update(status=status,attempt=0)
                self.assertTrue((await run('scheduledCheck',dict(id=0)))['skipped'])
            self.assertEqual(check.await_count,1)

    async def test_durable_reminders(self):
        a=await self.add()
        await check_account(self.v.data,a,lambda *_:self.client)
        run=self.manager.execute
        deadline=self.manager.view()['accounts'][0]['reminderDue']
        with patch('keeper.service.now',return_value=deadline-1):
            self.assertEqual((await run('reminders',{}))['due'],[])
        with patch('keeper.service.now',return_value=deadline):
            self.assertEqual((await run('reminders',{}))['due'],[0])
        self.v.data=self.v.read()
        self.assertEqual((await run('reminders',{}))['due'],[])
        self.assertIsNone(self.manager.view()['accounts'][0]['reminderDue'])
        self.assertEqual(self.v.data['accounts'][0]['events'][0][0],'本机登录已满 24 小时')

    async def test_phone_password_and_offline_reveal(self):
        a=await self.add()
        run=self.manager.execute
        password='sample-view-pass'
        request=dict(id=0,password=password)
        with self.assertRaises(Problem):
            await run('revealPhone',request)
        with self.assertRaises(Problem):
            await run('changePassword',dict(current='first-pass',new='short'))
        await run('changePassword',dict(current='first-pass',new=password))
        with self.assertRaises(Problem):
            await run('changePassword',dict(new='other-pass'))
        with self.assertRaises(Problem):
            await run('revealPhone',dict(request,password='incorrect'))
        with self.assertRaises(Problem):
            await run('revealPhone',dict(request,id=-1))
        await run('changePassword',dict(current=password,new='second-pass'))
        self.v.data=self.v.read()
        self.v.data['accounts'][0]['status']='expired'
        fresh=Manager(self.v)
        with self.assertRaises(Problem):
            await fresh.execute('unlock',dict(password=password))
        await fresh.execute('unlock',dict(password='second-pass'))
        with self.assertRaises(Problem):
            await fresh.execute('revealPhone',request)
        with patch('keeper.service.client_for',side_effect=AssertionError):
            result=await fresh.execute('revealPhone',dict(request,password='second-pass'))
        self.assertEqual(result['number'],'+10001234')
        self.assertEqual(set(result),{'number','seen'})
        self.assertNotIn('10001234',json.dumps(fresh.view()))
        self.assertNotIn('digest',json.dumps(fresh.view()))
        self.assertNotIn('second-pass',json.dumps(self.v.read()))
        self.assertNotIn(b'10001234',self.v.path.read_bytes())

    async def test_phone_cooldown_persists(self):
        await self.add()
        await self.manager.execute('changePassword',dict(current='first-pass',new='proper-pass'))
        for _ in range(5):
            with self.assertRaises(Problem):
                await self.manager.execute('revealPhone',dict(id=0,password='wrong'))
        self.v.data=self.v.read()
        with self.assertRaisesRegex(Problem,'秒后重试'):
            await Manager(self.v).execute('unlock',dict(password='proper-pass'))

    async def test_startup_password_and_lock(self):
        await self.add()
        manager=Manager(self.v)
        run=manager.execute
        self.assertEqual(await run('gate',{}),dict(setup=False))
        with patch('keeper.service.check_account') as check:
            for cmd in ('view','startupCheck','begin','profile','revealPhone','check','changePassword','prefs'):
                with self.assertRaisesRegex(Problem,'解锁'):
                    await run(cmd,dict(id=0,password='first-pass'))
            check.assert_not_called()
        with self.assertRaises(Problem):
            await run('setupPassword',dict(password='override',confirm='override'))
        with self.assertRaises(Problem):
            await run('unlock',dict(password='test-incorrect'))
        with self.assertRaises(Problem):
            manager.view()
        self.assertEqual(len((await run('unlock',dict(password='first-pass')))['view']['accounts']),1)
        await run('lock',{})
        with self.assertRaises(Problem):
            await run('view',{})
        await run('unlock',dict(password='first-pass'))
        self.assertTrue((await run('startupCheck',dict(id=0)))['skipped'])

    async def test_legacy_setup_is_atomic(self):
        await self.add()
        legacy=self.v.read()
        legacy.pop('phoneGuard')
        self.v.commit(legacy)
        manager=Manager(self.v)
        run=manager.execute
        self.assertEqual(await run('gate',{}),dict(setup=True))
        with self.assertRaises(Problem):
            await run('setupPassword',dict(password='test-value',confirm='other'))
        payload=dict(password='test-value',confirm='test-value')
        with patch('keeper.vault.os.replace',side_effect=OSError):
            with self.assertRaises(OSError):
                await run('setupPassword',payload)
        with self.assertRaises(Problem):
            manager.view()
        self.assertNotIn('phoneGuard',self.v.read())
        await run('setupPassword',payload)
        self.assertEqual(self.v.read()['accounts'][0]['session'],'fake-login-value')
        self.assertNotIn('test-value',json.dumps(self.v.read()))

    async def test_recover_masked_number(self):
        account=await self.add('qr')
        account.pop('phone')
        account.pop('phoneSeen')
        self.v.commit(self.v.data)
        manager=Manager(self.v)
        await manager.execute('unlock',dict(password='first-pass'))
        self.assertFalse(manager.view()['accounts'][0]['hasPhone'])
        async def check_mock(state,a,**kwargs):
            return await check_account(state,a,lambda *_:self.client,**kwargs)
        with patch('keeper.service.check_account',side_effect=check_mock):
            await manager.execute('startupCheck',dict(id=0))
            self.assertEqual(self.v.read()['accounts'][0]['phone'],'+10001234')
            self.client.account.phone='10009876'
            await manager.execute('check',dict(id=0))
            self.assertEqual(manager.view()['accounts'][0]['tail'],'9876')
            self.client.account.id=99
            self.client.account.phone='10008888'
            await manager.execute('check',dict(id=0))
            self.assertEqual(self.v.read()['accounts'][0]['phone'],'+10009876')

    async def test_official_default_access_and_retired_choices(self):
        a=await self.add()
        self.client=MockClient()
        a['chats']=[dict(name='old-chat',peer=123,ref='retired')]
        self.v.commit(self.v.data)
        manager=Manager(self.v)
        run=manager.execute
        with self.assertRaises(Problem):
            await run('readOfficial',dict(id=0,request=1))
        view=(await run('unlock',dict(password='first-pass')))['view']
        self.assertNotIn('chats',view['accounts'][0])
        self.assertNotIn('chats',self.v.data['accounts'][0])
        for command in ('chatList','chatSave','chatRead','chatSync'):
            with self.assertRaises(Problem):
                await run(command,dict(id=0))
        with self.assertRaises(Problem):
            await run('readOfficial',dict(id=-1,request=1))
        async def notices(peer,limit):
            self.assertEqual(peer,types.InputPeerUser(777000,123))
            self.assertEqual(limit,20)
            yield Obj(id=11,chat_id=777000,message='private-test-body',date=self.client.created)
        self.client.iter_messages=notices
        saved=self.v.path.read_bytes()
        with patch('keeper.service.client_for',return_value=self.client):
            reply=await run('readOfficial',dict(id=0,request=2,peer=123))
            self.assertEqual(reply['messages'][0]['text'],'private-test-body')
            self.assertNotIn('private-test-body',str(manager.view()))
            self.assertEqual(saved,self.v.path.read_bytes())
            self.assertEqual(self.client.disconnects,1)
            self.client.account.id=43
            with self.assertRaises(Problem):
                await run('readOfficial',dict(id=0,request=3))
            self.client.account.id=42
            self.client.get_input_entity=AsyncMock(return_value=types.InputPeerUser(123,456))
            with self.assertRaises(Problem):
                await run('readOfficial',dict(id=0,request=4))

    async def test_official_read_cancel_and_nonblocking_view(self):
        await self.add()
        self.client=MockClient()
        run=self.manager.execute
        started=asyncio.Event()
        async def delayed():
            started.set()
            await asyncio.Event().wait()
        self.client.connect=delayed
        with patch('keeper.service.client_for',return_value=self.client):
            for request,cmd in enumerate(('closeOfficial','lock'),1):
                started.clear()
                task=asyncio.create_task(run('readOfficial',dict(id=0,request=request)))
                await asyncio.wait_for(started.wait(),2)
                await asyncio.wait_for(run('view',{}),1)
                await run('closeOfficial',dict(request=request-1))
                self.assertFalse(task.done())
                await asyncio.wait_for(run(cmd,dict(request=request)),1)
                self.assertEqual(await asyncio.wait_for(task,1),dict(cancelled=True))
                self.assertIsNone(self.manager.notice_task)
            self.assertEqual(self.client.disconnects,2)

    async def test_official_isolated_from_other_checks_and_peers(self):
        await self.add()
        self.client=MockClient()
        async def unexpected(peer,limit):
            yield Obj(chat_id=123,message='not official',date=self.client.created)
        self.client.iter_messages=unexpected
        self.manager.startup_task=asyncio.create_task(asyncio.sleep(5))
        try:
            with patch('keeper.service.client_for',return_value=self.client):
                with self.assertRaisesRegex(Problem,'来源'):
                    await self.manager.execute('readOfficial',dict(id=0,request=1))
                self.assertEqual(self.client.disconnects,1)
        finally:
            self.manager.stop_startup()
            await asyncio.gather(self.manager.startup_task,return_exceptions=True)

    def test_tray_alerts_only_for_new_hidden_unread(self):
        form=Obj(Visible=False)
        tray=Tray(Obj(native=form))
        tray.icon=Mock()
        tray.alerts=True
        tray.locked=False
        tray._observe([(0,10,100,True)])  # foreground baseline
        tray.hidden_since=150
        tray._observe([(0,10,100,True),(1,3,50,True),(2,5,201,False)])
        tray.icon.ShowBalloonTip.assert_not_called()
        tray._observe([(0,11,200,True),(1,4,200,True)])
        tray._observe([(0,12,210,True)])
        tray.quiet_until=0
        tray._observe([(0,12,210,True),(0,11,200,True)])
        tray.icon.ShowBalloonTip.assert_called_once_with(5000)
        tray.locked=True
        tray._observe([(0,13,220,True)])
        tray.locked=False
        form.Visible=True
        tray._observe([(0,14,230,True)])
        tray.icon.ShowBalloonTip.assert_called_once_with(5000)

    async def test_tray_summary_opt_in_and_isolation(self):
        a=await self.add()
        a['status']='ok'
        manager=self.manager
        run=manager.execute
        self.assertEqual(manager.view()['prefs']['trayNoticeMinutes'],0)
        with self.assertRaises(Problem):
            await run('prefs',dict(trayNoticeMinutes=3))
        client=MockClient()
        client.inbox=Obj(dialogs=[Obj(peer=types.PeerUser(777000),top_message=100,unread_count=2)],
                         messages=[Obj(id=100,peer_id=types.PeerUser(777000),date=client.created,message='dummy text')])
        with patch('keeper.service.client_for',return_value=client) as factory:
            await run('prefs',dict(closeToTray=True,trayNoticeMinutes=2))
            self.assertTrue((await run('trayRefresh',dict(id=0)))['skipped'])
            manager.tray_hidden=lambda:True
            await run('prefs',dict(trayNoticeMinutes=-1))
            self.assertTrue((await run('trayRefresh',dict(id=0)))['skipped'])
            factory.assert_not_called()
            await run('prefs',dict(trayNoticeMinutes=2))
            before=self.v.path.read_bytes()
            reply=await run('trayRefresh',dict(id=0))
            self.assertEqual(reply['updates'][0]['official']['unread'],2)
            self.assertNotIn('dummy text',str(reply))
            self.assertNotIn('noticeSeen',self.v.data['accounts'][0])
            self.assertEqual(self.v.path.read_bytes(),before)
            self.assertTrue((await run('trayRefresh',dict(id=0)))['skipped'])
            self.assertEqual(factory.call_count,1)
            self.assertEqual(client.disconnects,1)
            await run('prefs',dict(closeToTray=False))
            self.assertEqual(manager.view()['prefs']['trayNoticeMinutes'],0)
            self.assertTrue((await run('trayRefresh',dict(id=0)))['skipped'])

    async def test_lock_aborts_tray_refresh(self):
        account=await self.add()
        account['status']='ok'
        self.manager.tray_hidden=lambda:True
        run=self.manager.execute
        await run('prefs',dict(closeToTray=True,trayNoticeMinutes=2))
        started=asyncio.Event()
        async def wait():
            started.set()
            await asyncio.Event().wait()
        client=MockClient()
        client.connect=wait
        with patch('keeper.service.client_for',return_value=client):
            pending=asyncio.create_task(run('trayRefresh',dict(id=0)))
            await asyncio.wait_for(started.wait(),2)
            await run('lock',{})
            self.assertTrue((await pending)['skipped'])
        self.assertEqual(client.disconnects,1)
        self.assertIsNone(self.manager.tray_task)
        self.assertEqual(self.manager.official,{})
        with self.assertRaises(Problem):
            await run('trayRefresh',dict(id=0))

    async def test_tray_refresh_respects_server_wait_and_keeps_last_summary(self):
        account=await self.add()
        account['status']='ok'
        manager=self.manager
        manager.tray_hidden=lambda:True
        manager.official[42]=dict(status='ok',top=10,unread=1,checked=1)
        run=manager.execute
        await run('prefs',dict(closeToTray=True,trayNoticeMinutes=2))
        before=deepcopy(self.v.data)
        results=[errors.FloodWaitError(None,capture=600),TimeoutError(),
                 dict(status='ok',top=11,unread=2)]
        with patch.object(manager,'fetch_tray_summary',side_effect=results) as fetch, \
                patch('keeper.service.now',return_value=1_000_000) as clock:
            self.assertTrue((await run('trayRefresh',dict(id=0)))['skipped'])
            clock.return_value+=180_000
            self.assertTrue((await run('trayRefresh',dict(id=0)))['skipped'])
            self.assertEqual(fetch.await_count,1)
            clock.return_value+=420_000
            self.assertTrue((await run('trayRefresh',dict(id=0)))['skipped'])
            self.assertEqual(manager.official[42]['top'],10)
            clock.return_value+=120_000
            reply=await run('trayRefresh',dict(id=0))
            self.assertEqual(reply['updates'][0]['official']['unread'],2)
        self.assertEqual(self.v.data,before)

    async def test_notices_seen_after_display_and_connection_reuse(self):
        await self.add()
        c=MockClient()
        c.connect=AsyncMock()
        c.is_connected=lambda:True
        c.get_me=AsyncMock(return_value=c.account)
        c.get_input_entity=AsyncMock(return_value=types.InputPeerUser(777000,123))
        dialog=Obj(peer=types.PeerUser(777000),top_message=100,unread_count=3)
        c.inbox=Obj(dialogs=[dialog],messages=[])
        async def history(peer,limit):
            yield Obj(id=100,chat_id=777000,message='transient-body',date=c.created)
        c.iter_messages=history
        async def check(state,a,**kwargs):
            return await check_account(state,a,lambda *_:c,**kwargs)
        manager=self.manager
        run=manager.execute
        def unread():
            return manager.view()['accounts'][0]['official']['unread']
        with patch('keeper.service.check_account',side_effect=check):
            await run('check',dict(id=0))
        self.assertEqual(unread(),3)
        with patch('keeper.service.client_for') as factory:
            await run('readOfficial',dict(id=0,request=1))
            self.assertEqual(unread(),3)
            self.assertTrue((await run('seenOfficial',dict(id=1,request=1)))['skipped'])
            await run('closeOfficial',dict(request=1))
            self.assertTrue((await run('seenOfficial',dict(id=0,request=1)))['skipped'])
            self.assertEqual(unread(),3)
            await run('readOfficial',dict(id=0,request=2))
            await run('seenOfficial',dict(id=0,request=2))
            self.assertEqual(unread(),0)
            factory.assert_not_called()
            c.connect.assert_awaited_once()
            c.get_me.assert_awaited_once()
            c.get_input_entity.assert_awaited_once()
        self.assertNotIn('transient-body',str(self.v.read()))
        await run('lock',{})
        await asyncio.gather(*manager.closing_clients)
        self.assertFalse(manager.warm_clients)
        self.assertEqual(c.disconnects,1)
        self.v.data=self.v.read()
        manager=Manager(self.v)
        await manager.execute('unlock',dict(password='first-pass'))
        manager.official[42]=dict(status='ok',top=100,unread=3)
        self.v.data['accounts'][0]['status']='ok'
        self.assertEqual(unread(),0)
        manager.official[42].update(top=102,unread=4)
        self.assertEqual(unread(),1)
        manager.official[42].update(serverRead=100,unread=2)
        self.assertEqual(unread(),2)
        manager.official[42].update(serverRead=99,unread=3)
        self.assertTrue(manager.view()['accounts'][0]['official']['hasNew'])

    async def test_official_summary_only_in_unlocked_view(self):
        await self.add()
        manager=Manager(self.v)
        run=manager.execute
        await run('unlock',dict(password='first-pass'))
        peer=types.PeerUser(777000)
        date=datetime(2026,1,1,tzinfo=timezone.utc)
        self.client.inbox=Obj(dialogs=[Obj(peer=peer,top_message=11,unread_count=2)],
            messages=[Obj(id=11,peer_id=types.PeerUser(99),date=self.client.created),
                      Obj(id=11,peer_id=peer,date=date,message='private-test-text')])
        async def mock(state,a,**kwargs):
            return await check_account(state,a,lambda *_:self.client,**kwargs)
        with patch('keeper.service.check_account',side_effect=mock):
            view=(await run('startupCheck',dict(id=0)))['view']
            summary=view['accounts'][0]['official']
            self.assertEqual(summary['unread'],2)
            self.assertEqual(summary['latest'],int(date.timestamp()*1000))
            self.assertNotIn('private-test-text',json.dumps(view))
            self.assertNotIn('private-test-text',json.dumps(self.v.read()))
            self.assertNotIn('official',self.v.read()['accounts'][0])
            self.client.inbox.dialogs[0].unread_count=0
            view=(await run('check',dict(id=0)))['view']
            self.assertEqual(view['accounts'][0]['official']['unread'],0)
            await run('lock',{})
            self.assertFalse(manager.official)

    async def test_official_lookup_failure_is_not_zero_or_device_failure(self):
        a=await self.add()
        for response,status in [(Obj(dialogs=[]),'missing'),(TimeoutError(),'unavailable'),
                (errors.FloodWaitError(None,capture=5),'limited'),
                (Obj(dialogs=[Obj(peer=types.PeerUser(99))]),'unavailable')]:
            self.client.inbox=response
            _,summary=await check_account(self.v.data,a,lambda *_:self.client)
            self.assertEqual(a['status'],'ok')
            self.assertEqual(summary['status'],status)
            self.assertNotIn('unread',summary)
        self.client.get_input_entity=AsyncMock(side_effect=TypeError('incomplete peer'))
        _,summary=await check_account(self.v.data,a,lambda *_:self.client)
        self.assertEqual((a['status'],summary['status']),('ok','unavailable'))

    async def test_original_device_signout_does_not_expire_our_login(self):
        a=await self.add()
        await check_account(self.v.data,a,lambda *_: self.client)
        self.assertEqual(len(a['devices']),2)
        self.client.gone=True  # the other client has logged itself out
        await check_account(self.v.data,a,lambda *_: self.client)
        self.assertEqual(a['status'],'ok')
        self.assertEqual([d['current'] for d in a['devices']],[True])
        self.client.get_me=AsyncMock(return_value=None)
        message,_=await check_account(self.v.data,a,lambda *_: self.client)
        self.assertEqual(a['status'],'unknown')
        self.assertNotIn('AUTH_KEY_UNREGISTERED',message)
        for error,code in [(errors.SessionRevokedError,'SESSION_REVOKED'),
                           (errors.SessionExpiredError,'SESSION_EXPIRED'),
                           (errors.AuthKeyUnregisteredError,'AUTH_KEY_UNREGISTERED'),
                           (errors.AuthKeyInvalidError,'AUTH_KEY_INVALID'),
                           (errors.AuthKeyDuplicatedError,'AUTH_KEY_DUPLICATED')]:
            with patch.object(MockClient,'__call__',side_effect=error(None)):
                message,_=await check_account(self.v.data,a,lambda *_: self.client)
                self.assertEqual(a['status'],'expired')
                self.assertIn(code,message)
                self.assertEqual(self.manager.view()['accounts'][0]['loginIssue'],message)

    async def test_check_waits_for_previous_connection_even_if_retired_early(self):
        await self.add()
        manager=self.manager
        for early in (False,True):
            started,release=asyncio.Event(),asyncio.Event()
            async def delayed_disconnect():
                started.set()
                await release.wait()
            old=Obj(is_connected=lambda:True,disconnect=delayed_disconnect)
            self.assertTrue(manager.keep_client(42,'mock',old,None))
            if early:
                manager.retire_client(42)
                await asyncio.wait_for(started.wait(),1)
            with patch('keeper.service.check_account',return_value=('',None)) as checked:
                job=asyncio.create_task(manager.execute('check',dict(id=0)))
                await asyncio.wait_for(started.wait(),1)
                await asyncio.sleep(0)
                checked.assert_not_awaited()
                await asyncio.wait_for(manager.close_previous(77),1)
                release.set()
                await asyncio.wait_for(job,2)
                checked.assert_awaited_once()
                self.assertFalse(manager.closing_clients)

    async def test_check_status(self):
        a=await self.add('qr')
        factory=lambda *_:self.client
        await check_account(self.v.data,a,factory)
        self.assertEqual(a['status'],'ok')
        self.assertNotIn('123456789',json.dumps(self.manager.view()))
        last=a['success']
        for failure,status in [(TimeoutError(),'timeout'),(errors.FloodWaitError(None,capture=3),'limited'),
                               (errors.SessionRevokedError(None),'expired')]:
            self.client.fail=failure
            await check_account(self.v.data,a,factory)
            self.assertEqual(a['success'],last)
            self.assertEqual(a['status'],status)

    async def test_check_updates_only_include_changed_accounts(self):
        a=await self.add()
        state=deepcopy(self.v.data)
        state['accounts']=[dict(a,uid=i+42,name=f'示例 {i}',photoData='x'*4096) for i in range(50)]
        self.v.commit(state)
        manager=Manager(self.v)
        run=manager.execute
        await run('unlock',dict(password='first-pass'))
        with patch('keeper.service.check_account',return_value=('',None)):
            for command in ('startupCheck','check'):
                result=await run(command,dict(id=17,partial=True))
                full=manager.view()
                self.assertEqual(result['updates'],[full['accounts'][17]])
                self.assertNotIn('view',result)
                self.assertNotIn('session',result['updates'][0])
                self.assertNotIn('uid',result['updates'][0])
                self.assertLess(len(json.dumps(result))*40,len(json.dumps(full)))
            await run('check',dict(id=18,partial=True))
            self.assertEqual(await run('startupCheck',dict(id=18,partial=True)),dict(skipped=True))
        self.assertEqual(await run('reminders',dict(partial=True)),dict(due=[],updates=[]))
        await run('lock',{})
        with self.assertRaises(Problem):
            await run('check',dict(id=17,partial=True))

    async def test_startup_once_and_exclusions(self):
        a=await self.add()
        state=deepcopy(self.v.data)
        state['prefs'].pop('checkOnStart')
        state['prefs'].pop('checkUpdatesOnStart')
        state['accounts']=[dict(a,uid=idx,status=s) for idx,s in enumerate(['ok','expired','limited','timeout'])]
        self.v.commit(state)
        self.v.data=self.v.read()
        manager=Manager(self.v)
        await manager.execute('unlock',dict(password='first-pass'))
        self.assertTrue(manager.view()['prefs']['checkOnStart'])
        self.assertFalse(manager.view()['prefs']['checkUpdatesOnStart'])
        self.assertEqual(manager.view()['accounts'][0]['status'],'cached')
        with patch('keeper.service.check_account',return_value=('',None)) as check:
            for i in [0,1,2,3,0,3]:
                await manager.execute('startupCheck',{'id':i})
            self.assertEqual([args.args[1]['uid'] for args in check.await_args_list],[0,3])
            await manager.execute('prefs',{'checkOnStart':False,'checkUpdatesOnStart':True})
            self.v.data=self.v.read()
            next_window=Manager(self.v)
            await next_window.execute('unlock',dict(password='first-pass'))
            self.assertTrue(next_window.view()['prefs']['checkUpdatesOnStart'])
            self.assertTrue((await next_window.execute('startupCheck',{'id':0}))['skipped'])
            self.assertEqual(check.await_count,2)

    async def test_startup_preserves_concurrent_changes(self):
        await self.add()
        manager=Manager(self.v)
        await manager.execute('unlock',dict(password='first-pass'))
        started,finish=asyncio.Event(),asyncio.Event()
        async def wait_for_edit(state,a,**kwargs):
            started.set()
            await finish.wait()
            return await check_account(state,a,lambda *_:self.client)
        with patch('keeper.service.check_account',side_effect=wait_for_edit):
            job=asyncio.create_task(manager.execute('startupCheck',dict(id=0)))
            await asyncio.wait_for(started.wait(),1)
            await asyncio.wait_for(manager.execute('profile',dict(id=0,name='更新',email='',group='常用',phoneNote='卡槽二')),1)
            await manager.execute('muse',dict(id=0))
            finish.set()
            await job
        a=self.v.read()['accounts'][0]
        self.assertEqual((a['status'],a['name'],a['phoneNote'],a['muse']),('ok','更新','卡槽二',True))

    async def test_manual_check_allows_edits_and_can_stop(self):
        await self.add()
        run=self.manager.execute
        started,finish=asyncio.Event(),asyncio.Event()
        async def slow_check(state,a,**kwargs):
            started.set()
            await finish.wait()
            return await check_account(state,a,lambda *_: self.client,**kwargs)
        with patch('keeper.service.check_account',side_effect=slow_check):
            job=asyncio.create_task(run('check',dict(id=0,partial=True)))
            await asyncio.wait_for(started.wait(),2)
            await asyncio.wait_for(run('profile',dict(id=0,name='检测时编辑',group='工作',email='')),2)
            await run('prefs',dict(interval=7))
            self.assertEqual(await run('check',dict(id=0)),dict(skipped=True))
            finish.set()
            result=await asyncio.wait_for(job,2)
            self.assertEqual(result['updates'][0]['name'],'检测时编辑')
            self.assertEqual(result['updates'][0]['status'],'ok')
            self.assertEqual(self.v.read()['accounts'][0]['group'],'工作')
            started.clear()
            finish.clear()
            job=asyncio.create_task(run('check',dict(id=0,partial=True)))
            await asyncio.wait_for(started.wait(),2)
            await asyncio.wait_for(run('stopStartup',{}),2)
            self.assertEqual(await asyncio.wait_for(job,2),dict(skipped=True))
            self.assertIsNone(self.manager.startup_task)
            self.assertEqual(self.v.read()['prefs']['interval'],7)

    async def test_cancel_startup(self):
        await self.add()
        manager=Manager(self.v)
        await manager.execute('unlock',dict(password='first-pass'))
        started=asyncio.Event()
        async def waiting(*args,**kwargs):
            started.set()
            await asyncio.Event().wait()
        with patch('keeper.service.check_account',side_effect=waiting):
            job=asyncio.create_task(manager.execute('startupCheck',dict(id=0)))
            await asyncio.wait_for(started.wait(),1)
            await manager.execute('stopStartup',{})
            self.assertTrue((await asyncio.wait_for(job,1))['skipped'])
            self.assertFalse(manager.startup_ids)

    async def test_old_vault_groups_and_phone_note(self):
        await self.add()
        legacy=deepcopy(self.v.data)
        legacy.pop('groups')
        legacy['accounts'][0].pop('phoneNote')
        legacy['accounts'].append(dict(legacy['accounts'][0],uid=77,name='另一个账号'))
        self.v.commit(legacy)
        self.v.close()
        vault=Vault(self.directory.name)
        self.addCleanup(vault.close)
        manager=Manager(vault)
        run=manager.execute
        await run('unlock',dict(password='first-pass'))
        self.assertEqual(manager.view()['accounts'][0]['phoneNote'],'')
        fields=dict(id=0,name='助理',group='',newGroup='  助理组  ',phoneNote='  SIM-1  ',email='')
        await run('profile',fields)
        self.assertNotIn(b'SIM-1',vault.path.read_bytes())
        self.assertEqual(vault.read()['accounts'][1]['phoneNote'],'')
        await run('group',dict(operation='rename',old='助理组',name='值班: A'))
        self.assertEqual(vault.read()['accounts'][0]['group'],'值班: A')
        await run('group',dict(operation='create',name='空分组'))
        for bad in ('值班: a','   ','未分组','A'*25,'全部分组'):
            with self.assertRaises(Problem):
                await run('group',dict(operation='create',name=bad))
        with self.assertRaises(Problem):
            await run('profile',dict(fields,newGroup='回滚',phoneNote='X'*61))
        self.assertNotIn('回滚',vault.read()['groups'])
        await run('group',dict(operation='delete',old='值班: A'))
        with self.assertRaises(Problem):
            await run('group',dict(operation='delete',old='未分组'))
        vault.close()
        reopened=Vault(self.directory.name)
        self.addCleanup(reopened.close)
        self.assertIn('空分组',reopened.data['groups'])
        a,b=reopened.data['accounts']
        self.assertEqual((a['name'],a['phoneNote'],a['group']),('助理','SIM-1','未分组'))
        self.assertEqual(a['session'],legacy['accounts'][0]['session'])
        self.assertEqual(b['group'],'常用')

    async def test_protected_session(self):
        a=await self.add()
        factory=lambda *_:self.client
        await check_account(self.v.data,a,factory)
        target=a['devices'][1]
        target['muse']=True
        end=dict(id=target['id'],name=target['name'],count=2,ack=False)
        for invalid in (end,dict(end,ack=True,count=3),dict(end,ack=True,id=a['devices'][0]['id'])):
            await check_account(self.v.data,a,factory,end=invalid)
            self.assertFalse(self.client.gone)
        self.client.created=datetime.now(timezone.utc)
        await check_account(self.v.data,a,factory,end=dict(end,ack=True))
        self.assertFalse(self.client.gone)
        self.client.created-=timedelta(days=2)
        await check_account(self.v.data,a,factory,end=dict(end,ack=True))
        self.assertTrue(self.client.gone)
        self.assertEqual(len(a['devices']),1)

    async def test_startup_shortcut_only_on_explicit_request(self):
        folder=Path(self.directory.name)/'临时启动 目录'
        folder.mkdir()
        link=StartupLink(folder)
        self.manager.startup_link=link
        run=self.manager.execute
        change=dict(mode='window',expected='off',confirmed=True)
        for cmd in ('startupStatus','startupSet'):
            with self.assertRaises(Problem):
                await run(cmd,change)
        await run('setupPassword',dict(password='test-pass',confirm='test-pass'))
        original=self.v.path.read_bytes()
        info=await run('startupStatus',{})
        self.assertEqual(info['mode'],'off')
        path=folder/'TG Keeper.lnk'
        self.assertEqual(Path(info['path']),path)
        for invalid in (dict(confirmed=False),dict(confirmed=1),dict(expected='window'),dict(mode='other')):
            with self.assertRaises(Problem):
                await run('startupSet',dict(change,**invalid))
        self.assertFalse(path.exists())
        self.assertEqual((await run('startupSet',change))['mode'],'window')
        self.assertEqual((await run('startupStatus',{}))['mode'],'window')
        saved=path.read_bytes()
        with patch.object(Path,'replace',side_effect=OSError):
            with self.assertRaises(Problem):
                await run('startupSet',dict(change,mode='tray',expected='window'))
        self.assertEqual(path.read_bytes(),saved)
        self.assertEqual(list(folder.iterdir()),[path])
        self.assertEqual((await run('startupSet',dict(change,mode='tray',expected='window')))['mode'],'tray')
        with self.assertRaises(Problem):
            await run('startupSet',dict(change,mode='off',expected='window'))
        self.assertEqual((await run('startupSet',dict(change,mode='off',expected='tray')))['mode'],'off')
        self.assertFalse(path.exists())
        self.assertEqual(self.v.path.read_bytes(),original)
        path.write_bytes(b'not our shortcut')
        self.assertEqual((await run('startupStatus',{}))['mode'],'conflict')
        for mode in ('off','window','tray'):
            with self.assertRaises(Problem):
                await run('startupSet',dict(change,expected='conflict',mode=mode))
        self.assertEqual(path.read_bytes(),b'not our shortcut')

    def test_window_access(self):
        b=Bridge(self.v)
        try:
            self.assertIn('error',b.request('bad','view',{}))
            self.assertIn('error',b.request(b._token,'view',{}))
            self.assertEqual(b.request(b._token,'gate',{}),dict(setup=True))
            b.request(b._token,'setupPassword',dict(password='test-pass',confirm='test-pass'))
            self.assertIn('view',b.request(b._token,'view',{}))
        finally:
            b._stop()
        self.assertFalse(b._worker.is_alive())
        self.assertTrue(b._loop.is_closed())
        self.assertIn('error',b.request(b._token,'gate',{}))
        b._stop()

    def test_exit_cancels_inflight_request_and_closes_resources(self):
        bridge=Bridge(self.v)
        started=threading.Event()
        cleaned=[]
        async def stream():
            try:
                yield 1
            finally:
                await asyncio.sleep(0)
                cleaned.append('stream')
        generator=stream()
        async def blocked(*_):
            await anext(generator)
            await asyncio.to_thread(lambda:None)
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.append('request')
        bridge._manager.execute=blocked
        with ThreadPoolExecutor(max_workers=3) as pool:
            waiting=pool.submit(bridge.request,bridge._token,'view',{})
            try:
                self.assertTrue(started.wait(3))
                stops=[pool.submit(bridge._stop) for _ in range(2)]
                for stop in stops:
                    stop.result(5)
                self.assertIn('error',waiting.result(1))
            finally:
                bridge._stop()
        self.assertEqual(cleaned,['request','stream'])
        self.assertTrue(bridge._loop.is_closed())
        self.assertFalse(bridge._worker.is_alive())

    def test_startup_failure_closes_worker_and_releases_vault(self):
        directory=Path(self.directory.name)/'failed-start'
        with patch('desktop.DailyReminder',side_effect=RuntimeError('fixture')), \
                patch('desktop.Bridge._serve',autospec=True,side_effect=Bridge._serve) as worker:
            with self.assertRaisesRegex(RuntimeError,'fixture'):
                launch(directory)
        bridge=worker.call_args.args[0]
        self.assertTrue(bridge._loop.is_closed())
        self.assertFalse(bridge._worker.is_alive())
        Vault(directory).close()

    def test_cleanup_error_still_releases_vault(self):
        directory=Path(self.directory.name)/'failed-close'
        with patch('desktop._launch_window') as launch_window, \
                patch.object(Manager,'cancel',side_effect=RuntimeError('fixture')):
            with self.assertRaisesRegex(RuntimeError,'fixture'):
                launch(directory)
        bridge=launch_window.call_args.args[0]
        self.assertTrue(bridge._loop.is_closed())
        self.assertFalse(bridge._worker.is_alive())
        Vault(directory).close()

    async def test_client_without_login(self):
        with patch('keeper.service.getproxies_registry',return_value={'http':'http://localhost:18001'}):
            self.assertEqual(proxy_for({'type':'system'})['port'],18001)
            c=client_for(dict(app={'id':321,'hash':'d'*32},proxy={'type':'system'}))
            self.assertFalse(c.is_connected())
            await c.disconnect()

