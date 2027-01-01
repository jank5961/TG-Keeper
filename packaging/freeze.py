"""Build a GUI-only app from the desktop entry point and its explicit asset list."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile
from runpy import run_path

from PIL import Image
import pywintypes
import win32api

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from keeper import updates,upgrade

METADATA = run_path(str(ROOT/'keeper'/'version.py'))
VERSION = METADATA['VERSION']
OUT = ROOT / 'desktop-build' / VERSION
PORTABLE_OUT = OUT / 'portable'
ASSETS = 'shell.html keeper.svg keeper.ico ui.css desktop.css art.js model.js devices.js groups.js app.js order.js plugins.js backups.js desktop.js'


def windows_version():
    parts=updates.number(VERSION)
    if max(parts)>65535:
        raise ValueError('Windows 文件版本的每一段都必须小于 65536。')
    return (*parts,0)


def version_strings(portable):
    return dict(ProductName='TG Keeper',ProductVersion=VERSION,FileVersion=VERSION,
                OriginalFilename=upgrade.EXE,FileDescription='TG Keeper 便携版' if portable else 'TG Keeper 常规版')


def write_version_file(path,portable):
    from PyInstaller.utils.win32 import versioninfo as v
    numbers=windows_version()
    strings=[v.StringStruct(key,value) for key,value in version_strings(portable).items()]
    resource=v.VSVersionInfo(ffi=v.FixedFileInfo(filevers=numbers,prodvers=numbers),kids=[
        v.StringFileInfo([v.StringTable('080404B0',strings)]),
        v.VarFileInfo([v.VarStruct('Translation',[2052,1200])])])
    path.write_text(str(resource),encoding='utf-8')


def check_executable(path,portable):
    expected=version_strings(portable)
    major,minor,patch,build=windows_version()
    numbers=(major<<16|minor,patch<<16|build)
    try:
        fixed=win32api.GetFileVersionInfo(str(path),'\\')
        for field in ('FileVersion','ProductVersion'):
            if (fixed[field+'MS'],fixed[field+'LS'])!=numbers:
                raise ValueError('主程序版本与当前发布版本不一致。')
        for key,value in expected.items():
            actual=win32api.GetFileVersionInfo(str(path),'\\StringFileInfo\\080404B0\\'+key)
            if actual!=value:
                raise ValueError('主程序的产品信息、版本或发行类型不符。')
    except (pywintypes.error,KeyError) as exc:
        raise ValueError('无法读取主程序的 Windows 版本信息。') from exc


def icon():
    with Image.open(ROOT / 'src' / 'keeper.ico') as img:
        return img.convert('RGBA')


def program_files(app):
    paths=[]
    for folder,dirs,files in os.walk(upgrade.plain(app),onerror=upgrade.raise_walk_error):
        for name in dirs+files:
            path=upgrade.plain(Path(folder)/name)
            rel=path.relative_to(app)
            if upgrade.excluded_payload(rel.parts) or (rel.as_posix()!=upgrade.EXE and rel.parts[0]!='_internal'):
                raise ValueError('构建目录混入非程序文件，请在干净的目录重新构建。')
        for name in files:
            path=Path(folder)/name
            if not path.is_file() or (path.suffix.lower()=='.pem' and b'PRIVATE KEY-----' in path.read_bytes()):
                raise ValueError('构建目录含不允许发布的文件。')
            paths.append(path)
    return sorted(paths)


def payload_files(app,*,portable=False):
    paths=program_files(app)
    if app/upgrade.EXE not in paths or len(paths)<2:
        raise ValueError('缺少主程序或运行环境。')
    check_executable(app/upgrade.EXE,portable)
    for name in ASSETS.split():
        asset=app/'_internal'/'src'/name
        if asset not in paths or asset.read_bytes()!=(ROOT/'src'/name).read_bytes():
            raise ValueError('界面资源缺失或版本过旧，请重新构建。')
    return paths


def portable_zip(app,target):
    if target.exists():
        raise FileExistsError('已有同名便携包，未覆盖。')
    paths=payload_files(app,portable=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        temp=Path(folder)/target.name
        with zipfile.ZipFile(temp,'x',compression=zipfile.ZIP_DEFLATED) as archive:
            for path in paths:
                archive.write(path,path.relative_to(app).as_posix())
        if temp.stat().st_size>updates.MAX_PACKAGE or upgrade.archive_tree(temp)!=upgrade.installed_tree(app):
            raise ValueError('便携包尺寸超限或文件校验失败。')
        temp.rename(target)  # Windows refuses to overwrite an existing release.


def freeze(portable=False):
    target = PORTABLE_OUT if portable else OUT
    entry = ROOT / ('portable_entry.py' if portable else 'desktop.py')
    app=target/'dist'/'TG Keeper'
    archive=OUT/updates.filename(VERSION,portable)
    if archive.exists():
        raise FileExistsError('已有同名发布包，未覆盖。')
    if app.exists():
        # Check for local data before PyInstaller replaces an older distribution.
        program_files(app)
    target.mkdir(exist_ok=True,parents=True)
    ico = target / 'keeper.ico'
    shutil.copyfile(ROOT / 'src' / 'keeper.ico', ico)
    resource=target/'version-info.txt'
    write_version_file(resource,portable)
    args = [sys.executable, '-m','PyInstaller','--windowed','--onedir','--noconfirm',
            '--version-file',str(resource),
            '--noupx','--name','TG Keeper','--icon',str(ico),'--specpath',str(target),
            '--workpath',str(target/'work'),'--distpath',str(target/'dist'),
            '--hidden-import=webview.platforms.winforms','--hidden-import=webview.platforms.edgechromium',
            '--hidden-import=clr','--hidden-import=qrcode.image.pil',
            '--collect-submodules=python_socks','--collect-all=pythonnet','--collect-all=clr_loader']
    for name in ASSETS.split():
        args.extend(['--add-data',str(ROOT/'src'/name)+';src'])
    subprocess.run(args+[str(entry)], cwd=ROOT, check=True)
    if portable:
        portable_zip(app,archive)
        print('便携版文件校验通过',archive)
    else:
        payload_files(app)


def check_build(portable):
    app=(PORTABLE_OUT if portable else OUT)/'dist'/'TG Keeper'
    files=payload_files(app,portable=portable)
    with (app/upgrade.EXE).open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    print(version_strings(portable)['FileDescription'],VERSION,'已核对程序版本和界面资源，文件数',len(files))
    print('主程序 SHA-256',digest)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--portable',action='store_true',help='生成双击即启动便携模式的独立 ZIP')
    parser.add_argument('--check',action='store_true',help='只读核对当前版本的构建目录，不启动、不打包')
    args=parser.parse_args()
    if args.check:
        try:
            check_build(args.portable)
        except FileNotFoundError:
            parser.exit(1,'未找到当前版本的构建目录或资源文件。\n')
        except (OSError,ValueError,updates.UpdateError) as exc:
            parser.exit(1,f'构建检查未通过 · {exc}\n')
    else:
        freeze(args.portable)
