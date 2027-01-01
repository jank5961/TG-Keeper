"""Install only a verified release selected in this session. Never move user data."""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

import pywintypes
import win32con
import win32event

from . import updates, version
from .updates import UpdateError

EXE='TG Keeper.exe'
VERSIONS='keeper-versions'
SLOT=r'build-[a-z0-9_]{8,32}'
MAX_EXPANDED=1536*1024*1024
UPGRADE_CODE=version.UPGRADE_CODE
STARTUP_ENV='TG_KEEPER_STARTUP_EVENT'
STARTUP_PREFIX='Local\\TGKeeperReady-'
STARTUP_TIMEOUT=20


def portable_root():
    app=Path(sys.executable).resolve().parent
    if app.parent.name==VERSIONS and re.fullmatch(SLOT,app.name):
        return app.parent.parent
    return app


def plain(path):
    if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise UpdateError('更新目录包含链接，请检查程序位置。')
    return path


def tree_digest(files):
    raw=json.dumps(files,sort_keys=True,separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()


def excluded_payload(parts):
    """Keep runtime data and local development files out of both release formats."""
    names=[part.casefold() for part in parts]
    name=names[-1]
    return (any(part in ('local-data',VERSIONS,'资料备份') for part in names)
            or name in ('keeper.lock','location.dat','storage.id')
            or name.startswith(('accounts.vault','.env'))
            or '.session-' in name
            or name.endswith(('.vault','.session','.tkp','.tkm','.key','.part','.cmd',
                              '.log','.tmp','.db','.sqlite','.env','.pfx','.p12')))


def archive_tree(source,destination=None,stop=None):
    """Use identical file rules when publishing and extracting a portable ZIP."""
    files={}
    seen=set()
    total=0
    with zipfile.ZipFile(source) as archive:
        for entry in archive.infolist():
            if stop and stop.is_set():
                raise UpdateError('已取消更新。')
            name=entry.orig_filename
            parts=name.removesuffix('/').split('/')
            if (not parts or any(not part or part in ('.','..') or part.endswith(('.', ' '))
                    or re.search(r'[<>:"\\|?*\x00-\x1f]',part) or PureWindowsPath(part).is_reserved()
                    for part in parts) or stat.S_ISLNK(entry.external_attr>>16)
                    or (name!=EXE and not name.startswith('_internal/')) or excluded_payload(parts)
                    or name.casefold() in seen or len(seen)>=20000):
                raise UpdateError('便携包内的文件路径不符合要求。')
            seen.add(name.casefold())
            if entry.is_dir():
                continue
            total+=entry.file_size
            if total>MAX_EXPANDED:
                raise UpdateError('便携包解压后过大。')
            with archive.open(entry) as stream:
                if destination is None:
                    files[name]=hashlib.file_digest(stream,'sha256').hexdigest()
                else:
                    path=destination.joinpath(*parts)
                    path.parent.mkdir(parents=True,exist_ok=True)
                    with path.open('xb') as output:
                        shutil.copyfileobj(stream,output,1024*1024)
                    files[name]=None
    if EXE not in files or not any(k.startswith('_internal/') for k in files):
        raise UpdateError('便携更新包缺少主程序或运行环境。')
    if destination is None:
        return tree_digest(files)


def installed_tree(folder):
    files={}
    size=0
    for parent,dirs,names in os.walk(plain(folder),onerror=raise_walk_error):
        for child in dirs:
            plain(Path(parent)/child)
        for child in names:
            path=plain(Path(parent)/child)
            size+=path.stat().st_size
            if size>MAX_EXPANDED or len(files)>=20000 or not path.is_file():
                raise UpdateError('程序目录异常。')
            with path.open('rb') as stream:
                files[path.relative_to(folder).as_posix()]=hashlib.file_digest(stream,'sha256').hexdigest()
    return tree_digest(files)


def raise_walk_error(exc):
    raise exc


def verify_slot(base,slot):
    if not re.fullmatch(SLOT,slot['folder']):
        raise UpdateError('无效的版本目录。')
    manifest=updates.verify_manifest(slot['signed'])
    latest=manifest['version']
    name=updates.filename(latest,True)
    folder=plain(base)/slot['folder']
    if (updates.number(latest)<=updates.number(version.VERSION)
            or manifest['files'][name]['tree']!=installed_tree(folder)):
        raise UpdateError('便携程序校验失败。')
    return folder/EXE


def read_record(base):
    path=plain(base)/'active.json'
    try:
        with plain(path).open('rb') as stream:
            raw=stream.read(4*updates.MAX_MANIFEST+1)
    except FileNotFoundError:
        return None
    if len(raw)>4*updates.MAX_MANIFEST:
        raise UpdateError('版本记录过大。')
    return raw


def parse_slots(raw):
    if raw is None:
        raise UpdateError('找不到版本记录。')
    slots=json.loads(raw)
    if not isinstance(slots,list) or not 1<=len(slots)<=2:
        raise UpdateError('版本记录异常。')
    return slots


def read_slots(base):
    return parse_slots(read_record(base))


def child_options(exe):
    return dict(cwd=exe.parent,env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'))


def signal_startup():
    """Release the original launcher once this process owns the UI."""
    name=os.environ.pop(STARTUP_ENV,'')
    if not name.startswith(STARTUP_PREFIX) or not re.fullmatch('[a-f0-9]{32}',name[len(STARTUP_PREFIX):]):
        return
    try:
        event=win32event.OpenEvent(win32con.EVENT_MODIFY_STATE,False,name)
        try:
            win32event.SetEvent(event)
        finally:
            event.Close()
    except pywintypes.error:
        pass  # The launcher may already have timed out.


def wait_for_startup(process,event):
    """Retry only after a confirmed abnormal exit before the sign-in UI appeared."""
    deadline=time.monotonic()+STARTUP_TIMEOUT
    while time.monotonic()<deadline:
        if win32event.WaitForSingleObject(event,100)==win32event.WAIT_OBJECT_0:
            return True
        code=process.poll()
        if code is not None:
            return code==0 or win32event.WaitForSingleObject(event,0)==win32event.WAIT_OBJECT_0
    return True  # Never compete with a slow or unresponsive instance.


def launch_slot(exe,flags,watch):
    command=[str(exe),'--portable',*flags]
    options=child_options(exe)
    if not watch:
        subprocess.Popen(command,**options)
        return True
    name=STARTUP_PREFIX+secrets.token_hex(16)
    try:
        event=win32event.CreateEvent(None,True,False,name)
    except pywintypes.error:
        subprocess.Popen(command,**options)
        return True
    try:
        options['env'][STARTUP_ENV]=name
        process=subprocess.Popen(command,**options)
        try:
            return wait_for_startup(process,event)
        except (OSError,pywintypes.error):
            return True  # A monitoring failure is not evidence of a failed launch.
    finally:
        event.Close()


def dispatch(argv,confirm_fallback=None):
    """The original portable executable remains the stable entry point."""
    root=portable_root()
    base=root/VERSIONS
    if (root!=Path(sys.executable).resolve().parent or not updates.info()['localUpdates']
            or not (base/'active.json').exists()):
        return False
    flags=[key for key in ('--due-check','--login-tray','--login-window') if key in argv]
    invalid=(OSError,ValueError,KeyError,TypeError,RecursionError,UpdateError)
    try:
        slots=read_slots(base)
    except invalid:
        slots=[]
    if '--previous-version' in argv:
        slots=slots[1:]
    for slot in slots:
        try:
            exe=verify_slot(base,slot)
            started=launch_slot(exe,flags,not flags and confirm_fallback is not None)
        except invalid:
            continue
        if started or not confirm_fallback():
            return True
    return False


def replace_record(base,data,stop,expected):
    def check_current():
        if read_record(base)!=expected:
            raise UpdateError('启动记录已改变，未覆盖现有记录。请重启后再试。')
        if stop.is_set():
            raise UpdateError('已取消更新。')

    plain(base)
    if data is None:
        # First update from the original executable had no active record.
        check_current()
        (base/'active.json').unlink()
        return
    if len(data)>4*updates.MAX_MANIFEST:
        raise UpdateError('版本记录过大。')
    temp=tempfile.NamedTemporaryFile(dir=base,delete=False)
    path=Path(temp.name)
    try:
        with temp as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        check_current()
        os.replace(path,base/'active.json')
    finally:
        path.unlink(missing_ok=True)


def publish_slot(base,slots,stop,expected):
    data=json.dumps(slots,ensure_ascii=False).encode('utf-8')
    replace_record(base,data,stop,expected)
    return data


def stage_portable(source,plan,stop):
    root=portable_root()
    base=root/VERSIONS
    base.mkdir(exist_ok=True)
    plain(base)
    running=Path(sys.executable).resolve().parent
    original=read_record(base)
    previous=[]
    if running!=root:
        previous=[item for item in parse_slots(original) if item['folder']==running.name]
        if len(previous)!=1:
            raise UpdateError('当前版本记录已改变，请重启后再试。')
    folder=Path(tempfile.mkdtemp(prefix='build-',dir=base))
    activated=False
    try:
        slot=dict(folder=folder.name,signed=plan['signed'])
        archive_tree(source,folder,stop)
        exe=verify_slot(base,slot)
        if stop.is_set():
            raise UpdateError('已取消更新。')
        result=subprocess.run([str(exe),'--update-probe',plan['version']],timeout=45,**child_options(exe))
        if result.returncode:
            raise UpdateError('新版启动自检未通过，已保留当前版本。')
        staged=publish_slot(base,[slot,*previous],stop,original)
        activated=True
        return updates.StagedUpdate(plan['version'],
            lambda cancel:replace_record(base,original,cancel,staged))
    finally:
        if not activated:
            shutil.rmtree(folder,ignore_errors=True)


def validate_msi(path,latest):
    import _msi
    def pairs(table,key,value):
        view=db.OpenView(f'SELECT {key}, {value} FROM {table}')
        view.Execute(None)
        result={}
        while row:=view.Fetch():
            result[row.GetString(1)]=row.GetString(2)
        return result
    try:
        db=_msi.OpenDatabase(str(path),0)
        try:
            props=pairs('Property','Property','Value')
            seq=pairs('InstallExecuteSequence','Action','Sequence')
            conditions=pairs('LaunchCondition','`Condition`','Description')
        finally:
            db.Close()
    except (_msi.MSIError,OSError) as exc:
        raise UpdateError('无法读取 MSI 安装信息或回退配置。') from exc
    problems=[]
    if props.get('ProductName')!='TG Keeper' or props.get('UpgradeCode','').strip('{}').lower()!=UPGRADE_CODE:
        problems.append('产品名称或升级标识不符')
    if props.get('ProductVersion')!=latest:
        problems.append('安装包版本不符')
    if 'ALLUSERS' in props:
        problems.append('安装范围必须为当前用户')
    if 'Installed OR NOT RollbackDisabled' not in conditions:
        problems.append('缺少禁用回退时的安装限制')
    try:
        check,begin,remove,finish=(int(seq[action]) for action in
            ('LaunchConditions','InstallInitialize','RemoveExistingProducts','InstallFinalize'))
    except (KeyError,ValueError,TypeError):
        problems.append('安装执行顺序缺失或无效')
    else:
        if not 0<check<begin:
            problems.append('安装条件未在事务开始前检查')
        if not begin<remove<finish:
            problems.append('移除旧版的操作不在回退事务内')
    if problems:
        raise UpdateError('，'.join(problems)+'。')


def local_folder(folder):
    import win32file
    directory=Path(folder)
    if (not directory.is_absolute() or not re.fullmatch('[A-Za-z]:',directory.drive)
            or '..' in directory.parts or win32file.GetDriveType(directory.anchor) not in
            (win32file.DRIVE_FIXED,win32file.DRIVE_REMOVABLE,win32file.DRIVE_RAMDISK)):
        raise UpdateError('请选择本机磁盘或移动存储中的更新目录。')
    for parent in reversed(directory.parents):
        plain(parent)
    return plain(directory)


def check_local(folder,portable,stop):
    """Read only the signed manifest and the package for this edition."""
    directory=local_folder(folder)
    try:
        with plain(directory/updates.MANIFEST).open('rb') as stream:
            raw=stream.read(updates.MAX_MANIFEST+1)
    except FileNotFoundError as exc:
        raise UpdateError('目录中缺少签名清单 '+updates.MANIFEST+'。') from exc
    if len(raw)>updates.MAX_MANIFEST:
        raise UpdateError('签名清单过大。')
    signed=json.loads(raw)
    result,entry=updates.release_offer(signed,portable)
    if not entry:
        return result,None
    path=directory/result['name']
    try:
        if not plain(path).is_file() or path.stat().st_size!=entry['size']:
            raise UpdateError('本地更新包大小不符。')
    except FileNotFoundError as exc:
        raise UpdateError('目录中缺少 '+path.name+'。') from exc
    with path.open('rb') as stream:
        digest=hashlib.sha256()
        while chunk:=stream.read(1024*1024):
            if stop.is_set():
                raise UpdateError('已取消更新。')
            digest.update(chunk)
        if digest.hexdigest()!=entry['sha256']:
            raise UpdateError('本地更新包与签名清单不符。')
        if portable:
            try:
                if archive_tree(stream,stop=stop)!=entry['tree']:
                    raise UpdateError('便携包文件与签名清单不符。')
            except (zipfile.BadZipFile,RuntimeError) as exc:
                raise UpdateError('无法读取便携更新包。') from exc
        else:
            validate_msi(path,result['version'])
    return result,dict(path=path,version=result['version'],signed=signed,local=True)


def install(plan,portable,stop):
    """All installation parameters except confirmation come from the signed offer."""
    if not getattr(sys,'frozen',False) or not updates.info()['localUpdates']:
        raise UpdateError('开发环境不支持直接安装。')
    manifest=updates.verify_manifest(plan['signed'])
    latest=manifest['version']
    name=updates.filename(latest,portable)
    entry=manifest['files'][name]
    path=plan['path']
    if plan.get('local'):
        local_folder(path.parent)
    if (latest!=plan['version'] or updates.number(latest)<=updates.number(version.VERSION)
            or path.name!=name or not plain(path).is_file() or path.stat().st_size!=entry['size']):
        raise UpdateError('更新包已改变，请重新检查版本。')
    import win32file, msvcrt
    # Deny writes and deletion while verifying and handing the file to the installer.
    handle=win32file.CreateFile(str(path),win32file.GENERIC_READ,win32file.FILE_SHARE_READ,
                                None,win32file.OPEN_EXISTING,0,None)
    with os.fdopen(msvcrt.open_osfhandle(handle.Detach(),os.O_RDONLY|os.O_BINARY),'rb') as stream:
        if hashlib.file_digest(stream,'sha256').hexdigest()!=entry['sha256']:
            raise UpdateError('更新包校验失败，请重新下载。')
        if stop.is_set():
            raise UpdateError('已取消更新。')
        if portable:
            try:
                return stage_portable(stream,plan,stop)
            except (zipfile.BadZipFile,subprocess.TimeoutExpired,RuntimeError) as exc:
                raise UpdateError('便携包解压或自检失败，当前版本已保留。') from exc
        validate_msi(path,latest)
        import win32api
        system=Path(win32api.GetSystemDirectory())
        if stop.is_set():
            raise UpdateError('已取消更新。')
        subprocess.Popen([str(system/'msiexec.exe'),'/i',str(path),'/norestart',
                          'INSTALLFOLDER='+str(Path(sys.executable).resolve().parent)],cwd=system)
        return dict(exitForInstall=True)
