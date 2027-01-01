"""Windows notification area integration for the existing WebView2 host."""
import time

class Tray:
    def __init__(self,window,*,portable=False):
        self.title='TG Keeper 便携' if portable else 'TG Keeper'
        self.window=window
        self.icon=None
        self.menu=None
        self.exiting=False
        self.locked=True
        self.attached=False
        self.hidden_since=None
        self.alerts=False
        self.latest={}
        self.quiet_until=0

    def watching(self):
        return self.alerts and self.hidden_since is not None and not self.locked and not self.exiting

    def sync(self,enabled,locked,alerts=False,accounts=()):
        # The bridge runs off the WinForms UI thread. Load CLR types only after startup.
        if not enabled and self.icon is None:
            return
        from System import Action
        self.window.native.Invoke(Action(lambda:self._sync(enabled,locked,alerts,accounts)))

    def _sync(self,enabled,locked,alerts,accounts):
        import System.Windows.Forms as Forms
        form=self.window.native
        if self.exiting or form.IsDisposed:
            return
        if not enabled:
            if self.icon and not form.Visible:
                self.open()
            self.dispose()
            return
        if not self.attached:
            form.FormClosing+=self._closing
            form.FormClosed+=self._closed
            self.attached=True
        self.locked=locked
        self.alerts=bool(alerts and not locked)
        self.latest={a['id']:a['official']['top'] for a in accounts
                     if self.alerts and (a.get('official') or {}).get('top')}
        try:
            if self.icon is None:
                self.menu=Forms.ContextMenuStrip()
                show=Forms.ToolStripMenuItem('打开 '+self.title)
                show.Click+=self.open
                self.lock_item=Forms.ToolStripMenuItem('立即锁定')
                self.lock_item.Click+=self.lock
                quit_item=Forms.ToolStripMenuItem('退出程序')
                quit_item.Click+=self.quit
                for item in (show,self.lock_item,Forms.ToolStripSeparator(),quit_item):
                    self.menu.Items.Add(item)
                self.icon=Forms.NotifyIcon()
                self.icon.Icon=form.Icon
                self.icon.ContextMenuStrip=self.menu
                self.icon.DoubleClick+=self.open
                self.icon.BalloonTipClicked+=self.open
                self.icon.BalloonTipTitle=self.title
                self.icon.BalloonTipText='有新的 Telegram 官方通知，打开应用查看。'
            self.lock_item.Enabled=not locked
            self.icon.Text=self.title+' · '+('已锁定' if locked else '已解锁')
            self.icon.Visible=True
        except Exception:
            if not form.Visible:
                self.open()
            self.dispose()
            raise

    def observe(self,accounts):
        if not self.alerts or not accounts or self.exiting:
            return
        from System import Action
        # Keep only IDs, timestamps and an unread flag on the UI callback.
        summaries=[]
        for account in accounts:
            info=account.get('official') or {}
            if account.get('status')=='ok' and info.get('status')=='ok' and info.get('top'):
                summaries.append((account['id'],info['top'],info.get('latest') or 0,
                                  bool(info.get('unread') or info.get('hasNew'))))
        if summaries:
            self.window.native.BeginInvoke(Action(lambda:self._observe(summaries)))

    def _observe(self,summaries):
        if not self.alerts or self.locked or not self.icon or self.exiting:
            return
        notify=False
        for index,top,latest,unread in summaries:
            previous=self.latest.get(index)
            self.latest[index]=max(previous or 0,top)
            if self.watching() and unread and (top>previous if previous else latest>=self.hidden_since):
                notify=True
        if notify and not self.window.native.Visible and time.monotonic()>=self.quiet_until:
            self.quiet_until=time.monotonic()+30
            try:
                self._show_alert()
            except Exception:
                # A system notification failure must not affect account checks.
                pass

    def _show_alert(self):
        self.icon.ShowBalloonTip(5000)

    def _closing(self,form,event):
        from System.Windows.Forms import CloseReason
        # Never intercept Windows shutdown or an explicit exit from the menu.
        if (self.exiting or event.Cancel or event.CloseReason!=CloseReason.UserClosing
                or not self.icon or not self.icon.Visible):
            return
        event.Cancel=True
        self.hidden_since=int(time.time()*1000)
        form.Hide()
        self._signal('hide')

    def _signal(self,name):
        # Never wait for JavaScript on the UI thread.
        self.window.native.browser.webview.ExecuteScriptAsync(
            "window.dispatchEvent(new Event('keeper-tray-"+name+"'))")

    def open(self,*_):
        from System.Windows.Forms import FormWindowState
        form=self.window.native
        was_hidden=self.hidden_since is not None
        self.hidden_since=None
        form.Show()
        if form.WindowState==FormWindowState.Minimized:
            form.WindowState=FormWindowState.Normal
        form.Activate()
        if was_hidden:
            self._signal('show')

    def lock(self,*_):
        if not self.locked:
            self._signal('lock')

    def quit(self,*_):
        self.exiting=True
        self.window.native.Close()

    def _closed(self,*_):
        self.exiting=True
        self.dispose()

    def dispose(self):
        self.alerts=False
        self.latest.clear()
        self.hidden_since=None
        if self.icon is not None:
            self.icon.Visible=False
            self.icon.Dispose()
            self.icon=None
        if self.menu is not None:
            self.menu.Dispose()
            self.menu=None
            self.lock_item=None
