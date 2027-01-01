"""Manual release checks and user-confirmed update handoff."""
import asyncio
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import version

MANIFEST='tg-keeper-release.json'
RELEASE_LIST='?per_page=20'
MAX_PACKAGE=512*1024*1024
MAX_MANIFEST=64*1024
HOSTS={'api.github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}


class UpdateError(Exception):
    pass


def info():
    repo=version.REPOSITORY
    valid_repo=repo=='' or re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*',repo)
    trusted=bool(valid_repo and re.fullmatch('[0-9a-fA-F]{64}',version.PUBLIC_KEY))
    return dict(version=version.VERSION,notes=version.NOTES,
                repository=repo if valid_repo and (trusted or not version.PUBLIC_KEY) else '',
                localUpdates=trusted,prerelease=version.PRERELEASE)


def number(value):
    if not isinstance(value,str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}',value):
        raise ValueError('Invalid version')
    return tuple(map(int,value.split('.')))


def filename(value,portable):
    number(value)
    return f'TG-Keeper-{value}-x64'+('-portable.zip' if portable else '.msi')


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        target=urlsplit(newurl)
        if target.scheme!='https' or target.netloc not in HOSTS:
            raise UpdateError('更新地址异常，已停止访问。')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


@contextmanager
def response(endpoint):
    url='https://api.github.com/repos/'+version.REPOSITORY+'/releases'
    url+=endpoint if endpoint==RELEASE_LIST else '/'+endpoint
    mime='application/octet-stream' if endpoint.startswith('assets/') else 'application/vnd.github+json'
    request=Request(url,headers={'Accept':mime,'User-Agent':'TG-Keeper/'+version.VERSION})
    try:
        stream=build_opener(GitHubRedirect()).open(request,timeout=10)
    except HTTPError as exc:
        exc.close()
        message={404:'未找到公开版本或发布文件。',403:'GitHub 暂时拒绝访问，请稍后重试。',
                 429:'检查过于频繁，请稍后重试。'}.get(exc.code,'GitHub 暂时不可用。')
        raise UpdateError(message) from exc
    with stream:
        if stream.status!=200:
            raise UpdateError('GitHub 返回了不完整的响应。')
        yield stream


def chunks(endpoint,limit,stop):
    if stop.is_set():
        raise UpdateError('已取消更新。')
    deadline=time.monotonic()+(300 if limit>1024*1024 else 30)
    with response(endpoint) as stream:
        while True:
            if stop.is_set():
                raise UpdateError('已取消更新。')
            if time.monotonic()>deadline:
                raise UpdateError('下载超时，请重试。')
            block=stream.read1(min(128*1024,limit+1))
            if not block:
                return
            limit-=len(block)
            if limit<0:
                raise UpdateError('发布文件超出预期大小，已停止下载。')
            yield block


def asset(release,name):
    matches=[item for item in release['assets'] if item['name']==name]
    if len(matches)!=1 or matches[0]['state']!='uploaded':
        raise UpdateError('发布文件不完整，请稍后再试。')
    item=matches[0]
    if type(item['id']) is not int or item['id']<=0:
        raise ValueError('Invalid release asset')
    return 'assets/'+str(item['id'])


def verify_manifest(signed):
    try:
        key=Ed25519PublicKey.from_public_bytes(bytes.fromhex(version.PUBLIC_KEY))
        key.verify(bytes.fromhex(signed['signature']),signed['payload'].encode('utf-8'))
    except (InvalidSignature,KeyError,ValueError,TypeError,AttributeError) as exc:
        raise UpdateError('发布签名验证失败，已停止更新。') from exc
    manifest=json.loads(signed['payload'])
    if (manifest['format']!='tg-keeper-release-1' or manifest['repository']!=version.REPOSITORY
            or type(manifest.get('prerelease',False)) is not bool
            or not isinstance(manifest['notes'],str)
            or not 0<len(manifest['notes'].strip())<=8000):
        raise UpdateError('发布信息与签名内容不一致。')
    number(manifest['version'])
    return manifest


def release_offer(signed,portable):
    manifest=verify_manifest(signed)
    prerelease=manifest.get('prerelease',False)
    if prerelease and not version.PRERELEASE:
        raise UpdateError('正式版仅接受正式发布的更新。')
    latest=manifest['version']
    newer=number(latest)>number(version.VERSION)
    result=dict(version=latest,newer=newer,notes=manifest['notes'],prerelease=prerelease)
    if not newer:
        return result,None
    name=filename(latest,portable)
    if name not in manifest['files']:
        raise UpdateError('新版本暂未提供当前模式的更新包。')
    entry=manifest['files'][name]
    size=entry['size']
    if (type(size) is not int or not 0<size<=MAX_PACKAGE
            or not re.fullmatch('[0-9a-f]{64}',entry['sha256'])
            or (portable and not re.fullmatch('[0-9a-f]{64}',entry['tree']))):
        raise ValueError('Invalid package metadata')
    result.update(name=name,size=size)
    return result,entry


def latest_public_release(stop):
    """Choose a candidate by version. Only a signed manifest can authorize a download."""
    releases=json.loads(b''.join(chunks(RELEASE_LIST,2*1024*1024,stop)))
    if not isinstance(releases,list):
        raise ValueError('Invalid release list')
    candidates=[]
    for item in releases:
        if (not isinstance(item,dict) or item.get('draft') is not False
                or type(item.get('prerelease')) is not bool):
            continue
        tag=item.get('tag_name')
        if not isinstance(tag,str) or not tag.startswith('v'):
            continue
        try:
            parts=number(tag[1:])
        except ValueError:
            continue
        candidates.append((parts,not item['prerelease'],item))
    if not candidates:
        raise UpdateError('暂未找到可比较的公开版本，请查看 GitHub 发布页。')
    return max(candidates,key=lambda candidate:candidate[:2])[2]


def check(portable,stop):
    config=info()
    if not config['repository']:
        raise UpdateError('发布仓库或签名配置不可用。')
    if not config['localUpdates'] or config['prerelease']:
        release=latest_public_release(stop)
        if not config['localUpdates']:
            latest=release['tag_name'][1:]
            return dict(version=latest,newer=number(latest)>number(version.VERSION),
                        prerelease=release['prerelease'],previewOnly=True),None
    else:
        release=json.loads(b''.join(chunks('latest',1024*1024,stop)))
        if release['draft'] is not False or release['prerelease'] is not False:
            raise UpdateError('仅支持正式发布的版本。')
    signed=json.loads(b''.join(chunks(asset(release,MANIFEST),MAX_MANIFEST,stop)))
    result,entry=release_offer(signed,portable)
    if release['tag_name']!='v'+result['version'] or release['prerelease'] is not result['prerelease']:
        raise UpdateError('版本标签或发布类型与签名内容不一致。')
    if not entry:
        return result,None
    result['token']=secrets.token_hex(16)
    return result,dict(result,endpoint=asset(release,result['name']),digest=entry['sha256'],signed=signed)


def download(plan,folder,stop):
    directory=Path(folder).resolve(strict=True)
    target=directory/plan['name']
    if os.path.lexists(target):
        raise UpdateError('目录中已有同名文件，请选择其他目录。')
    stream=tempfile.NamedTemporaryFile(dir=directory,suffix='.part',delete=False)
    temp=Path(stream.name)
    try:
        with stream as output:
            for block in chunks(plan['endpoint'],plan['size'],stop):
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
            size=output.tell()
            output.seek(0)
            digest=hashlib.file_digest(output,'sha256')
        if size!=plan['size'] or digest.hexdigest()!=plan['digest']:
            raise UpdateError('更新包不完整或校验失败，已丢弃下载内容。')
        if stop.is_set():
            raise UpdateError('已取消更新。')
        temp.rename(target)  # Windows refuses to replace an existing file.
        return dict(path=str(target))
    finally:
        temp.unlink(missing_ok=True)


@dataclass(frozen=True)
class StagedUpdate:
    version:str
    undo:Callable[[threading.Event],None]


class UpdateSession:
    def __init__(self,portable):
        self.portable=portable
        self.plan=None
        self.public_version=None
        self.stop=None
        self.downloaded=None
        self.installer=None
        self.staged=None
        self.undo_token=None
        self.probe_done=False
        self.probe_stop=None

    def stop_probe(self):
        if self.probe_stop:
            self.probe_stop.set()

    async def startup_check(self):
        """A notification never authorizes a download or replaces a manual offer."""
        config=info()
        if (self.probe_done or self.stop or self.staged or self.plan or self.downloaded
                or not config['repository'] or not config['localUpdates']):
            return {}
        self.probe_done=True
        self.probe_stop=stop=threading.Event()
        try:
            result,plan=await asyncio.to_thread(check,self.portable,stop)
            if not stop.is_set() and plan and result['newer']:
                return dict(available=result['version'],prerelease=result['prerelease'])
        except (UpdateError,OSError,http.client.HTTPException,KeyError,TypeError,ValueError,RecursionError):
            pass  # A manual check can show an actionable error without interrupting unlock.
        finally:
            self.probe_stop=None
        return {}

    def pending_info(self):
        if not self.staged:
            return {}
        self.undo_token=secrets.token_hex(16)
        return dict(pendingVersion=self.staged.version,undoToken=self.undo_token)

    def cancel(self):
        self.stop_probe()
        self.plan=None
        self.public_version=None
        self.downloaded=None
        self.undo_token=None
        if self.stop:
            self.stop.set()

    async def run(self,cmd,p,pick_folder):
        if cmd=='updateCancel':
            self.cancel()
            return {}
        if cmd=='updateInfo':
            return dict(info(),**self.pending_info())
        if cmd=='updateOpen':
            repo=info()['repository']
            if not repo or p.get('confirmed') is not True:
                raise UpdateError('请从版本与更新页面打开 GitHub。')
            url=f'https://github.com/{repo}/releases'
            if self.public_version:
                url+='/tag/v'+self.public_version
            try:
                await asyncio.to_thread(os.startfile,url)
            except OSError as exc:
                raise UpdateError('无法打开默认浏览器，请检查 Windows 浏览器设置。') from exc
            return {}
        if self.stop:
            raise UpdateError('请等待上一次更新操作结束。')
        self.stop=stop=threading.Event()
        try:
            if cmd=='updateUndo':
                if (not self.portable or not self.staged or not self.undo_token
                        or p.get('confirmed') is not True or p.get('token')!=self.undo_token):
                    raise UpdateError('请重新打开版本与更新并确认撤销。')
                await asyncio.to_thread(self.staged.undo,stop)
                self.staged=None
                self.undo_token=None
                return dict(undone=True)
            if self.staged:
                raise UpdateError('已有待生效的便携更新，请先重启或撤销。')
            if cmd in ('updateCheck','updateLocal'):
                self.stop_probe()
                self.plan=None
                self.downloaded=None
                self.public_version=None
            if cmd=='updateLocal':
                if not info()['localUpdates'] or not pick_folder:
                    raise UpdateError('尚未配置本地更新所需的发布公钥。')
                folder=await asyncio.to_thread(pick_folder)
                if not folder or stop.is_set():
                    return dict(cancelled=True)
                from .upgrade import check_local
                result,plan=await asyncio.to_thread(check_local,folder,self.portable,stop)
                if stop.is_set():
                    return dict(cancelled=True)
                if plan and self.installer:
                    result['installToken']=secrets.token_hex(16)
                    self.downloaded=dict(plan,token=result['installToken'])
                return result
            if cmd=='updateCheck':
                result,plan=await asyncio.to_thread(check,self.portable,stop)
                if not stop.is_set():
                    self.plan=plan
                    self.public_version=result['version']
                    return result
            elif (cmd=='updateDownload' and self.plan and p.get('confirmed') is True
                  and self.plan['token']==p.get('token') and pick_folder):
                folder=await asyncio.to_thread(pick_folder)
                if not folder or stop.is_set():
                    return dict(cancelled=True)
                result=await asyncio.to_thread(download,self.plan,folder,stop)
                if self.installer and not stop.is_set():
                    result['installToken']=secrets.token_hex(16)
                    self.downloaded=dict(self.plan,path=Path(result['path']),token=result['installToken'])
                self.plan=None
                return result
            elif (cmd=='updateInstall' and self.installer and self.downloaded
                  and p.get('confirmed') is True and self.downloaded['token']==p.get('token')):
                plan,self.downloaded=self.downloaded,None
                result=await asyncio.to_thread(self.installer,plan,self.portable,stop)
                if isinstance(result,StagedUpdate):
                    self.staged=result
                    return dict(staged=True,**(self.pending_info() if not stop.is_set() else {}))
                return result
            else:
                raise UpdateError('请先检查版本并确认下载。')
            return dict(cancelled=True)
        except (OSError,http.client.HTTPException) as exc:
            if cmd=='updateLocal':
                raise UpdateError('无法读取本地更新，请检查清单、更新包和目录权限。') from exc
            raise UpdateError('更新未完成，请检查网络、目录权限和剩余空间。') from exc
        except (KeyError,TypeError,ValueError,RecursionError) as exc:
            raise UpdateError('发布信息格式不正确，已停止更新。') from exc
        finally:
            stop.set()
            self.stop=None
