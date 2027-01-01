"""Daily Windows reminder, configured explicitly by the signed-in user."""
from datetime import datetime,timedelta
from pathlib import Path
import re
import subprocess

import pythoncom
import win32api
import win32con
import win32security
from win32com.client import dynamic

from .autostart import StartupLink

SOURCE='TG Keeper · 到期检测'
INTERACTIVE=3
CREATE,UPDATE=2,4
DAILY,EXEC=2,0


def valid_time(value):
    return isinstance(value,str) and (not value or bool(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value,re.ASCII)))


class DailyReminder:
    def __init__(self,*,portable=False):
        launch=StartupLink(portable=portable)
        self.prefix='TG Keeper Portable' if portable else 'TG Keeper'
        self.exe=launch.exe
        self.workdir=launch.workdir
        self.arguments=subprocess.list2cmdline([*launch.args,'--due-check'])

    def _definition(self,service,sid,clock):
        task=service.NewTask(0)
        task.RegistrationInfo.Source=SOURCE
        task.RegistrationInfo.Description='仅在有账号到期时显示解锁提示。可在 TG Keeper 设置中关闭。'
        task.Principal.UserId=sid
        task.Principal.LogonType=INTERACTIVE
        task.Principal.RunLevel=0
        settings=task.Settings
        settings.StartWhenAvailable=True
        settings.DisallowStartIfOnBatteries=False
        settings.StopIfGoingOnBatteries=False
        settings.WakeToRun=False
        settings.MultipleInstances=2  # IgnoreNew
        settings.ExecutionTimeLimit='PT0S'
        now=datetime.now()
        hour,minute=map(int,clock.split(':'))
        start=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
        if start<=now:
            start+=timedelta(days=1)
        trigger=task.Triggers.Create(DAILY)
        trigger.StartBoundary=start.isoformat(timespec='seconds')
        trigger.DaysInterval=1
        action=task.Actions.Create(EXEC)
        action.Path=str(self.exe)
        action.Arguments=self.arguments
        action.WorkingDirectory=str(self.workdir)
        return task

    def _read(self,folder,name):
        try:
            item=folder.GetTask(name)
        except pythoncom.com_error as exc:
            if exc.hresult==-2147024894 or (exc.excepinfo and exc.excepinfo[5]==-2147024894):
                return ''
            raise
        task=item.Definition
        if (task.RegistrationInfo.Source!=SOURCE or task.Actions.Count!=1 or task.Triggers.Count!=1
                or task.Principal.LogonType!=INTERACTIVE or task.Principal.RunLevel!=0):
            return 'conflict'
        action=task.Actions.Item(1)
        trigger=task.Triggers.Item(1)
        if (action.Type!=EXEC or Path(action.Path)!=self.exe or action.Arguments!=self.arguments
                or Path(action.WorkingDirectory)!=self.workdir or trigger.Type!=DAILY or trigger.DaysInterval!=1):
            return 'conflict'
        if not item.Enabled or not trigger.Enabled:
            return 'disabled'
        clock=trigger.StartBoundary[11:16]
        return clock if clock and valid_time(clock) else 'conflict'

    def _configure(self,service,sid,clock,expected):
        folder=service.GetFolder('\\')
        name=self.prefix+' - 到期检测 - '+sid
        current=self._read(folder,name)
        if clock is None:
            return current
        if current=='conflict' or current!=expected or not valid_time(clock):
            raise ValueError('Windows 任务已变化，请重新打开定时唤起设置。')
        if current==clock:
            return current
        if clock:
            definition=self._definition(service,sid,clock)
            folder.RegisterTaskDefinition(name,definition,UPDATE if current else CREATE,sid,'',INTERACTIVE)
        else:
            folder.DeleteTask(name,0)
        if self._read(folder,name)!=clock:
            raise ValueError('未能核实 Windows 任务，请重新打开设置检查。')
        return clock

    def configure(self,clock=None,expected=None):
        pythoncom.CoInitialize()
        try:
            token=win32security.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_QUERY)
            sid=win32security.GetTokenInformation(token,win32security.TokenUser)[0]
            service=dynamic.Dispatch('Schedule.Service')
            service.Connect()
            return self._configure(service,win32security.ConvertSidToStringSid(sid),clock,expected)
        except (pythoncom.com_error,OSError) as exc:
            raise ValueError('无法访问 Windows 任务计划程序，请检查服务状态和当前用户权限。') from exc
        finally:
            pythoncom.CoUninitialize()
