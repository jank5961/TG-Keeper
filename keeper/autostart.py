"""Manage the user's opt-in Windows Startup shortcut for this copy of TG Keeper."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

import pythoncom
from win32com.shell import shell, shellcon


MODES={'window':'--login-window','tray':'--login-tray'}
DESCRIPTION='TG Keeper · Windows 登录时启动'


class StartupLink:
    def __init__(self,folder=None,*,portable=False):
        self.folder=folder
        self.filename='TG Keeper Portable.lnk' if portable else 'TG Keeper.lnk'
        self.root=Path(__file__).resolve().parents[1]
        self.exe=Path(sys.executable)
        self.workdir=self.exe.parent
        self.args=[]
        self.frozen=getattr(sys,'frozen',False)
        if not self.frozen:
            self.exe=self.exe.with_name('pythonw.exe')
            self.workdir=self.root
            self.args=['-E','-s',str(self.root/'desktop.py')]
        if portable:
            if self.frozen:
                from .upgrade import portable_root, EXE
                self.workdir=portable_root()
                self.exe=self.workdir/EXE
            self.args.append('--portable')

    def _args(self,mode):
        return subprocess.list2cmdline([*self.args,MODES[mode]])

    @staticmethod
    def _link():
        return pythoncom.CoCreateInstance(shell.CLSID_ShellLink,None,
                                         pythoncom.CLSCTX_INPROC_SERVER,shell.IID_IShellLink)

    def _read(self,path):
        try:
            info=path.lstat()
        except FileNotFoundError:
            return 'off'
        if not stat.S_ISREG(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return 'conflict'
        link=self._link()
        try:
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
            if (link.GetDescription()!=DESCRIPTION or Path(link.GetPath(shell.SLGP_RAWPATH)[0])!=self.exe
                    or Path(link.GetWorkingDirectory())!=self.workdir):
                return 'conflict'
            for mode in MODES:
                if link.GetArguments()==self._args(mode):
                    return mode
        except pythoncom.com_error:
            pass
        return 'conflict'

    def _save(self,path,mode,expected):
        if not self.exe.is_file() or (not self.frozen and not (self.root/'desktop.py').is_file()):
            raise ValueError('没有找到完整的启动程序，请检查软件目录。')
        link=self._link()
        link.SetPath(str(self.exe))
        link.SetArguments(self._args(mode))
        link.SetDescription(DESCRIPTION)
        link.SetWorkingDirectory(str(self.workdir))
        link.SetIconLocation(str(self.exe) if self.frozen else str(self.root/'src'/'keeper.ico'),0)
        # Stage and verify before replacing an existing shortcut.
        fd,name=tempfile.mkstemp(dir=path.parent,suffix='.tmp',prefix='tgkeeper-')
        os.close(fd)
        staged=Path(name)
        try:
            link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(staged),True)
            if self._read(staged)!=mode:
                raise ValueError('启动快捷方式校验失败，已保留原设置。')
            if self._read(path)!=expected:
                raise ValueError('启动项已变化，请重新打开设置。')
            if expected=='off':
                staged.rename(path)  # On Windows this refuses to overwrite an existing file.
            else:
                staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)

    def configure(self,mode=None,expected=None):
        pythoncom.CoInitialize()
        try:
            folder=self.folder or Path(shell.SHGetFolderPath(0,shellcon.CSIDL_STARTUP,0,0))
            if not folder.is_absolute() or not folder.is_dir():
                raise ValueError('无法访问当前用户的 Windows 启动目录。')
            path=folder/self.filename
            current=self._read(path)
            if mode is not None:
                if mode not in ('off',*MODES) or current=='conflict' or current!=expected:
                    raise ValueError('启动项已变化或由其他程序创建，请重新打开设置。')
                if current!=mode:
                    if mode=='off':
                        path.unlink()
                    else:
                        self._save(path,mode,current)
                    current=self._read(path)
                    if current!=mode:
                        raise ValueError('未能确认启动项状态，请重新打开设置检查。')
            return dict(mode=current,path=str(path))
        except (pythoncom.com_error,OSError) as exc:
            raise ValueError('无法访问 Windows 启动项，请检查当前用户的启动目录和权限。') from exc
        finally:
            pythoncom.CoUninitialize()
