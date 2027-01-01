"""TG Keeper Windows development build. No listening server or external UI assets."""
import asyncio
import base64
from contextlib import closing
import ctypes
import hmac
import logging
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import webview
from keeper.vault import Vault,VaultBusy
from keeper.schedule import DailyReminder
from keeper.tray import Tray
from keeper.autostart import StartupLink
from keeper import upgrade,version
from keeper.service import Manager, Problem, errors, failure, labels,now

ROOT = Path(__file__).resolve().parent
logging.disable(logging.CRITICAL)

def data_directory(portable=False):
    if portable:
        app=upgrade.portable_root() if getattr(sys,'frozen',False) else ROOT
        return app/'local-data'
    return Path(os.environ['LOCALAPPDATA'])/'TG Keeper'

def render(token):
    def src(name):
        return (ROOT / 'src' / name).read_text(encoding='utf-8')
    shell=src('shell.html').replace('（界面预览）','').replace('添加模拟账号','添加账号')
    shell=shell.replace('__KEEPER_MARK__',base64.b64encode(src('keeper.svg').encode()).decode())
    shell=shell.replace('模拟数据','本地版').replace('锁定预览','锁定应用')
    shell=shell.replace('<div id="desk">','<div id="desk" hidden>')
    start=shell.index('<section id="locked"')
    end=shell.index('</section>',start)+len('</section>')
    shell=shell[:start]+'<section id="locked"><p>正在打开 TG Keeper…</p></section>'+shell[end:]
    # Inline document only. A new capability is generated per window.
    nonce=secrets.token_hex(16)
    # pywebview builds its callable stubs using Function(). Only our document script
    # gets a nonce. Other script sources and all remote resources stay blocked.
    shell=shell.replace("script-src 'unsafe-inline'",f"script-src 'nonce-{nonce}' 'unsafe-eval'").replace('<script>',f'<script nonce="{nonce}">')
    script='\n'.join(src(n+'.js') for n in ['art','model','devices','groups','app','order','plugins','backups','desktop'])
    return shell.replace('/*STYLE*/',src('ui.css')+src('desktop.css')).replace(
        '/*APP*/', "(()=>{const desktop=true, capability='"+token+"';\n"+script+"\n})();")

