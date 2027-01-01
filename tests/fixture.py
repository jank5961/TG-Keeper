"""Offline desktop integration harness. Only exposes synthetic local operations."""
import json
import sys
import tempfile
from unittest.mock import patch
from types import SimpleNamespace as Obj
from datetime import datetime, timezone, timedelta
from telethon import types
from desktop import Bridge, render
from keeper.vault import Vault
from keeper.autostart import StartupLink
from keeper.service import now, DAY

ALLOWED={'gate','setupPassword','unlock','lock','prefs','plugin','reminders','view','reorder',
         'wakeStatus','wakeSet','updateInfo','updateCancel',
         'startupStatus','startupSet',
         'diagnostics','clearDiagnostics','moveGroup','undoGroup',
         'backupList','backupCreate','backupPreview','backupRestore','profile',
         'transferPick','transferExport','transferPreview','transferApply','transferCancel',
         'storageEnhance','storagePick','storageMove','readOfficial','closeOfficial','seenOfficial'}

class FakeWake:
    time=''
    def configure(self,clock=None,expected=None):
        if clock is not None:
            assert self.time==expected
            self.time=clock
        return self.time

class Notices:
    def __init__(self,uid):
        self.uid=uid
    async def connect(self):
        pass
    async def disconnect(self):
        pass
    async def get_me(self):
        return Obj(id=self.uid)
    async def get_input_entity(self,peer):
        assert peer==types.PeerUser(777000)
        return types.InputPeerUser(777000,self.uid)
    async def iter_messages(self,peer,limit):
        assert peer==types.InputPeerUser(777000,self.uid) and limit==20
        if self.uid==1001:
            return
        texts=['检测到新设备登录。\n设备为 Windows 电脑，请在「设置 → 设备」中核对本次登录。',
               '两步验证设置已更新。如果这项操作不是由你完成，请检查账号的安全设置。',
               '你已成功登录 Telegram Desktop。','你已在另一台设备上确认了此次登录。']
        for i in range(20):
            yield Obj(id=100-i,chat_id=777000,message=texts[i%4] if i!=15 else '<img src="test">',
                      date=datetime.now(timezone.utc)-timedelta(hours=i*5))

with tempfile.TemporaryDirectory() as directory:
    from pathlib import Path
    vault=Vault(Path(directory)/'原目录')
    vault.data['prefs'].update(checkOnStart=False)
    for i in range(50):
        vault.data['accounts'].append(dict(uid=1000+i,session='sample-'+str(1000+i),name='示例账号 '+str(i+1),
            zone='+',tail=str(3000+i),phoneNote='' if i%2==0 else '工作卡',group='常用',
            email='',status='cached',muse=False,success=now(),attempt=now(),
            events=[],devices=[],photoData=None))
    bridge=Bridge(vault)
    bridge._manager.wake_task=FakeWake()
    bridge._manager.startup_link=StartupLink(Path(directory))
    bridge._manager.pick_folder=lambda:directory
    bridge._manager.pick_transfer_file=lambda:str(next(Path(directory).glob('*.tkm')))
    try:
        first=vault.data['accounts'][0]
        bridge._manager.official[first['uid']]=dict(status='ok',unread=3,top=100,latest=now(),checked=now())
        first.update(status='ok',devices=[dict(current=True,created=now()-2*DAY,
            name='测试电脑',id=1,hash=0,icon='screen',active=now(),muse=False)])
        print(json.dumps(render('fixture')),flush=True)
        for line in sys.stdin:
            cmd,p=json.loads(line)
            assert cmd in ALLOWED
            with patch('keeper.service.client_for',side_effect=lambda _,s:Notices(int(s[7:]))):
                print(json.dumps(bridge.request(bridge._token,cmd,p)),flush=True)
    finally:
        bridge._stop()
        vault.close()
