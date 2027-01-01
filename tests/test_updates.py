"""Exercise the release workflow with synthetic responses and temporary keys."""
import asyncio
from io import BytesIO
import getpass
import json
import os
import shutil
import subprocess
from pathlib import Path
from runpy import run_path
import sys
from tempfile import TemporaryDirectory
import threading
import zipfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock,patch
from types import SimpleNamespace
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from keeper import updates,version,upgrade
from keeper.service import Manager,Problem
from keeper.vault import Vault


def metadata_only_msi(path,release,remove=1501):
    """Temporary Windows Installer database with no application files or install actions."""
    import _msi
    db=_msi.OpenDatabase(str(path),_msi.MSIDBOPEN_CREATE)
    def execute(sql,record=None):
        view=db.OpenView(sql)
        try:
            view.Execute(record)
        finally:
            view.Close()
    def table(name,key,value,rows,numeric=False):
        kind='SHORT' if numeric else 'CHAR(255)'
        execute(f'CREATE TABLE `{name}` (`{key}` CHAR(72) NOT NULL, `{value}` {kind} PRIMARY KEY `{key}`)')
        for k,v in rows.items():
            rec=_msi.CreateRecord(2)
            rec.SetString(1,k)
            if numeric:
                rec.SetInteger(2,v)
            else:
                rec.SetString(2,v)
            execute(f'INSERT INTO `{name}` (`{key}`,`{value}`) VALUES (?,?)',rec)
    try:
        table('Property','Property','Value',dict(ProductName='TG Keeper',ProductVersion=release,
                                                  UpgradeCode=version.UPGRADE_CODE))
        table('InstallExecuteSequence','Action','Sequence',dict(LaunchConditions=100,
              InstallInitialize=1500,RemoveExistingProducts=remove,InstallFinalize=6600),True)
        table('LaunchCondition','Condition','Description',{'Installed OR NOT RollbackDisabled':'required'})
        db.Commit()
    finally:
        db.Close()