class Bridge:
    def __init__(self,vault):
        self._token=secrets.token_hex(32)
        self._manager=Manager(vault)
        self._tray=None
        self._lifecycle=threading.Lock()
        self._stopping=False
        self._loop=asyncio.new_event_loop()
        self._worker=threading.Thread(target=self._serve,name='TG Keeper worker',daemon=True)
        self._worker.start()

    def _serve(self):
        # The worker owns the loop through final task, async generator and executor cleanup.
        with asyncio.Runner(loop_factory=lambda:self._loop):
            self._loop.run_forever()

    def request(self,token,cmd,payload):
        if not isinstance(token,str) or not hmac.compare_digest(token,self._token):
            return dict(error='窗口验证失败。')
        try:
            if cmd=='startupReady':
                upgrade.signal_startup()
                return {}
            with self._lifecycle:
                if self._stopping or self._loop.is_closed():
                    return dict(error='程序正在退出。')
                future=asyncio.run_coroutine_threadsafe(self._manager.execute(cmd,payload),self._loop)
            response=future.result()
            if self._stopping:
                return dict(error='程序正在退出。')
            if cmd=='gate' and response.get('portable') and upgrade.STARTUP_ENV in os.environ:
                response['notifyReady']=True
            if self._tray and ((cmd=='finishDue' and response.get('exitDue'))
                               or (cmd=='updateInstall' and response.get('exitForInstall'))):
                from System import Action
                self._tray.window.native.BeginInvoke(Action(self._tray.quit))
            if self._tray and cmd in ('prefs','setupPassword','unlock','helloUnlock','lock'):
                try:
                    if cmd=='lock':
                        self._tray.sync(self._tray.icon is not None,True)
                    elif 'view' in response:
                        prefs=response['view']['prefs']
                        self._tray.sync(prefs['closeToTray'],False,prefs.get('trayNoticeMinutes',0),
                                        response['view']['accounts'])
                        response['view']['trayUnavailable']=False
                except Exception:
                    # Keep the authenticated window usable even if the shell is unavailable.
                    if 'view' in response:
                        response['view']['trayUnavailable']=True
            if self._tray and cmd in ('check','startupCheck','scheduledCheck','trayRefresh'):
                try:
                    self._tray.observe(response.get('updates') or response.get('view',{}).get('accounts',[]))
                except Exception:
                    pass  # A closing WinForms window cannot receive UI callbacks.
            return response
        except Problem as exc:
            return dict(error=str(exc))
        except (errors.ApiIdInvalidError, errors.ApiIdPublishedFloodError):
            return dict(error='应用凭据被拒绝，请核对 API ID 与 API Hash。')
        except errors.PhoneCodeExpiredError:
            return dict(error='登录码已过期，请重新获取登录码。')
        except (errors.PhoneCodeInvalidError,errors.PasswordHashInvalidError):
            return dict(error='授权信息不正确或已过期，请重新登录。')
        except errors.PhoneNumberInvalidError:
            return dict(error='手机号格式不正确。')
        except errors.FloodWaitError as exc:
            return dict(error=f'Telegram 限制请求频率，请至少等待 {exc.seconds} 秒。')
        except TimeoutError:
            return dict(error='本次请求已超时，请检查网络后重试。')
        except (ConnectionError,errors.RPCError) as exc:
            return dict(error=labels[failure(exc)])
        except OSError:
            return dict(error='操作失败，请检查网络和本地数据目录权限。')
        except Exception:
            return dict(error='操作未完成，请检查输入、网络及本地数据目录。')

    def _stop(self):
        async def shutdown():
            self._manager.unlocked=False
            self._manager.updates.cancel()
            self._manager.clear_transfer()
            self._manager.stop_startup()
            self._manager.stop_notices()
            self._manager.clear_clients()
            await asyncio.gather(*self._manager.closing_clients,return_exceptions=True)
            tasks=[task for task in asyncio.all_tasks() if task!=asyncio.current_task()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            await self._manager.cancel()
        with self._lifecycle:
            if self._stopping:
                done=self._shutdown
            else:
                self._stopping=True
                done=self._shutdown=asyncio.run_coroutine_threadsafe(shutdown(),self._loop)
                done.add_done_callback(lambda _:self._loop.call_soon_threadsafe(self._loop.stop))
        try:
            done.result(8)
        finally:
            if not done.done():
                done.cancel()
            self._worker.join(3)

def launch(directory,smoke=False,login_tray=False,due_check=False,portable=False,probe=False):
    try:
        vault=Vault(directory,portable=portable)
    except VaultBusy:
        if due_check:
            return  # The already running instance handles due checks on unlock.
        raise
    with closing(vault):
        if due_check and not vault.wake_due(now()):
            return
        bridge=Bridge(vault)
        try:
            _launch_window(bridge,vault,directory,smoke,login_tray,due_check,portable,probe)
        finally:
            bridge._stop()


def _launch_window(bridge,vault,directory,smoke,login_tray,due_check,portable,probe):
    bridge._manager.due_launch=due_check
    if not smoke:
        bridge._manager.wake_task=DailyReminder(portable=portable)
        if getattr(sys,'frozen',False):
            bridge._manager.updates.installer=upgrade.install
    bridge._manager.startup_link=StartupLink(Path(directory) if smoke else None,portable=portable)
    if smoke and login_tray:
        password='temporary-smoke-only'
        bridge.request(bridge._token,'setupPassword',dict(password=password,confirm=password))
        bridge.request(bridge._token,'lock',{})
    # First run always needs a visible setup screen.
    login_tray=login_tray and not bridge._manager.gate()['setup']
    webview.settings['ALLOW_FILE_URLS']=False
    results=[]
    def start_locked():
        try:
            if not window.events.loaded.wait(20):
                raise RuntimeError('Window not ready')
            bridge._tray.sync(True,True)
            if bridge._tray.icon is None:
                raise RuntimeError('Tray unavailable')
        except Exception:
            if not smoke:
                window.show()
                return
            raise

    def verify():
        import time
        def wait_for(expression):
            for _ in range(90):
                if window.evaluate_js(expression):
                    return True
                time.sleep(.12)
            return False
        try:
            if login_tray:
                start_locked()
                if (not wait_for("!!document.querySelector('#gateForm [name=password]')")
                        or window.native.Visible or not bridge._tray.locked or bridge._manager.unlocked
                        or not bridge._tray.icon.Visible):
                    raise RuntimeError('Expected locked tray startup')
                from System import Action
                window.native.Invoke(Action(lambda:setattr(window.native,'Opacity',0.0)))
                window.native.Invoke(Action(bridge._tray.open))
            elif not wait_for("!!document.querySelector('#gateForm [name=confirm]')"):
                return
            if window.evaluate_js("document.querySelector('.gate-brand').textContent.includes('便携模式')")!=portable:
                raise RuntimeError('Incorrect storage mode on lock screen')
            if probe:
                results.append(True)
                return
            window.evaluate_js("""for(const input of document.querySelectorAll('#gateForm input'))
                input.value='temporary-smoke-only';
              document.querySelector('#gateForm').requestSubmit(); true""")
            if not wait_for("!!document.querySelector('#startLocal')"):
                return
            if not bridge._manager.window_handle():
                raise RuntimeError('No owner window for Windows Hello')
            if not window.native.Icon or not window.native.Icon.Handle.ToInt64():
                raise RuntimeError('Missing Windows application icon')
            if not wait_for("document.querySelector('#logo .keeper-mark')?.naturalWidth > 0"):
                raise RuntimeError('Missing application logo')
            # Availability only, never trigger an interactive authentication request.
            status=bridge.request(bridge._token,'helloStatus',{})
            if 'status' not in status:
                raise RuntimeError('Cannot check Windows Hello availability')
            print('Windows Hello availability:',status['status'])
            window.evaluate_js("""document.querySelector('#startLocal').click();
              document.querySelector('[name=id]').value='12345';
              document.querySelector('[name=hash]').value='a'.repeat(32);
              document.querySelector('#localForm').requestSubmit(); true""")
            if not wait_for("document.querySelector('#startLocal')?.dataset.go==='add'"):
                return
            window.evaluate_js("document.querySelector('#startLocal').click();true")
            if not wait_for("!!document.querySelector('dialog[open] [data-go=qr]')"):
                return
            from System import Action
            tray=bridge._tray
            form=window.native
            if tray.icon is not None:
                raise RuntimeError('Tray must be opt-in')
            window.evaluate_js("document.querySelector('#modal [data-go=close]').click(); true")
            if not wait_for("!document.querySelector('#modal').open && !document.querySelector('#desk').inert"):
                return
            window.evaluate_js("""document.querySelector('[data-go=settings]').click();
              document.querySelector('[data-go="local:closeToTray"]').click(); true""")
            if not wait_for("""document.querySelector('[data-go="local:closeToTray"]')?.getAttribute('aria-checked')==='true'"""):
                return
            if tray.icon is None or not tray.icon.Visible:
                raise RuntimeError('Missing Windows tray icon')
            def check_hide():
                # A transparent test window exercises real FormClosing and menu handlers.
                form.Opacity=0.0
                tray.open()
                assert form.Visible
                form.Close()
                assert not form.Visible and not form.IsDisposed
                tray.lock_item.PerformClick()
            form.Invoke(Action(check_hide))
            if not wait_for("!!document.querySelector('#gateForm [name=password]')"):
                return
            if not tray.locked or tray.lock_item.Enabled or bridge._manager.unlocked:
                raise RuntimeError('Tray lock failed')
            def restore():
                tray.menu.Items[0].PerformClick()
                assert form.Visible
                form.Close()
                assert not form.Visible and not form.IsDisposed
            form.Invoke(Action(restore))
            results.append(vault.read()['app']['id']==12345 and vault.read()['prefs']['closeToTray'])
            form.Invoke(Action(lambda:tray.menu.Items[3].PerformClick()))
        finally:
            if not bridge._tray.exiting:
                bridge._tray.exiting=True
                window.destroy()
    try:
        title='TG Keeper · 便携模式' if portable else 'TG Keeper · 电报管家'
        window=webview.create_window(title,html=render(bridge._token),
             js_api=bridge,width=1140,height=790,min_size=(840,610),hidden=smoke or login_tray)
        bridge._tray=Tray(window,portable=portable)
        bridge._manager.tray_hidden=bridge._tray.watching
        def pick_folder():
            selection=window.create_file_dialog(webview.FileDialog.FOLDER,allow_multiple=False)
            return str(selection[0]) if selection else None
        bridge._manager.pick_folder=pick_folder
        def pick_transfer_file():
            selection=window.create_file_dialog(webview.FileDialog.OPEN,allow_multiple=False,
                                                file_types=('TG Keeper (*.tkm)',))
            return str(selection[0]) if selection else None
        bridge._manager.pick_transfer_file=pick_transfer_file
        bridge._manager.window_handle=lambda: int(window.native.Handle.ToInt64())
        callback=verify if smoke else start_locked if login_tray else None
        # Keep the private profile alive until WebView2 has released its handles.
        with tempfile.TemporaryDirectory(prefix='tg-keeper-web-',ignore_cleanup_errors=True) as profile:
            webview.start(callback,gui='edgechromium',debug=False,private_mode=True,
                          storage_path=profile,icon=str(ROOT/'src'/'keeper.ico'))
        if smoke and (results!=[True] or bridge._tray.icon is not None):
            raise RuntimeError('Window not ready')
    finally:
        if bridge._tray:
            bridge._tray.dispose()

def confirm_fallback():
    # Yes / No, default No. Do not persist a version choice after a startup failure.
    return ctypes.windll.user32.MessageBoxW(None,
        '便携版在显示解锁页前异常退出。是否临时打开旧版？\n\n'
        '将尝试上一版，若不可用则尝试根目录原版。不会更改启动记录或还原账号资料。'
        '如果安全软件已发出警告，请选“否”并先核对警告。',
        'TG Keeper · 启动未完成',0x00000134)==6


def main(*,portable_build=False):
    portable=portable_build or '--portable' in sys.argv
    if '--update-probe' in sys.argv:
        if (sys.argv[1:]!=['--update-probe',version.VERSION]
                or (getattr(sys,'frozen',False) and not portable_build)):
            raise SystemExit(2)
        with tempfile.TemporaryDirectory() as folder:
            launch(Path(folder)/'local-data',smoke=True,portable=True,probe=True)
    elif '--smoke' in sys.argv:
        with tempfile.TemporaryDirectory() as folder:
            launch(Path(folder)/'local-data' if portable else folder,True,
                   login_tray='--login-tray' in sys.argv,portable=portable)
        print('PASS: hidden Windows WebView2, local bridge, tray hide, lock and cleanup')
    else:
        try:
            if portable and getattr(sys,'frozen',False) and upgrade.dispatch(sys.argv,confirm_fallback):
                raise SystemExit(0)
            launch(data_directory(portable),login_tray='--login-tray' in sys.argv,
                   due_check='--due-check' in sys.argv,portable=portable)
        except Exception:
            # This process already reports local data/host errors to the user.
            upgrade.signal_startup()
            ctypes.windll.user32.MessageBoxW(None,
              '无法打开便携账号库。请关闭其他便携实例，检查程序目录下的 local-data 是否可读写、是否为独立本地目录，以及是否使用原 Windows 用户。未切换到常规账号库。' if portable else
              '无法打开 TG Keeper。请关闭其他实例，检查 WebView2、当前 Windows 用户及数据目录。如果迁移过数据，请确认磁盘已连接且盘符没有变化。请保留原数据文件和 location.dat。',
              'TG Keeper', 16)
            raise


if __name__=='__main__':
    main()
