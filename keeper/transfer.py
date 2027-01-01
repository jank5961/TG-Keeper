"""Password-protected cross-PC profile files. No Telegram sessions or app settings."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from . import backups
from .vault import UNGROUPED


MAGIC=b'TGK-PROFILES\x00\x01'
HEADER=len(MAGIC)+16+12


def _cipher(password,salt):
    if not isinstance(password,str) or not 12<=len(password.strip())<=128 or len(password)>128:
        raise ValueError('迁移密码需要 12 至 128 个字符。')
    key=Argon2id(salt=salt,length=32,iterations=3,lanes=4,memory_cost=65536).derive(password.encode())
    return AESGCM(key)


def active(state):
    return {i:a for i,a in enumerate(state['accounts']) if a['status']!='signedOut'}


def selection(ids,available):
    if (not isinstance(ids,list) or not ids or len(ids)>len(available)
            or any(type(i) is not int or i not in available for i in ids) or len(ids)!=len(set(ids))):
        raise ValueError('请重新选择要迁移的账号。')
    return ids


def _snapshot(state,ids):
    accounts=active(state)
    selected=[accounts[i] for i in selection(ids,accounts)]
    used={a['group'] for a in selected}|{UNGROUPED}
    return backups.snapshot(dict(groups=[g for g in state['groups'] if g in used],accounts=selected))


def _read(path):
    if path.suffix.lower()!='.tkm' or path.is_symlink() or not path.is_file():
        raise ValueError('请选择 TG Keeper 迁移文件（.tkm）。')
    with path.open('rb') as stream:
        blob=stream.read(backups.MAX_BYTES+1)
    if not HEADER+16<=len(blob)<=backups.MAX_BYTES or not blob.startswith(MAGIC):
        raise ValueError('文件格式无效、版本不支持或文件过大。')
    return blob


def export(directory,state,ids,password):
    data=_snapshot(state,ids)
    if not backups.validate(data):
        raise ValueError('请先检查所选账号的资料格式。')
    salt,nonce=secrets.token_bytes(16),secrets.token_bytes(12)
    header=MAGIC+salt+nonce
    plaintext=json.dumps(data,ensure_ascii=False,separators=(',',':')).encode()
    blob=header+_cipher(password,salt).encrypt(nonce,plaintext,header)
    if len(blob)>backups.MAX_BYTES:
        raise ValueError('迁移文件超过大小限制，请分批导出。')
    destination=directory/('TG Keeper 资料-'+secrets.token_hex(6)+'.tkm')
    with tempfile.NamedTemporaryFile(dir=directory,suffix='.tmp',delete=False) as stream:
        temp=Path(stream.name)
        try:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        except Exception:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if temp.read_bytes()!=blob:
            raise ValueError('迁移文件写入校验失败。')
        temp.rename(destination)
    finally:
        temp.unlink(missing_ok=True)
    return destination


def _digest(blob,state):
    # Bind the confirmation to the file, local profile values, and visible account IDs.
    current=json.dumps([backups.snapshot(state),list(active(state))],sort_keys=True).encode()
    return hashlib.sha256(blob+current).digest()


def preview(path,state,password):
    blob=_read(path)
    header=blob[:HEADER]
    cipher=_cipher(password,header[len(MAGIC):-12])
    try:
        data=json.loads(cipher.decrypt(header[-12:],blob[HEADER:],header))
        if (set(data)!={'format','groups','profiles'} or not backups.validate(data)
                or '全部分组' in data['groups']):
            raise ValueError
        json.dumps(data,ensure_ascii=False).encode()  # Reject invalid Unicode before committing.
    except (InvalidTag,TypeError,KeyError,ValueError,RecursionError) as exc:
        raise ValueError('迁移密码不正确或文件已损坏，本机资料未更改。') from exc
    local={a['uid']:(i,a) for i,a in active(state).items()}
    names={g.casefold():g for g in state['groups']}
    changes=[]
    updates={}
    skipped=0
    for item in data['profiles']:
        if item['uid'] not in local:
            skipped+=1
            continue
        index,account=local[item['uid']]
        item['group']=names.get(item['group'].casefold(),item['group'])
        fields=[k for k in backups.FIELDS if account[k]!=item[k]]
        if fields:
            updates[index]={k:item[k] for k in fields}
            changes.append(dict(id=index,fields=[backups.FIELDS[k] for k in fields],
                                group=item['group'] if 'group' in fields else '',
                                name=item['name'] if 'name' in fields else '',
                                cleared=[backups.FIELDS[k] for k in fields if not item[k]]))
    info=dict(changes=changes,skipped=skipped,unchanged=len(data['profiles'])-len(changes)-skipped)
    return info,(_digest(blob,state),updates)


def apply(path,state,plan,ids):
    digest,updates=plan
    if digest!=_digest(_read(path),state):
        raise ValueError('文件或本机资料已变动，请重新预览。')
    for i in selection(ids,updates):
        values=updates[i]
        if 'group' in values and values['group'] not in state['groups']:
            state['groups'].insert(state['groups'].index(UNGROUPED),values['group'])
        state['accounts'][i].update(values)