class Transport(IsolatedAsyncioTestCase):
    def test_windows_child_reports_readiness(self):
        # Use real Windows processes, but only execute this project's Python interpreter.
        start=subprocess.Popen
        children=[]
        def run_fixture(command,**options):
            process=start([sys.executable,'-B','-c',script],**options,
                          creationflags=subprocess.CREATE_NO_WINDOW)
            children.append(process)
            self.addCleanup(process.wait,10)
            return process

        exe=Path(__file__).resolve().parents[1]/'fixture.exe'
        with patch.object(upgrade.subprocess,'Popen',side_effect=run_fixture):
            script="raise SystemExit(9)"
            self.assertFalse(upgrade.launch_slot(exe,[],True))
            script="from keeper import upgrade; upgrade.signal_startup(); raise SystemExit(9)"
            self.assertTrue(upgrade.launch_slot(exe,[],True))
        self.assertEqual([child.wait(10) for child in children],[9,9])

    def test_startup_event_and_exit_race(self):
        def start(command,**options):
            name=options['env'][upgrade.STARTUP_ENV]
            with patch.dict(os.environ,{upgrade.STARTUP_ENV:name}):
                upgrade.signal_startup()
                self.assertNotIn(upgrade.STARTUP_ENV,os.environ)
            return Mock(poll=Mock(return_value=1))

        with patch.object(upgrade.subprocess,'Popen',side_effect=start):
            self.assertTrue(upgrade.launch_slot(Path('test.exe'),[],True))
        with patch.object(upgrade.subprocess,'Popen') as launch:
            process=launch.return_value
            process.poll.return_value=0
            self.assertTrue(upgrade.launch_slot(Path('test.exe'),[],True))
            process.poll.return_value=1
            self.assertFalse(upgrade.launch_slot(Path('test.exe'),[],True))
            process.poll.side_effect=OSError('cannot observe process')
            self.assertTrue(upgrade.launch_slot(Path('test.exe'),[],True))
            with patch.object(upgrade,'STARTUP_TIMEOUT',0):
                self.assertTrue(upgrade.launch_slot(Path('test.exe'),[],True))

    def test_startup_event_after_launcher_timeout(self):
        with patch.dict(os.environ,{upgrade.STARTUP_ENV:upgrade.STARTUP_PREFIX+'a'*32}):
            upgrade.signal_startup()
            self.assertNotIn(upgrade.STARTUP_ENV,os.environ)

    def test_zip_paths(self):
        for path in ('../TG Keeper.exe','local-data/accounts.vault','_internal/../TG Keeper.exe',
                     '_internal/COM1.txt','_internal/file:stream','_internal/test.','_internal/FILE'):
            buf=BytesIO()
            with zipfile.ZipFile(buf,'w') as archive:
                archive.writestr(upgrade.EXE,b'test')
                archive.writestr('_internal/file',b'test')
                archive.writestr(path,b'invalid')
            with self.assertRaises(updates.UpdateError):
                upgrade.archive_tree(buf)

    def test_msi_rollback_order(self):
        import _msi
        props={'ProductName':'TG Keeper','UpgradeCode':upgrade.UPGRADE_CODE,'ProductVersion':'1.0.0'}
        seq={'LaunchConditions':100,'InstallInitialize':1500,'RemoveExistingProducts':1501,'InstallFinalize':6600}
        conditions={'Installed OR NOT RollbackDisabled':'required'}
        class View:
            def __init__(self,sql):
                rows=seq if 'InstallExecuteSequence' in sql else props
                if 'LaunchCondition' in sql:
                    rows=conditions
                self.rows=iter(rows.items())
            def Execute(self,_):
                pass
            def Fetch(self):
                data=next(self.rows,None)
                if data:
                    return SimpleNamespace(GetString=lambda i:str(data[i-1]))
        with patch.object(_msi,'OpenDatabase',return_value=SimpleNamespace(OpenView=View,Close=lambda:None)):
            upgrade.validate_msi('example.msi','1.0.0')
            for name,value in [('RemoveExistingProducts',1401),('RemoveExistingProducts',1500),
                               ('RemoveExistingProducts',6600),('LaunchConditions',0),
                               ('LaunchConditions',1501),('InstallInitialize','invalid')]:
                with self.subTest(name=name,value=value),patch.dict(seq,{name:value}):
                    with self.assertRaises(updates.UpdateError):
                        upgrade.validate_msi('example.msi','1.0.0')
            with patch.dict(conditions,clear=True),patch.dict(seq,RemoveExistingProducts=1401):
                with self.assertRaisesRegex(updates.UpdateError,'缺少.*回退事务'):
                    upgrade.validate_msi('example.msi','1.0.0')
            with patch.dict(seq):
                del seq['InstallFinalize']
                with self.assertRaisesRegex(updates.UpdateError,'执行顺序'):
                    upgrade.validate_msi('example.msi','1.0.0')

    def test_invalid_msi_read(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'test.msi'
            path.write_bytes(b'not an installer')
            with self.assertRaisesRegex(updates.UpdateError,'MSI'):
                upgrade.validate_msi(path,'1.0.0')

    def test_github_requests_and_cancellation(self):
        stop=threading.Event()
        with patch.object(version,'REPOSITORY','example/project'),patch.object(updates,'build_opener') as opener:
            get=opener.return_value.open
            for route,mime in (('latest','application/vnd.github+json'),('assets/123','application/octet-stream'),
                               (updates.RELEASE_LIST,'application/vnd.github+json')):
                body=BytesIO(b'abc')
                body.status=200
                get.return_value=body
                self.assertEqual(b''.join(updates.chunks(route,3,stop)),b'abc')
                req=get.call_args.args[0]
                suffix=route if route.startswith('?') else '/'+route
                self.assertEqual(req.full_url,'https://api.github.com/repos/example/project/releases'+suffix)
                self.assertEqual(req.get_header('Accept'),mime)
                self.assertIsNone(req.get_header('Authorization'))
            stop.set()
            with self.assertRaises(updates.UpdateError):
                list(updates.chunks('assets/456',10,stop))
            self.assertEqual(get.call_count,3)


class Releases(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.vault=Vault(root/'vault')
        self.addCleanup(self.vault.close)
        self.manager=Manager(self.vault)
        self.run_cmd=self.manager.execute
        await self.run_cmd('setupPassword',dict(password='temp-test',confirm='temp-test'))
        self.saved=self.vault.path.read_bytes()
        self.downloads=root/'downloads'
        self.root=root
        self.downloads.mkdir()
        self.manager.pick_folder=lambda:str(self.downloads)
        key=Ed25519PrivateKey.generate()
        self.test_key=key
        self.enterContext(patch.multiple(version,REPOSITORY='example/project',PRERELEASE=False,
                                        PUBLIC_KEY=key.public_key().public_bytes_raw().hex(),VERSION='0.3.9'))
        with patch.object(sys,'path',sys.path.copy()):
            scripts=run_path(str(Path(__file__).resolve().parents[1]/'packaging'/'sign_release.py'))
            sign=scripts['sign']
            self.sign=sign
            self.publisher=scripts['main']
            self.verify_release=scripts['verify_release']
        assets=[]
        self.blobs={}
        for i,portable in enumerate((False,True),2):
            name=updates.filename('0.3.10',portable)
            data=b'synthetic fixture '+bytes([i])
            if portable:
                buf=BytesIO()
                with zipfile.ZipFile(buf,'w') as archive:
                    archive.writestr(upgrade.EXE,b'synthetic executable')
                    archive.writestr('_internal/src/test.txt',b'new version')
                data=buf.getvalue()
            (root/name).write_bytes(data)
            self.blobs['assets/'+str(i)]=data
            assets.append(dict(name=name,id=i,state='uploaded'))
        with patch.object(version,'VERSION','0.3.10'),patch.object(upgrade,'validate_msi'):
            self.blobs['assets/1']=sign(root,'已修复测试问题',key)
        assets.append(dict(name=updates.MANIFEST,id=1,state='uploaded'))
        self.release=dict(tag_name='v0.3.10',draft=False,prerelease=False,assets=assets)
        self.http=self.enterContext(patch.object(updates,'response',side_effect=self.respond))

    def respond(self,endpoint):
        return BytesIO(json.dumps(self.release).encode() if endpoint=='latest' else self.blobs[endpoint])

    def test_offline_release_check(self):
        manifest=self.root/updates.MANIFEST
        manifest.write_bytes(self.blobs['assets/1'])
        msi=self.root/updates.filename('0.3.10',False)
        archive=self.root/updates.filename('0.3.10',True)
        def check():
            return ' '.join(self.verify_release(self.root))
        with patch.object(version,'VERSION','0.3.10'),patch.object(upgrade,'validate_msi'), \
                patch.object(upgrade.subprocess,'Popen',side_effect=AssertionError), \
                patch.object(updates,'response',side_effect=AssertionError):
            self.assertEqual(check(),'')
            msi.write_bytes(b'changed')
            self.assertIn('与签名清单不符',check())
            msi.unlink()
            self.assertIn('列出的文件不一致',check())
            archive.write_bytes(b'bad zip')
            self.assertIn('包格式无效',check())
            archive.write_bytes(self.blobs['assets/3'])
            manifest.write_text('{}',encoding='utf-8')
            self.assertIn('签名验证失败',check())
            manifest.unlink()
            self.assertIn('缺少签名清单',check())
            self.assertFalse(manifest.exists())
            self.assertFalse(msi.exists())
            self.assertEqual(archive.read_bytes(),self.blobs['assets/3'])

    def test_offline_publisher_cli(self):
        directory=self.root/'release'
        directory.mkdir()
        package=updates.filename('0.3.10',True)
        shutil.copyfile(self.root/package,directory/package)
        notes=self.root/'notes.txt'
        notes.write_text('离线版本',encoding='utf-8')
        path=self.root/'temporary.pem'
        def cli(*args):
            with patch.object(sys,'argv',['sign_release.py',*map(str,args)]), \
                    patch('builtins.print') as output:
                self.publisher()
                return output.call_args.args[0]
        with patch.object(getpass,'getpass',return_value='temporary test passphrase'), \
                patch.object(version,'REPOSITORY',''),patch.object(version,'VERSION','0.3.10'):
            public=cli('--create-key',path)
            self.assertRegex(public,"^PUBLIC_KEY='[0-9a-f]{64}'$")
            self.assertEqual(cli('--show-public',path),public)
            saved=path.read_bytes()
            self.assertIn(b'BEGIN ENCRYPTED PRIVATE KEY',saved)
            with patch('sys.stderr'),self.assertRaises(SystemExit):
                cli('--create-key',path)
            self.assertEqual(path.read_bytes(),saved)
            with patch('sys.stderr'),self.assertRaises(SystemExit):
                cli(directory,notes,path)
            self.assertFalse((directory/updates.MANIFEST).exists())
            with patch.object(version,'PUBLIC_KEY',public.split("'")[1]):
                cli(directory,notes,path)
                with patch.object(getpass,'getpass',side_effect=AssertionError):
                    self.assertIn('通过',cli('--verify',directory))
                check,plan=upgrade.check_local(directory,True,threading.Event())
                self.assertFalse(check['newer'])
                self.assertIsNone(plan)
            self.http.assert_not_called()

    def test_windows_key_is_reusable_encrypted_and_never_overwritten(self):
        path=self.root/'publisher.dpapi'
        def cli(*args):
            with patch.object(sys,'argv',['sign_release.py',*map(str,args)]), \
                    patch('builtins.print') as output,patch('sys.stderr'), \
                    patch.object(getpass,'getpass',side_effect=AssertionError):
                self.publisher()
                return output.call_args.args[0]
        public=cli('--create-windows-key',path)
        self.assertRegex(public,"^PUBLIC_KEY='[0-9a-f]{64}'$")
        saved=path.read_bytes()
        self.assertTrue(saved.startswith(b'TG-Keeper-publisher-ed25519-v1\n'))
        self.assertEqual(cli('--show-public',path),public)
        with self.assertRaises(SystemExit):
            cli('--create-windows-key',path)
        self.assertEqual(path.read_bytes(),saved)
        with self.assertRaises(SystemExit):
            cli('--create-windows-key',Path.cwd()/'test-key.dpapi')
        directory=self.root/'signed'
        directory.mkdir()
        package=updates.filename('0.3.10',True)
        shutil.copyfile(self.root/package,directory/package)
        notes=self.root/'notes.txt'
        notes.write_text('签名测试',encoding='utf-8')
        with patch.object(version,'PUBLIC_KEY',public.split("'")[1]),patch.object(version,'VERSION','0.3.10'):
            cli(directory,notes,path)
            self.assertIn('通过',cli('--verify',directory))
        path.write_bytes(saved[:-1])
        with self.assertRaises(SystemExit):
            cli('--show-public',path)

    def test_key_creation_rejects_mismatch_and_project_paths(self):
        path=self.root/'temporary.pem'
        with patch.object(getpass,'getpass',side_effect=['one','two']),patch('sys.stderr'), \
                patch.object(sys,'argv',['sign_release.py','--create-key',str(path)]),self.assertRaises(SystemExit):
            self.publisher()
        self.assertFalse(path.exists())
        with patch.object(getpass,'getpass',side_effect=AssertionError),patch('sys.stderr'), \
                patch.object(sys,'argv',['sign_release.py','--create-key','not-created.pem']),self.assertRaises(SystemExit):
            self.publisher()

    async def test_local_signed_portable_update_and_restore_no_network(self):
        self.manager.updates=updates.UpdateSession(True)
        self.manager.updates.installer=upgrade.install
        self.manager.pick_folder=lambda:str(self.root)
        self.enterContext(patch.object(version,'REPOSITORY',''))
        (self.root/updates.filename('0.3.10',False)).unlink()
        with patch.object(version,'VERSION','0.3.10'):
            (self.root/updates.MANIFEST).write_bytes(self.sign(self.root,'本地升级',self.test_key))
            self.assertEqual(self.verify_release(self.root),[])
        info=await self.run_cmd('updateInfo',{})
        self.assertTrue(info['localUpdates'])
        self.assertFalse(info['repository'])
        app=self.fake_app()
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)) as probe:
            result=await self.run_cmd('updateLocal',{'path':'ignored'})
            probe.assert_not_called()
            self.assertEqual(result['notes'],'本地升级')
            self.assertNotIn('signed',result)
            args=dict(token=result['installToken'],confirmed=True)
            with self.assertRaises(Problem):
                await self.run_cmd('updateInstall',dict(args,confirmed=False))
            probe.assert_not_called()
            staged=await self.run_cmd('updateInstall',args)
            probe.assert_called_once()
        with patch.object(upgrade.subprocess,'Popen') as start:
            self.assertTrue(upgrade.dispatch(['--portable']))
            start.assert_called_once()
        await self.run_cmd('updateUndo',dict(confirmed=True,token=staged['undoToken']))
        self.assertFalse(upgrade.dispatch(['--portable']))
        self.assertEqual((app/'local-data'/'accounts.vault').read_bytes(),b'test fixture')
        self.http.assert_not_called()

    async def test_local_msi_native_tables_signed_and_rejected(self):
        self.manager.pick_folder=lambda:str(self.root)
        msi=self.root/updates.filename('0.3.10',False)
        msi.unlink()
        metadata_only_msi(msi,'0.3.10',1401)
        with patch.object(version,'VERSION','0.3.10'):
            with self.assertRaisesRegex(updates.UpdateError,'回退事务'):
                self.sign(self.root,'旧版顺序',self.test_key)
            msi.unlink()
            metadata_only_msi(msi,'0.3.10')
            (self.root/updates.MANIFEST).write_bytes(self.sign(self.root,'测试更新',self.test_key))
            self.assertEqual(self.verify_release(self.root),[])
        with patch.object(upgrade.subprocess,'Popen',side_effect=AssertionError):
            reply=await self.run_cmd('updateLocal',{})
            self.assertEqual(reply['name'],msi.name)
            self.assertNotIn('installToken',reply)
        self.fake_app()
        self.manager.updates.installer=upgrade.install
        with patch.object(upgrade.subprocess,'Popen') as start:
            reply=await self.run_cmd('updateLocal',{})
            start.assert_not_called()
            args=dict(confirmed=True,token=reply['installToken'])
            result=await self.run_cmd('updateInstall',args)
            self.assertTrue(result['exitForInstall'])
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0][1:3],['/i',str(msi)])
        self.http.assert_not_called()

    async def test_lock_during_local_selection_and_recheck(self):
        (self.root/updates.MANIFEST).write_bytes(self.blobs['assets/1'])
        self.manager.updates=updates.UpdateSession(True)
        self.manager.updates.installer=upgrade.install
        ready,release=threading.Event(),threading.Event()
        def select():
            ready.set()
            release.wait(5)
            return str(self.root)
        self.manager.pick_folder=select
        selection=asyncio.create_task(self.run_cmd('updateLocal',{}))
        try:
            self.assertTrue(await asyncio.to_thread(ready.wait,3))
            await self.run_cmd('lock',{})
        finally:
            release.set()
        self.assertTrue((await selection)['cancelled'])
        self.assertIsNone(self.manager.updates.downloaded)
        await self.run_cmd('unlock',dict(password='temp-test'))
        token=(await self.run_cmd('updateLocal',{}))['installToken']
        self.manager.pick_folder=lambda:None
        self.assertTrue((await self.run_cmd('updateLocal',{}))['cancelled'])
        with self.assertRaises(Problem):
            await self.run_cmd('updateInstall',dict(confirmed=True,token=token))
        self.http.assert_not_called()

    async def test_local_update_rejects_tamper_and_revokes_old_confirmation(self):
        self.manager.updates=updates.UpdateSession(True)
        self.manager.updates.installer=upgrade.install
        self.manager.pick_folder=lambda:str(self.root)
        manifest=self.root/updates.MANIFEST
        manifest.write_bytes(self.blobs['assets/1'])
        package=self.root/updates.filename('0.3.10',True)
        app=self.fake_app()
        with patch.object(upgrade.subprocess,'run',side_effect=AssertionError):
            result=await self.run_cmd('updateLocal',{})
            args=dict(token=result['installToken'],confirmed=True)
            package.write_bytes(b'x'*package.stat().st_size)
            with self.assertRaisesRegex(Problem,'校验失败'):
                await self.run_cmd('updateInstall',args)
            with self.assertRaisesRegex(Problem,'不符'):
                await self.run_cmd('updateLocal',{})
            package.write_bytes(self.blobs['assets/3'])
            token=(await self.run_cmd('updateLocal',{}))['installToken']
            await self.run_cmd('updateCancel',{})
            with self.assertRaises(Problem):
                await self.run_cmd('updateInstall',dict(token=token,confirmed=True))
            signed=json.loads(manifest.read_bytes())
            signed['payload']+=' '
            manifest.write_text(json.dumps(signed),encoding='utf-8')
            with self.assertRaisesRegex(Problem,'签名验证失败'):
                await self.run_cmd('updateLocal',{})
        self.assertFalse((app/upgrade.VERSIONS).exists())
        self.http.assert_not_called()

    async def test_local_update_requires_key_folder_and_newer_matching_release(self):
        self.manager.pick_folder=lambda:None
        self.assertTrue((await self.run_cmd('updateLocal',{}))['cancelled'])
        self.manager.pick_folder=lambda:str(self.root)
        with patch.object(version,'PUBLIC_KEY',''):
            with self.assertRaisesRegex(Problem,'公钥'):
                await self.run_cmd('updateLocal',{})
        with self.assertRaisesRegex(Problem,'缺少签名清单'):
            await self.run_cmd('updateLocal',{})
        (self.root/updates.MANIFEST).write_bytes(self.blobs['assets/1'])
        with patch.object(version,'REPOSITORY',''):
            with self.assertRaisesRegex(Problem,'不一致'):
                await self.run_cmd('updateLocal',{})
        with patch.object(version,'VERSION','0.3.10'):
            result=await self.run_cmd('updateLocal',{})
            self.assertFalse(result['newer'])
            self.assertNotIn('installToken',result)
        await self.run_cmd('lock',{})
        with self.assertRaises(Problem):
            await self.run_cmd('updateLocal',{})
        self.http.assert_not_called()

    async def asyncTearDown(self):
        self.assertEqual(self.vault.path.read_bytes(),self.saved)
        self.assertFalse(list(self.downloads.glob('*.part')))

    async def offer(self):
        offer=await self.run_cmd('updateCheck',{})
        self.assertTrue(offer['newer'])
        self.assertEqual(offer['notes'],'已修复测试问题')
        return dict(token=offer['token'],confirmed=True)

    async def prepared(self,portable=True):
        session=updates.UpdateSession(portable)
        self.manager.updates=session
        session.installer=upgrade.install
        result=await self.run_cmd('updateDownload',await self.offer())
        self.assertNotIn('signed',result)
        return dict(confirmed=True,token=result['installToken']),Path(result['path'])

    def fake_app(self):
        app=self.root/'模拟程序'
        app.mkdir()
        (app/upgrade.EXE).write_bytes(b'old program')
        (app/'local-data').mkdir()
        (app/'local-data'/'accounts.vault').write_bytes(b'test fixture')
        self.enterContext(patch.object(sys,'executable',str(app/upgrade.EXE)))
        self.enterContext(patch.object(sys,'frozen',True,create=True))
        return app

    async def test_staged_activation_and_fallback(self):
        args,path=await self.prepared()
        app=self.fake_app()
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)) as probe:
            with self.assertRaises(Problem):
                await self.run_cmd('updateInstall',dict(args,confirmed=False))
            probe.assert_not_called()
            self.assertTrue((await self.run_cmd('updateInstall',args))['staged'])
            with self.assertRaises(Problem):
                await self.run_cmd('updateInstall',args)
            self.assertEqual(probe.call_count,1)
            self.assertEqual(probe.call_args.args[0][1:],['--update-probe','0.3.10'])
        base=app/upgrade.VERSIONS
        slot=upgrade.read_slots(base)[0]
        child=upgrade.verify_slot(base,slot)
        self.assertTrue(path.exists())
        with patch.object(upgrade.subprocess,'Popen') as start:
            self.assertTrue(upgrade.dispatch(['--portable','--login-tray','--ignored']))
            self.assertEqual(start.call_args.args[0],[str(child),'--portable','--login-tray'])
            self.assertFalse(upgrade.dispatch(['--portable','--previous-version']))
            with patch.object(sys,'executable',str(child)):
                from desktop import data_directory
                from keeper.autostart import StartupLink
                self.assertEqual(data_directory(True),app/'local-data')
                self.assertEqual(StartupLink(portable=True).exe,app/upgrade.EXE)
                self.assertFalse(upgrade.dispatch([]))
            child.write_bytes(b'corrupted child')
            self.assertFalse(upgrade.dispatch([]))
            self.assertEqual(start.call_count,1)
        self.assertEqual((app/upgrade.EXE).read_bytes(),b'old program')
        self.assertEqual((app/'local-data'/'accounts.vault').read_bytes(),b'test fixture')

    async def test_previous_version_shortcut_and_damage_recovery(self):
        args,_=await self.prepared()
        app=self.fake_app()
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)):
            await self.run_cmd('updateInstall',args)
        base=app/upgrade.VERSIONS
        slot=upgrade.read_slots(base)[0]
        previous=dict(slot,folder='build-previous')
        old=base/previous['folder']
        shutil.copytree(base/slot['folder'],old)
        upgrade.publish_slot(base,[slot,previous],threading.Event(),upgrade.read_record(base))
        before=(base/'active.json').read_bytes()
        with patch.object(upgrade.subprocess,'Popen') as start:
            self.assertTrue(upgrade.dispatch(['--portable','--previous-version']))
            self.assertEqual(start.call_args.args[0],[str(old/upgrade.EXE),'--portable'])
            self.assertEqual((base/'active.json').read_bytes(),before)
            (base/slot['folder']/'_internal'/'src'/'test.txt').write_bytes(b'unexpected')
            self.assertTrue(upgrade.dispatch(['--portable']))
            self.assertEqual(start.call_args.args[0],[str(old/upgrade.EXE),'--portable'])
            (base/'active.json').write_bytes(b'incomplete')
            self.assertFalse(upgrade.dispatch(['--portable']))
            self.assertEqual(start.call_count,2)

    async def test_early_exit_requires_manual_fallback_choice(self):
        args,_=await self.prepared()
        app=self.fake_app()
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)):
            await self.run_cmd('updateInstall',args)
        base=app/upgrade.VERSIONS
        before=upgrade.read_record(base)
        answer=Mock(return_value=False)
        with patch.object(upgrade.subprocess,'Popen') as start:
            start.return_value.poll.return_value=1
            for flag in ('--login-tray','--login-window','--due-check'):
                self.assertTrue(upgrade.dispatch(['--portable',flag],answer))
                self.assertNotIn(upgrade.STARTUP_ENV,start.call_args.kwargs['env'])
            answer.assert_not_called()
            self.assertTrue(upgrade.dispatch(['--portable'],answer))
            answer.assert_called_once_with()
            answer.return_value=True
            self.assertFalse(upgrade.dispatch(['--portable'],answer))
            self.assertEqual(answer.call_count,2)
            self.assertEqual(start.call_count,5)
        self.assertEqual(upgrade.read_record(base),before)
        self.assertEqual((app/'local-data'/'accounts.vault').read_bytes(),b'test fixture')

    async def test_undo_first_portable_update_after_reopening(self):
        args,path=await self.prepared()
        app=self.fake_app()
        base=app/upgrade.VERSIONS
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)):
            reply=await self.run_cmd('updateInstall',args)
        self.assertEqual(reply['pendingVersion'],'0.3.10')
        self.assertEqual(set(reply),{'pendingVersion','staged','undoToken'})
        child=upgrade.verify_slot(base,upgrade.read_slots(base)[0])
        before=upgrade.read_record(base)
        undo=dict(token=reply['undoToken'],confirmed=True)
        with self.assertRaises(Problem):
            await self.run_cmd('updateUndo',dict(undo,confirmed=False))
        await self.run_cmd('updateCancel',{})
        with self.assertRaises(Problem):
            await self.run_cmd('updateUndo',undo)
        with self.assertRaisesRegex(Problem,'待生效'):
            await self.run_cmd('updateCheck',{})
        reopened=await self.run_cmd('updateInfo',{})
        self.assertEqual(reopened['pendingVersion'],'0.3.10')
        await self.run_cmd('lock',{})
        with self.assertRaises(Problem):
            await self.run_cmd('updateUndo',dict(undo,token=reopened['undoToken']))
        await self.run_cmd('unlock',dict(password='temp-test'))
        with self.assertRaises(Problem):
            await self.run_cmd('updateUndo',dict(undo,token=reopened['undoToken']))
        self.assertEqual(upgrade.read_record(base),before)
        undo['token']=(await self.run_cmd('updateInfo',{}))['undoToken']
        self.assertTrue((await self.run_cmd('updateUndo',undo))['undone'])
        self.assertNotIn('pendingVersion',await self.run_cmd('updateInfo',{}))
        with self.assertRaises(Problem):
            await self.run_cmd('updateUndo',undo)
        self.assertIsNone(upgrade.read_record(base))
        self.assertFalse(upgrade.dispatch(['--portable']))
        self.assertTrue(child.is_file() and path.is_file())
        self.assertEqual((app/'local-data'/'accounts.vault').read_bytes(),b'test fixture')

    async def test_undo_checks_record_and_restores_original_bytes(self):
        first,_=await self.prepared()
        app=self.fake_app()
        base=app/upgrade.VERSIONS
        record=base/'active.json'
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)):
            await self.run_cmd('updateInstall',first)
        original=record.read_bytes()
        running=upgrade.verify_slot(base,upgrade.read_slots(base)[0])
        name=updates.filename('0.3.11',True)
        with zipfile.ZipFile(self.root/name,'w') as archive:
            archive.writestr(upgrade.EXE,b'next synthetic executable')
            archive.writestr('_internal/src/test.txt',b'next version')
        with patch.object(version,'VERSION','0.3.11'):
            self.blobs['assets/1']=self.sign(self.root,'已修复测试问题',self.test_key)
        self.release['tag_name']='v0.3.11'
        self.release['assets'][1]['name']=name
        self.blobs['assets/3']=(self.root/name).read_bytes()
        with patch.object(sys,'executable',str(running)),patch.object(version,'VERSION','0.3.10'), \
                patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)):
            args,_=await self.prepared()
            result=await self.run_cmd('updateInstall',args)
        self.assertEqual(result['pendingVersion'],'0.3.11')
        with patch.object(upgrade.subprocess,'Popen') as start:
            start.return_value.poll.side_effect=[1,0]
            confirm=Mock(return_value=True)
            self.assertTrue(upgrade.dispatch(['--portable'],confirm))
            confirm.assert_called_once_with()
            self.assertEqual(start.call_count,2)
            self.assertEqual(start.call_args.args[0],[str(running),'--portable'])
        with patch.object(upgrade.subprocess,'Popen',side_effect=[OSError('launch failed'),None]) as start:
            self.assertTrue(upgrade.dispatch(['--portable','--login-tray']))
            self.assertEqual(start.call_args.args[0],[str(running),'--portable','--login-tray'])
        undo=dict(token=result['undoToken'],confirmed=True)
        staged=record.read_bytes()
        record.write_bytes(b'external change')
        with self.assertRaisesRegex(Problem,'启动记录已改变'):
            await self.run_cmd('updateUndo',undo)
        self.assertEqual(record.read_bytes(),b'external change')
        record.write_bytes(staged)
        with patch.object(upgrade.os,'replace',side_effect=OSError('interrupted')):
            with self.assertRaises(Problem):
                await self.run_cmd('updateUndo',undo)
        self.assertEqual(record.read_bytes(),staged)
        await self.run_cmd('updateUndo',undo)
        self.assertEqual(record.read_bytes(),original)
        self.assertEqual(upgrade.verify_slot(base,upgrade.read_slots(base)[0]),running)

    async def test_record_changed_during_probe(self):
        args,_=await self.prepared()
        app=self.fake_app()
        base=app/upgrade.VERSIONS
        record=base/'active.json'
        def change(*args,**kwargs):
            record.write_bytes(b'other instance')
            return SimpleNamespace(returncode=0)
        with patch.object(upgrade.subprocess,'run',side_effect=change):
            with self.assertRaisesRegex(Problem,'启动记录已改变'):
                await self.run_cmd('updateInstall',args)
        self.assertEqual(record.read_bytes(),b'other instance')
        self.assertEqual(list(base.iterdir()),[record])
        self.assertNotIn('pendingVersion',await self.run_cmd('updateInfo',{}))

    async def test_interrupted_publish_and_failed_probe(self):
        args,path=await self.prepared()
        app=self.fake_app()
        base=app/upgrade.VERSIONS
        base.mkdir()
        record=base/'active.json'
        record.write_bytes(b'old pointer')
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=1)):
            with self.assertRaisesRegex(Problem,'自检'):
                await self.run_cmd('updateInstall',args)
        path.unlink()
        args,_=await self.prepared()
        with patch.object(upgrade.subprocess,'run',return_value=SimpleNamespace(returncode=0)), \
                patch.object(upgrade.os,'replace',side_effect=OSError('interrupted')):
            with self.assertRaises(Problem):
                await self.run_cmd('updateInstall',args)
        self.assertEqual(record.read_bytes(),b'old pointer')
        self.assertEqual(list(base.iterdir()),[record])
        self.assertEqual((app/upgrade.EXE).read_bytes(),b'old program')

    async def test_install_permission_and_tamper(self):
        args,path=await self.prepared()
        with self.assertRaisesRegex(Problem,'开发环境'):
            await self.run_cmd('updateInstall',args)
        path.unlink()
        args,path=await self.prepared()
        self.fake_app()
        path.write_bytes(b'X'*path.stat().st_size)
        with patch.object(upgrade.subprocess,'run') as start:
            with self.assertRaisesRegex(Problem,'校验失败'):
                await self.run_cmd('updateInstall',args)
            start.assert_not_called()

    async def test_msi_explicit_handoff(self):
        args,path=await self.prepared(False)
        app=self.fake_app()
        with patch.object(upgrade,'validate_msi') as verify,patch.object(upgrade.subprocess,'Popen') as start:
            result=await self.run_cmd('updateInstall',dict(args,path='ignored',version='ignored'))
            self.assertTrue(result['exitForInstall'])
            verify.assert_called_once_with(path,'0.3.10')
            command=start.call_args.args[0]
            self.assertEqual(Path(command[0]).name,'msiexec.exe')
            self.assertEqual(command[1:],['/i',str(path),'/norestart','INSTALLFOLDER='+str(app)])
            self.assertEqual((app/upgrade.EXE).read_bytes(),b'old program')

    async def test_cancel_and_lock_clear_install_token(self):
        args,path=await self.prepared()
        await self.run_cmd('updateCancel',{})
        self.assertIsNone(self.manager.updates.downloaded)
        path.unlink()
        args,_=await self.prepared()
        await self.run_cmd('lock',{})
        self.assertIsNone(self.manager.updates.downloaded)
        await self.run_cmd('unlock',dict(password='temp-test'))
        with self.assertRaisesRegex(Problem,'先检查'):
            await self.run_cmd('updateInstall',args)

    async def test_signed_packages_and_explicit_confirmation(self):
        for portable,index in ((False,2),(True,3)):
            self.manager.updates=updates.UpdateSession(portable)
            args=await self.offer()
            for invalid in (dict(args,confirmed=False),dict(args,token='old')):
                with self.assertRaises(Problem):
                    await self.run_cmd('updateDownload',invalid)
            with patch.object(self.manager,'pick_folder',return_value=None):
                self.assertTrue((await self.run_cmd('updateDownload',args))['cancelled'])
            target=Path((await self.run_cmd('updateDownload',args))['path'])
            self.assertEqual(target,self.downloads/updates.filename('0.3.10',portable))
            self.assertEqual(target.read_bytes(),self.blobs['assets/'+str(index)])
            with self.assertRaises(Problem):
                await self.run_cmd('updateDownload',args)
            with self.assertRaisesRegex(Problem,'同名'):
                await self.run_cmd('updateDownload',await self.offer())
            self.assertEqual(target.read_bytes(),self.blobs['assets/'+str(index)])

    async def test_startup_checks_once_only_with_consent_and_no_download_plan(self):
        self.assertFalse(self.manager.view()['prefs']['checkUpdatesOnStart'])
        self.assertEqual(await self.run_cmd('updateStartup',{'enabled':True}),{})
        with patch.dict(self.vault.data['prefs'],checkUpdatesOnStart=True):
            self.manager.due_launch=True
            self.assertEqual(await self.run_cmd('updateStartup',{}),{})
            self.manager.due_launch=False
            with patch.object(version,'PUBLIC_KEY',''):
                self.assertEqual(await self.run_cmd('updateStartup',{}),{})
            self.http.assert_not_called()
            self.assertEqual(await self.run_cmd('updateStartup',{}),dict(available='0.3.10',prerelease=False))
            self.assertIsNone(self.manager.updates.plan)
            self.assertIsNone(self.manager.updates.downloaded)
            self.assertEqual(await self.run_cmd('updateStartup',{}),{})
            self.assertEqual(self.http.call_count,2)
            with self.assertRaises(Problem):
                await self.run_cmd('updateDownload',{'confirmed':True})
            self.assertTrue((await self.offer())['token'])
        await self.run_cmd('lock',{})
        with self.assertRaises(Problem):
            await self.run_cmd('updateStartup',{})

    async def test_startup_silent_on_invalid_signature_network_error_or_current(self):
        with patch.dict(self.vault.data['prefs'],checkUpdatesOnStart=True):
            for mode in ('network','tampered','current'):
                self.manager.updates=updates.UpdateSession(False)
                with patch.dict(self.blobs),patch.object(version,'VERSION','0.3.10' if mode=='current' else '0.3.9'):
                    if mode=='network':
                        self.http.side_effect=TimeoutError()
                    else:
                        self.http.side_effect=self.respond
                    if mode=='tampered':
                        self.blobs['assets/1']=b'{}'
                    self.assertEqual(await self.run_cmd('updateStartup',{}),{})
                    self.assertIsNone(self.manager.updates.plan)

    async def test_startup_result_discarded_after_lock_or_manual_check(self):
        for mode in ('manual','lock'):
            self.manager.updates=updates.UpdateSession(False)
            started=threading.Event()
            def delayed(portable,stop):
                started.set()
                stop.wait(5)
                return dict(newer=True,version='2.0.0',prerelease=False),dict(token='obsolete')
            with patch.dict(self.vault.data['prefs'],checkUpdatesOnStart=True):
                with patch.object(updates,'check',delayed):
                    task=asyncio.create_task(self.run_cmd('updateStartup',{}))
                    self.assertTrue(await asyncio.to_thread(started.wait,2))
                if mode=='manual':
                    args=await self.offer()
                else:
                    await self.run_cmd('lock',{})
                self.assertEqual(await asyncio.wait_for(task,2),{})
                if mode=='manual':
                    self.assertEqual(self.manager.updates.plan['token'],args['token'])

    async def test_signed_preview_checks_channel_and_never_falls_back(self):
        release=dict(self.release,prerelease=True)
        self.blobs[updates.RELEASE_LIST]=json.dumps([
            dict(self.release,tag_name='v0.3.9'),release,
            dict(release,draft=True,tag_name='v0.3.11')]).encode()
        with patch.object(version,'PRERELEASE',True):
            with self.assertRaisesRegex(Problem,'发布类型'):
                await self.run_cmd('updateCheck',{})
            with patch.object(version,'VERSION','0.3.10'),patch.object(upgrade,'validate_msi'):
                signed=self.sign(self.root,'测试版',self.test_key)
            self.blobs['assets/1']=signed
            result=await self.run_cmd('updateCheck',{})
            self.assertTrue(result['prerelease'] and result['newer'])
            self.assertEqual(result['notes'],'测试版')
            self.assertEqual(result['name'],updates.filename('0.3.10',False))
            with patch.object(os,'startfile') as browser:
                await self.run_cmd('updateOpen',dict(confirmed=True))
                browser.assert_called_once_with('https://github.com/example/project/releases/tag/v0.3.10')
            self.blobs[updates.RELEASE_LIST]=json.dumps([dict(release,assets=[])]).encode()
            with self.assertRaisesRegex(Problem,'不完整'):
                await self.run_cmd('updateCheck',{})
            with self.assertRaises(Problem):
                await self.run_cmd('updateDownload',dict(confirmed=True,token=result['token']))
        with self.assertRaisesRegex(updates.UpdateError,'正式版'):
            updates.release_offer(json.loads(signed),True)

    async def test_public_check_never_offers_an_unsigned_install(self):
        items=[dict(self.release,tag_name=tag,draft=draft,prerelease=pre,html_url='https://other.example',
                    body='untrusted') for tag,draft,pre in [
                    ('v0.3.9',False,False),('v10.0.0',True,False),('v0.3.10',False,True),
                    ('v99.0.0/../../',False,False),('v0.3.8',False,True)]]
        self.blobs[updates.RELEASE_LIST]=json.dumps(items).encode()
        with patch.object(version,'PUBLIC_KEY',''),patch.object(os,'startfile') as browser:
            info=await self.run_cmd('updateInfo',{})
            self.assertEqual(info['repository'],'example/project')
            self.assertFalse(info['localUpdates'])
            self.http.assert_not_called()
            args=dict(confirmed=True,url='https://other.example',repository='some/other')
            with self.assertRaises(Problem):
                await self.run_cmd('updateOpen',{})
            result=await self.run_cmd('updateCheck',args)
            self.assertEqual(result,dict(version='0.3.10',newer=True,previewOnly=True,prerelease=True))
            browser.assert_not_called()
            await self.run_cmd('updateOpen',args)
            browser.assert_called_once_with('https://github.com/example/project/releases/tag/v0.3.10')
            for cmd in ('updateDownload','updateInstall','updateLocal'):
                with self.assertRaises(Problem):
                    await self.run_cmd(cmd,args)
            self.http.assert_called_once_with(updates.RELEASE_LIST)
            await self.run_cmd('updateCancel',{})
            await self.run_cmd('updateOpen',args)
            browser.assert_called_with('https://github.com/example/project/releases')
            self.assertFalse(list(self.downloads.iterdir()))
            self.assertEqual(self.vault.path.read_bytes(),self.saved)

    async def test_public_check_equal_older_empty_and_invalid(self):
        with patch.object(version,'PUBLIC_KEY',''):
            for tag in ('v0.3.9','v0.2.9'):
                self.blobs[updates.RELEASE_LIST]=json.dumps([dict(self.release,tag_name=tag)]).encode()
                result=await self.run_cmd('updateCheck',{})
                self.assertFalse(result['newer'] or result['prerelease'])
            for invalid in (b'[]',b'{}',b'not JSON',b'[null,{"tag_name":"v9.9.9"}]'):
                self.blobs[updates.RELEASE_LIST]=invalid
                with self.assertRaises(Problem):
                    await self.run_cmd('updateCheck',{})
            self.assertIsNone(self.manager.updates.public_version)
        with patch.object(version,'PUBLIC_KEY','invalid'):
            self.http.reset_mock()
            with self.assertRaises(Problem):
                await self.run_cmd('updateCheck',{})
            self.http.assert_not_called()

    async def test_cancel_public_check_discards_late_response(self):
        started=threading.Event()
        def delayed(endpoint,size,stop):
            started.set()
            stop.wait(4)
            yield json.dumps([self.release]).encode()
        with patch.object(version,'PUBLIC_KEY',''),patch.object(updates,'chunks',delayed):
            pending=asyncio.create_task(self.run_cmd('updateCheck',{}))
            self.assertTrue(await asyncio.to_thread(started.wait,2))
            await self.run_cmd('updateCancel',{})
            self.assertTrue((await pending)['cancelled'])
            self.assertIsNone(self.manager.updates.public_version)

    async def test_unconfigured_and_locked_do_not_connect(self):
        with patch.object(version,'REPOSITORY',''):
            self.assertFalse((await self.run_cmd('updateInfo',{}))['repository'])
            with self.assertRaises(Problem):
                await self.run_cmd('updateCheck',dict(repository='example/project'))
        await self.run_cmd('lock',{})
        for cmd in ('updateInfo','updateCheck','updateDownload','updateOpen'):
            with self.assertRaises(Problem):
                await self.run_cmd(cmd,{})
        self.http.assert_not_called()

    async def test_invalid_signature_and_downgrade(self):
        with patch.object(version,'VERSION','0.4.0'):
            result=await self.run_cmd('updateCheck',{})
            self.assertFalse(result['newer'])
            self.assertNotIn('token',result)
        args=await self.offer()
        self.release['tag_name']='v0.3.11'
        with self.assertRaisesRegex(Problem,'不一致'):
            await self.run_cmd('updateCheck',{})
        self.release['tag_name']='v0.3.10'
        signed=json.loads(self.blobs['assets/1'])
        signed['payload']+=' '
        self.blobs['assets/1']=json.dumps(signed).encode()
        with self.assertRaisesRegex(Problem,'签名验证失败'):
            await self.run_cmd('updateCheck',{})
        with self.assertRaises(Problem):
            await self.run_cmd('updateDownload',args)
        self.assertFalse(list(self.downloads.iterdir()))

    async def test_interrupt_and_corruption(self):
        args=await self.offer()
        data=self.blobs['assets/2']
        for bad in (data[:-1],data+b'!',data[:-1]+b'!'):
            self.blobs['assets/2']=bad
            with self.assertRaises(Problem):
                await self.run_cmd('updateDownload',args)
        def interrupt(*_):
            yield b'partial'
            raise ConnectionResetError()
        with patch.object(updates,'chunks',interrupt),self.assertRaises(Problem):
            await self.run_cmd('updateDownload',args)
        self.assertFalse(list(self.downloads.iterdir()))

    async def test_lock_during_download(self):
        args=await self.offer()
        started=threading.Event()
        def delayed(endpoint,size,stop):
            started.set()
            stop.wait(5)
            yield self.blobs[endpoint]
        with patch.object(updates,'chunks',delayed):
            pending=asyncio.create_task(self.run_cmd('updateDownload',args))
            self.assertTrue(await asyncio.to_thread(started.wait,2))
            await asyncio.wait_for(self.run_cmd('lock',{}),1)
            with self.assertRaisesRegex(Problem,'取消'):
                await pending
        self.assertFalse(list(self.downloads.iterdir()))

    def test_redirect_and_version_limits(self):
        for url in ('http://api.github.com/', 'https://evil.example/', 'https://api.github.com@evil.example/'):
            with self.assertRaises(updates.UpdateError):
                updates.GitHubRedirect().redirect_request(None,None,302,'',{},url)
        for invalid in ('v0.4.1','1.0.0-beta','0.0.01','1.0.0/../../other'):
            with self.assertRaises(ValueError):
                updates.filename(invalid,False)
