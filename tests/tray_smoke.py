"""Run the native tray, WebView2 and bridge together with offline notifications."""
import asyncio
from contextlib import closing,ExitStack
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

import webview
import win32event
from desktop import launch
from keeper import upgrade
from keeper.service import Manager,now
from keeper.tray import Tray
from keeper.vault import Vault


def seed(directory,portable):
    with closing(Vault(directory,portable=portable)) as vault:
        manager=Manager(vault)
        asyncio.run(manager.execute('setupPassword',dict(password='test-pass',confirm='test-pass')))
        data=vault.data
        data['app']=dict(id=1,hash='fake')
        data['prefs'].update(checkOnStart=True,closeToTray=True,trayNoticeMinutes=2,idle=5)
        data['accounts']=[dict(uid=i+1,session='fake',name='模拟账号 '+str(i),zone='+',
            tail=str(3000+i),phoneNote='',group='常用',email='',status='cached' if i==0 else 'expired',
            muse=False,success=0,attempt=0,events=[],devices=[],photoData=None) for i in range(105)]
        vault.commit(data)


def main(portable):
    create,start=webview.create_window,webview.start
    alerts,calls,failures=[],[],[]
    def hidden(*args,**kwargs):
        nonlocal bridge
        bridge=kwargs['js_api']
        return create(*args,**dict(kwargs,hidden=True))

    async def check(manager,state,account):
        calls.append(('startup',account['uid']))
        device=dict(id=1,hash=0,current=True,created=now(),active=now(),
                    name='本机',icon='screen',muse=False)
        account.update(status='ok',success=now(),attempt=now(),devices=[device])
        return '',dict(status='ok',unread=0,top=40,checked=now()-121000)

    async def refresh(manager,settings,uid,session):
        calls.append(('tray',uid))
        return dict(status='ok',unread=2,top=42,latest=now())

    def verify():
        window=webview.windows[0]
        tray=bridge._tray
        def wait_for(expr):
            for _ in range(120):
                if window.evaluate_js(expr):
                    return
                time.sleep(.1)
            details=window.evaluate_js("""[window.trayTrace,document.querySelector('#modal')?.open,
                document.querySelector('.official')?.textContent]""")
            raise AssertionError((expr,details,calls,alerts,tray.watching()))
        try:
            from System import Action
            wait_for("!!document.querySelector('#gateForm [name=password]')")
            if portable:
                assert win32event.WaitForSingleObject(ready,5000)==win32event.WAIT_OBJECT_0
                assert upgrade.STARTUP_ENV not in os.environ
            window.evaluate_js("""document.querySelector('#gateForm [name=password]').value='test-pass';
                document.querySelector('#gateForm').requestSubmit();true""")
            wait_for("""document.querySelectorAll('.person').length===105 &&
                !!document.querySelector('.person .dot.ok') && document.querySelector('#startupBar').hidden""")
            assert calls==[('startup',1)] and not alerts
            assert tray.icon.Visible and tray.alerts and not tray.watching()
            # Accelerate only the first reminder interval. Leave the idle deadline intact.
            window.evaluate_js("""(()=>{
                const original=window.setTimeout;
                window.trayTrace=[];
                window.addEventListener('keeper-tray-hide',()=>window.trayTrace.push('hidden'));
                window.addEventListener('error',e=>window.trayTrace.push(e.message));
                window.setTimeout=function(fn,ms,...args){
                    if(ms===120000){
                        window.trayTrace.push('scheduled');
                        window.setTimeout=original;
                        return original.call(window,()=>{window.trayTrace.push('poll');fn()},10)
                    }
                    return original.call(window,fn,ms,...args)
                };
                return true
            })()""")
            form=window.native
            def hide():
                form.Opacity=0.0
                tray.open()
                form.Close()
            form.Invoke(Action(hide))
            wait_for("document.querySelector('.official')?.textContent.includes('2 条未读')")
            form.Invoke(Action(tray.open))
            assert not tray.watching() and form.Visible
            assert calls==[('startup',1),('tray',1)],calls
            assert alerts==['有新的 Telegram 官方通知，打开应用查看。'],alerts
            wait_for("document.querySelector('#people .new')?.textContent.includes('官方 2')")
            form.Invoke(Action(tray.lock))
            wait_for("!!document.querySelector('#gateForm [name=password]')")
            assert tray.locked and not tray.alerts and not tray.latest
            assert not window.evaluate_js("document.querySelectorAll('.person').length")
        except BaseException as exc:
            failures.append(exc)
        finally:
            tray.exiting=True
            window.destroy()

    bridge=None
    with TemporaryDirectory() as root,ExitStack() as stack:
        if portable:
            name=upgrade.STARTUP_PREFIX+secrets.token_hex(16)
            ready=win32event.CreateEvent(None,True,False,name)
            stack.callback(ready.Close)
            stack.enter_context(patch.dict(os.environ,{upgrade.STARTUP_ENV:name}))
        directory=Path(root)/'local-data' if portable else Path(root)
        seed(directory,portable)
        with patch.object(Manager,'background_check',check),patch.object(Manager,'fetch_tray_summary',refresh), \
             patch('keeper.service.client_for',side_effect=AssertionError), \
             patch.object(Tray,'_show_alert',lambda tray:alerts.append(tray.icon.BalloonTipText)), \
             patch.object(webview,'create_window',hidden), \
             patch.object(webview,'start',lambda callback,**kwargs:start(verify,**kwargs)):
            launch(directory,portable=portable)
        if failures:
            raise failures[0]
        assert alerts and bridge._tray.icon is None and bridge._loop.is_closed()
    print('PASS: WebView2, 105 mock accounts, tray summary, unread badge, restore, lock and exit')


if __name__=='__main__':
    main('--portable' in sys.argv)
