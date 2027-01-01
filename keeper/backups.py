"""Same-user profile snapshots. Never serialize the vault or an account wholesale."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

from .vault import protect, UNGROUPED

FIELDS={'name':'账号备注','phoneNote':'手机号备注','email':'绑定邮箱','group':'分组'}
NAME=re.compile(r'profiles-([0-9]{13})-[a-f0-9]{12}\.tkp')
MAX_BYTES=4*1024*1024


def folder(vault):
    value=vault.data.get('backupDir')
    return Path(value) if value else vault.path.parent/'资料备份'


def inventory(vault):
    directory=folder(vault)
    files=[]
    try:
        if directory.exists():
            for path in directory.glob('profiles-*.tkp'):
                match=NAME.fullmatch(path.name)
                if match and not path.is_symlink() and path.is_file():
                    files.append(dict(id=path.name,time=int(match[1])))
    except OSError as e:
        raise ValueError('无法读取备份目录，请重新选择。') from e
    return dict(folder=str(directory),files=sorted(files,key=lambda x:x['time'],reverse=True))


def snapshot(state):
    return dict(format='TG Keeper profiles 1',groups=state['groups'],
        profiles=[dict(uid=a['uid'],**{key:a[key] for key in FIELDS}) for a in state['accounts']])


def write(vault,timestamp):
    directory=folder(vault)
    directory.mkdir(parents=True,exist_ok=True)
    blob=protect(json.dumps(snapshot(vault.data),ensure_ascii=False).encode())
    if len(blob)>MAX_BYTES:
        raise ValueError('备份超过大小限制，已取消。')
    dest=directory/f'profiles-{timestamp}-{secrets.token_hex(6)}.tkp'
    with tempfile.NamedTemporaryFile(dir=directory,delete=False,suffix='.tkp.tmp') as f:
        tmp=Path(f.name)
        try:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        except Exception:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.rename(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest.name


def valid_text(value,limit,required=False):
    return (isinstance(value,str) and len(value)<=limit and not any(c in value for c in '\r\n\x00')
            and (not required or value.strip()))


def validate(data):
    if data['format']!='TG Keeper profiles 1':
        return False
    groups=data['groups']
    if (not isinstance(groups,list) or UNGROUPED not in groups or
            not all(valid_text(g,24,True) and g.isprintable() for g in groups)
            or len(set(g.casefold() for g in groups))!=len(groups)):
        return False
    seen=set()
    if not isinstance(data['profiles'],list):
        return False
    for item in data['profiles']:
        if (set(item)!=set(FIELDS)|{'uid'} or type(item['uid']) is not int or item['uid'] in seen
                or item['group'] not in groups or not valid_text(item['name'],24,True)
                or not valid_text(item['phoneNote'],60) or not valid_text(item['email'],254)
                or item['email'] and not re.fullmatch(r'[^@\s]+@[^@\s]+',item['email'])):
            return False
        seen.add(item['uid'])
    return True


def plan(vault,file_id,state):
    if not isinstance(file_id,str) or not NAME.fullmatch(file_id):
        raise ValueError('请选择列表中的资料备份。')
    path=folder(vault)/file_id
    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError
        with path.open('rb') as stream:
            blob=stream.read(MAX_BYTES+1)
        if len(blob)>MAX_BYTES:
            raise ValueError
        data=json.loads(protect(blob,decrypt=True))
        if not validate(data):
            raise ValueError
    except (OSError,TypeError,KeyError,ValueError,RecursionError) as exc:
        raise ValueError('备份已损坏、被移除或不属于当前 Windows 用户。原资料未更改。') from exc
    # Bind the confirmation to both the exact backup and the current profile set.
    digest=hashlib.sha256(blob+json.dumps(snapshot(state),sort_keys=True).encode()).hexdigest()
    names={name.casefold():name for name in state['groups']}
    added=[]
    for g in data['groups']:
        if g.casefold() not in names:
            names[g.casefold()]=g
            added.append(g)
            state['groups'].insert(state['groups'].index(UNGROUPED),g)
    current={a['uid']:(i,a) for i,a in enumerate(state['accounts'])}
    changes=[]
    skipped=0
    for item in data['profiles']:
        if item['uid'] not in current:
            skipped+=1
            continue
        i,a=current[item['uid']]
        item['group']=names[item['group'].casefold()]
        fields=[label for key,label in FIELDS.items() if a[key]!=item[key]]
        if fields:
            changes.append(dict(id=i,fields=fields))
            a.update({key:item[key] for key in FIELDS})
    return dict(id=file_id,digest=digest,changes=changes,skipped=skipped,added=added)
