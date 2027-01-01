"""Offline Windows end-to-end test. Run from the project root with -m tests.due_smoke."""
import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch
import webview
from desktop import launch
from keeper.service import Manager,now
from keeper.vault import Vault


def main(portable=False):
    calls=[]
    observed=[]
    create=webview.create_window
    start=webview.start

    async def check(manager,state,account):
        calls.append(account['uid'])
        account.update(attempt=now(),status='timeout')
        return '模拟网络超时',None

    def verify():
        window=webview.windows[0]
        try:
            for _ in range(100):
                if window.evaluate_js("document.querySelector('#gateForm h2')?.textContent.includes('等待解锁')"):
                    break
                time.sleep(.1)
            else:
                raise AssertionError('Scheduled gate missing')
            assert window.evaluate_js("document.querySelector('.gate-brand').textContent.includes('便携模式')")==portable
            assert not calls
            window.evaluate_js("""document.querySelector('#gateForm [name=password]').value='test-password';
                document.querySelector('#gateForm').requestSubmit();true""")
            for _ in range(50):
                if window.evaluate_js("!document.querySelector('#dueExit').hidden"):
                    observed.append('countdown')
                    break
                time.sleep(.1)
            if window.events.closed.wait(20):
                return
        finally:
            if not window.events.closed.is_set():
                observed.append('forced close')
                window.destroy()

    with TemporaryDirectory() as root:
        directory=Path(root)/'local-data' if portable else Path(root)
        vault=Vault(directory,portable=portable)
        try:
            manager=Manager(vault)
            asyncio.run(manager.execute('setupPassword',dict(password='test-password',confirm='test-password')))
            data=vault.data
            data['app']=dict(id=1,hash='fake')
            data['prefs'].update(interval=1,checkOnStart=True,closeToTray=True)
            data['wakeTime']='08:30'
            data['accounts']=[dict(uid=i,session='fake',name='测试',zone='+',tail='1234',phoneNote='',
                group='常用',email='',status='cached',muse=False,success=0,attempt=attempt,events=[],
                devices=[],photoData=None) for i,attempt in enumerate([0,now()])]
            vault.commit(data)
        finally:
            vault.close()
        with patch.object(Manager,'background_check',check),patch('keeper.service.client_for',side_effect=AssertionError),\
             patch.object(webview,'create_window',lambda *a,**k:create(*a,**dict(k,hidden=True))),\
             patch.object(webview,'start',lambda callback,**k:start(verify,**k)):
            launch(directory,due_check=True,portable=portable)
        assert observed==['countdown'] and calls==[0],(observed,calls)
        vault=Vault(directory,portable=portable)
        try:
            assert not vault.wake_due(now())
            assert vault.data['diagnostics'][0]['action']=='scheduledCheck'
        finally:
            vault.close()
    print('PASS: locked due check, one simulated account, countdown, auto-exit, no repeat')


if __name__=='__main__':
    main('--portable' in sys.argv)
