"""Same-machine relocation of an encrypted vault, with a fixed per-user locator."""
from pathlib import Path
import ctypes
import hashlib
import json
import os
import secrets
import stat

from . import backups
from .vault import acquire, atomic_write, encode, protect

POINTER='location.dat'
MARKER='storage.id'
CHILD='TG Keeper 数据'


def regular(path):
    info=path.lstat()
    return stat.S_ISREG(info.st_mode) and not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def local_folder(path):
    if not path.is_absolute() or path.drive.startswith('\\\\'):
        raise ValueError('请选择本机磁盘上的文件夹。')
    resolved=path.resolve(strict=True)
    if (not resolved.is_dir() or resolved.drive.startswith('\\\\')
            or ctypes.windll.kernel32.GetDriveTypeW(resolved.anchor) not in (2,3)):
        raise ValueError('无法使用该目录。')
    return resolved


def portable_home(home):
    # A portable library must never follow a normal installation's relocation.
    local_folder(home)
    for name in ('','accounts.vault','keeper.lock','资料备份',POINTER,MARKER):
        path=home/name
        try:
            info=path.lstat()
        except FileNotFoundError:
            continue
        if (name in (POINTER,MARKER) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (stat.S_ISREG(info.st_mode) and info.st_nlink>1)):
            raise OSError('Portable storage must be independent')
    return home


def locate(home,*,portable=False):
    if portable:
        return portable_home(home)
    pointer=home/POINTER
    try:
        raw=pointer.read_bytes()
    except FileNotFoundError:
        return home
    info=json.loads(protect(raw,decrypt=True))
    active=local_folder(Path(info['path']))
    if (info.get('version')!=1 or active.name!=CHILD or active!=Path(info['path'])
            or not regular(active/MARKER) or (active/MARKER).read_text('ascii')!=info['id']
            or not regular(active/'accounts.vault')):
        raise ValueError('Data directory unavailable')
    return active


def files(vault):
    if not regular(vault.path):
        raise ValueError('当前账号库不可用。')
    pairs=[(vault.path,Path('accounts.vault'))]
    source=vault.path.parent/'资料备份'
    if not vault.data.get('backupDir') and source.exists():
        if not source.is_dir() or source.resolve(strict=True)!=source:
            raise ValueError('默认备份目录异常，请先检查。')
        for file in sorted(source.iterdir()):
            if backups.NAME.fullmatch(file.name):
                if not regular(file):
                    raise ValueError('发现无效的备份文件，请先检查。')
                pairs.append((file,Path(source.name)/file.name))
    return pairs


def preview(vault,parent):
    if vault.portable:
        raise ValueError('便携模式的账号库固定在程序目录下。')
    vault.check_source()
    parent=local_folder(Path(parent))
    dest=parent/CHILD
    source=vault.path.parent
    if dest==source or dest.is_relative_to(source) or dest.is_relative_to(vault.home):
        raise ValueError('请选择当前数据目录以外的文件夹。')
    if os.path.lexists(dest):
        raise ValueError('目标下已有同名数据目录，请选择其他位置，不会覆盖旧文件。')
    pairs=files(vault)
    return dict(path=str(dest),backups=len(pairs)-1,customBackup=bool(vault.data.get('backupDir')),
                size=sum(p.stat().st_size for p,_ in pairs))


def relocate(vault,plan,remove_original):
    if vault.lock.closed or vault.sealed:
        raise ValueError('请先解锁账号库。')
    dest=Path(plan['path'])
    current=preview(vault,dest.parent)
    if any(current[k]!=plan[k] for k in ('path','backups','customBackup')):
        raise ValueError('迁移范围发生变化，请重新选择目录。')
    pairs=files(vault)
    identity=secrets.token_hex(16)
    pointer=protect(encode(dict(version=1,path=str(dest),id=identity)))
    if json.loads(protect(pointer,decrypt=True))['id']!=identity:
        raise ValueError('无法验证新目录。')
    created=[]
    handle=None
    dest.mkdir()
    try:
        handle=acquire(dest)
        created.append(dest/'keeper.lock')
        if len(pairs)>1:
            (dest/'资料备份').mkdir()
        for source,relative in pairs:
            blob=source.read_bytes()
            if source==vault.path and hashlib.sha256(blob).digest()!=vault.fingerprint:
                raise OSError('Source file changed')
            destination=dest/relative
            with destination.open('xb') as f:
                created.append(destination)
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            if destination.read_bytes()!=blob:
                raise OSError('File verification failed')
        with (dest/MARKER).open('x',encoding='ascii') as f:
            created.append(dest/MARKER)
            f.write(identity)
            f.flush()
            os.fsync(f.fileno())
        if (dest/MARKER).read_text('ascii')!=identity:
            raise OSError('Invalid marker')
        # Publish only after the complete copy is present and locked.
        vault.check_source()
        atomic_write(vault.home/POINTER,pointer)
    except Exception:
        if handle:
            handle.close()
        for path in reversed(created):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        for path in (dest/'资料备份',dest):
            try:
                path.rmdir()
            except OSError:
                pass
        raise
    old_lock=vault.extra_lock
    vault.path=dest/'accounts.vault'
    vault.extra_lock=handle
    remaining=0
    if remove_original:
        for source,relative in pairs:
            try:
                if regular(source) and source.read_bytes()==(dest/relative).read_bytes():
                    source.unlink()
                else:
                    remaining+=1
            except OSError:
                remaining+=1
    if old_lock:
        old_lock.close()
    return remaining
