"""Produce or check a signed local or GitHub release manifest. Never publish files."""
import argparse
import getpass
import hashlib
import json
from pathlib import Path
import sys
import warnings
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,Encoding,PrivateFormat,load_pem_private_key,
)

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from keeper import updates, version, upgrade


def inspect_package(path,portable):
    size=upgrade.plain(path).stat().st_size
    if not path.is_file() or not 0<size<=updates.MAX_PACKAGE:
        raise ValueError('发布包类型或大小无效。')
    with path.open('rb') as package:
        entry=dict(size=size,sha256=hashlib.file_digest(package,'sha256').hexdigest())
        if portable:
            entry['tree']=upgrade.archive_tree(package)
        else:
            upgrade.validate_msi(path,version.VERSION)
    return entry


def verify_release(directory):
    """Check locally without loading private keys, installing, or extracting files."""
    issues=[]
    manifest=None
    path=directory/updates.MANIFEST
    configured=updates.info()['localUpdates']
    if not configured:
        issues.append('发布公钥未配置或仓库格式无效。')
    if not path.is_file():
        issues.append('缺少签名清单 '+updates.MANIFEST+'。')
    elif configured:
        try:
            with upgrade.plain(path).open('rb') as stream:
                raw=stream.read(updates.MAX_MANIFEST+1)
            if len(raw)>updates.MAX_MANIFEST:
                raise ValueError
            signed=updates.verify_manifest(json.loads(raw))
            if signed['version']!=version.VERSION:
                raise updates.UpdateError('签名清单与当前版本不一致。')
            if not isinstance(signed['files'],dict) or not signed['files']:
                raise ValueError
            manifest=signed['files']
        except updates.UpdateError as exc:
            issues.append(str(exc))
        except (OSError,ValueError,KeyError,TypeError,RecursionError):
            issues.append('无法读取签名清单或清单格式无效。')
    found=set()
    for portable in (False,True):
        name=updates.filename(version.VERSION,portable)
        path=directory/name
        if not path.exists():
            continue
        found.add(name)
        try:
            entry=inspect_package(path,portable)
        except updates.UpdateError as exc:
            issues.append(name+' '+str(exc))
        except (OSError,ValueError,RuntimeError,zipfile.BadZipFile):
            issues.append(name+' 无法读取发布包或包格式无效。')
        else:
            if manifest is not None and manifest.get(name)!=entry:
                issues.append(name+' 与签名清单不符。')
    if not found:
        issues.append('未找到当前版本的发布包。')
    if manifest is not None and set(manifest)!=found:
        issues.append('目录中的当前版本发布包与签名清单列出的文件不一致。')
    return issues


def sign(directory,notes,key):
    if not updates.info()['localUpdates'] or not isinstance(key,Ed25519PrivateKey):
        raise ValueError('需要有效的 Ed25519 发布公钥和签名密钥，离线发布可留空仓库。')
    if key.public_key().public_bytes_raw()!=bytes.fromhex(version.PUBLIC_KEY):
        raise ValueError('签名密钥与客户端公钥不匹配。')
    if not 0<len(notes.strip())<=8000:
        raise ValueError('变更说明应为 1 至 8000 字。')
    files={}
    for portable in (False,True):
        path=directory/updates.filename(version.VERSION,portable)
        if not path.exists():
            continue
        files[path.name]=inspect_package(path,portable)
    if not files:
        raise ValueError('没有找到对应版本的发布包。')
    payload=json.dumps(dict(format='tg-keeper-release-1',repository=version.REPOSITORY,
                            version=version.VERSION,notes=notes,files=files),ensure_ascii=False)
    signature=key.sign(payload.encode('utf-8')).hex()
    document=json.dumps(dict(payload=payload,signature=signature),ensure_ascii=False).encode('utf-8')
    if len(document)>updates.MAX_MANIFEST:
        raise ValueError('发布清单过大，请精简变更说明。')
    return document


def read_password(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:
            password=getpass.getpass(prompt)
        except (getpass.GetPassWarning,EOFError) as exc:
            raise ValueError('请在支持隐藏输入的本地终端中运行。') from exc
    if not password:
        raise ValueError('密钥口令不能为空。')
    return password.encode('utf-8')


def signing_key(path,*,create=False,release=None):
    path=path.resolve(strict=not create)
    if path.is_relative_to(ROOT) or (release and path.is_relative_to(release.resolve(strict=True))):
        raise ValueError('私钥应放在项目和发布目录之外。')
    if create and path.exists():
        raise FileExistsError('私钥文件已存在，未覆盖。')
    password=read_password('签名密钥口令 ')
    if create:
        if password!=read_password('再次输入口令 '):
            raise ValueError('两次口令不一致，未创建密钥。')
        key=Ed25519PrivateKey.generate()
        data=key.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,BestAvailableEncryption(password))
        with path.open('xb') as stream:
            stream.write(data)
        return key
    key=load_pem_private_key(path.read_bytes(),password=password)
    if not isinstance(key,Ed25519PrivateKey):
        raise ValueError('需要加密的 Ed25519 私钥。')
    return key


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target',type=Path,help='发布目录，或密钥命令所用的外部 PEM 文件')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--verify',action='store_true',help='只读核对已签名的本地发布目录')
    mode.add_argument('--create-key',action='store_true',help='创建加密的 Ed25519 私钥并显示公钥')
    mode.add_argument('--show-public',action='store_true',help='读取已有加密私钥并仅显示公钥')
    parser.add_argument('notes',type=Path,nargs='?')
    parser.add_argument('private_key',type=Path,nargs='?',help='External encrypted Ed25519 PEM file')
    args=parser.parse_args()
    if args.create_key or args.show_public:
        if args.notes or args.private_key:
            parser.error('密钥命令仅需指定外部 PEM 文件。')
        try:
            key=signing_key(args.target,create=args.create_key)
        except (OSError,ValueError) as exc:
            parser.error(str(exc))
        print("PUBLIC_KEY='"+key.public_key().public_bytes_raw().hex()+"'")
        return
    directory=args.target
    if args.verify:
        if args.notes or args.private_key:
            parser.error('只读检查仅需指定发布目录。')
        if not directory.is_dir():
            parser.error('发布目录不存在。')
        issues=verify_release(directory)
        if issues:
            for issue in issues:
                print('未通过 ·',issue)
            raise SystemExit(1)
        print('通过本地签名及文件校验',version.VERSION)
        return
    if not args.notes or not args.private_key:
        parser.error('签名需要变更说明和外部加密私钥。')
    try:
        key=signing_key(args.private_key,release=directory)
        data=sign(directory,args.notes.read_text(encoding='utf-8-sig'),key)
        with (directory/updates.MANIFEST).open('xb') as output:
            output.write(data)
    except (OSError,ValueError,updates.UpdateError,zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    print('已创建签名清单',updates.MANIFEST)


if __name__=='__main__':
    main()
