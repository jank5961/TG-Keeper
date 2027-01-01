"""Local data for one Windows user. Nothing in this file logs account information."""
import ctypes as c
from ctypes import wintypes as w
import base64
import hashlib
import secrets
import json
import os
from pathlib import Path
import msvcrt
import tempfile

class Blob(c.Structure):
    _fields_ = [('size', w.DWORD), ('data', c.c_void_p)]

def protect(raw, *, decrypt=False, entropy=None):
    fn = c.WinDLL('crypt32', use_last_error=True)
    fn = fn.CryptUnprotectData if decrypt else fn.CryptProtectData
    fn.argtypes = [c.POINTER(Blob), c.c_void_p, c.POINTER(Blob), c.c_void_p,
                   c.c_void_p, w.DWORD, c.POINTER(Blob)]
    fn.restype = w.BOOL
    source = c.create_string_buffer(raw)
    extra = c.create_string_buffer(entropy) if entropy else None
    seed = Blob(len(entropy), c.addressof(extra)) if extra is not None else None
    dest = Blob()
    try:
        if not fn(c.byref(Blob(len(raw), c.addressof(source))), None, c.byref(seed) if seed else None,
                  None, None, 1, c.byref(dest)):
            raise c.WinError(c.get_last_error())
        return c.string_at(dest.data, dest.size)
    finally:
        c.memset(source, 0, len(raw))
        if extra is not None:
            c.memset(extra, 0, len(extra))
        if dest.data:
            c.memset(dest.data, 0, dest.size)
            c.windll.kernel32.LocalFree(c.c_void_p(dest.data))

UNGROUPED='未分组'
DEFAULT_GROUPS=('常用','工作','备用',UNGROUPED)
DEFAULT_PREFS=dict(theme=0,compact=False,showAvatars=True,checkOnStart=True,idle=5,interval=0,backupDays=0,
                   closeToTray=False,trayNoticeMinutes=0,checkUpdatesOnStart=False)

def empty():
    return {'version': 1, 'app': {}, 'proxy': {'type': 'system'}, 'accounts': [],
            'groups': list(DEFAULT_GROUPS),
            'prefs': DEFAULT_PREFS.copy()}

def encode(state):
    return json.dumps(state,ensure_ascii=False).encode()

def atomic_write(path,blob):
    f=tempfile.NamedTemporaryFile(dir=path.parent,suffix='.vault.tmp',delete=False)
    tmp=Path(f.name)
    try:
        with f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        if tmp.read_bytes()!=blob:
            raise OSError('Write verification failed')
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

class VaultBusy(OSError):
    pass

def acquire(directory):
    handle=(directory/'keeper.lock').open('a+b')
    try:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        except PermissionError as exc:
            raise VaultBusy('Account library already open') from exc
        return handle
    except Exception:
        handle.close()
        raise

def derive(password,salt):
    return hashlib.pbkdf2_hmac('sha256',password.encode(),b'TG Keeper vault v2'+bytes.fromhex(salt),600_000)

def unpack(envelope,key):
    raw=base64.b64decode(envelope['payload'],validate=True)
    state=json.loads(protect(raw,decrypt=True,entropy=key))
    if state.get('version')!=1 or not isinstance(state.get('accounts'),list):
        raise ValueError('Invalid protected data')
    for field in ('salt','digest'):
        if state['phoneGuard'][field]!=envelope['phoneGuard'][field]:
            raise ValueError('Inconsistent password metadata')
    state['phoneGuard']=envelope['phoneGuard'].copy()
    return state

def next_due(state):
    days=state['prefs'].get('interval',0)
    if not days:
        return None
    return min((a['attempt']+days*86_400_000 for a in state['accounts']
                if a.get('session') and a['status'] not in ('expired','limited','locked')),default=None)

class Vault:
    def __init__(self, directory, *, portable=False):
        from .storage import locate, local_folder
        self.portable=portable
        if portable:
            directory=Path(directory).absolute()
            directory=local_folder(directory.parent)/directory.name
            directory.mkdir(exist_ok=True)
            locate(directory,portable=True)
        else:
            directory = Path(directory).resolve()
            directory.mkdir(parents=True, exist_ok=True)
        self.home=directory
        self.path = directory / 'accounts.vault'
        self.lock=acquire(directory)
        self.extra_lock=None
        self.envelope=None
        self.key=None
        self.fingerprint=None
        try:
            active=locate(self.home,portable=portable)
            if active!=self.home:
                self.extra_lock=acquire(active)
                self.path=active/'accounts.vault'
            self.data = self.read()
        except Exception:
            self.close()
            raise

    def close(self):
        self.key=None
        self.data=None
        if self.extra_lock:
            self.extra_lock.close()
        self.lock.close()

    @property
    def enhanced(self):
        return self.envelope is not None

    @property
    def sealed(self):
        return self.enhanced and self.key is None

    def wake_due(self,now):
        if self.sealed:
            due=self.envelope.get('wakeDue')
        else:
            due=next_due(self.data) if self.data.get('wakeTime') else None
        return due is not None and due<=now

    def seal(self):
        if self.enhanced:
            self.key=None
            self.data=dict(empty(),phoneGuard=self.envelope['phoneGuard'].copy())

    def unlock(self,password):
        if self.sealed:
            key=derive(password,self.envelope['keySalt'])
            state=unpack(self.envelope,key)
            self.data=state
            self.key=key

    def read(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            if self.path.parent!=self.home or hasattr(self,'data'):
                raise
            return empty()
        fingerprint=hashlib.sha256(raw).digest()
        if self.fingerprint is not None and fingerprint!=self.fingerprint:
            raise OSError('Account file changed externally')
        state = json.loads(protect(raw, decrypt=True))
        self.fingerprint=fingerprint
        if state.get('version')==2:
            if not all(k in state for k in ('phoneGuard','payload','keySalt')):
                raise ValueError('Missing password metadata')
            self.envelope=state
            if self.sealed:
                return dict(empty(),phoneGuard=state['phoneGuard'].copy())
            state=unpack(state,self.key)
        if state.get('version') != 1 or not isinstance(state.get('accounts'), list):
            raise ValueError('Unsupported data format')
        # Older profiles had only a group on each account. No write on open.
        for key,value in DEFAULT_PREFS.items():
            state['prefs'].setdefault(key,value)
        groups=state.setdefault('groups',list(DEFAULT_GROUPS))
        for account in state['accounts']:
            account.setdefault('phoneNote','')
            if account['group'] not in groups:
                groups.insert(0,account['group'])
        return state

    def check_source(self):
        from .storage import locate
        if locate(self.home,portable=self.portable)!=self.path.parent:
            raise OSError('Account directory changed externally')
        if self.fingerprint is None:
            if os.path.lexists(self.path):
                raise OSError('Unexpected account file')
        elif hashlib.sha256(self.path.read_bytes()).digest()!=self.fingerprint:
            raise OSError('Account file changed externally')

    def commit(self, state, *, rekey=None):
        if self.lock.closed:
            raise RuntimeError('Closed')
        envelope=self.envelope
        key=self.key
        if self.sealed:
            # Only the persistent retry counter can change before decryption.
            guard=self.envelope['phoneGuard'].copy()
            for field in ('attempts','until'):
                if field in state['phoneGuard']:
                    guard[field]=state['phoneGuard'][field]
            if state!=dict(empty(),phoneGuard=guard) or rekey is not None:
                raise ValueError('Vault locked')
            envelope=dict(self.envelope,phoneGuard=guard)
        elif self.enhanced or rekey is not None:
            if rekey is not None:
                salt=secrets.token_hex(16)
                key=derive(rekey,salt)
            else:
                salt=self.envelope['keySalt']
            ciphertext=protect(encode(state),entropy=key)
            envelope=dict(version=2,keySalt=salt,phoneGuard=state['phoneGuard'].copy(),
                          payload=base64.b64encode(ciphertext).decode('ascii'))
            # Only the earliest deadline is needed before password entry. The outer
            # envelope is protected by Windows; no account identities are added.
            if state.get('wakeTime'):
                envelope['wakeDue']=next_due(state)
            if unpack(envelope,key)!=state:
                raise ValueError('Vault encryption verification failed')
        blob=protect(encode(envelope or state))
        if json.loads(protect(blob,decrypt=True))!=(envelope or state):
            raise ValueError('Vault verification failed')
        self.check_source()
        atomic_write(self.path,blob)
        self.fingerprint=hashlib.sha256(blob).digest()
        self.envelope=envelope
        self.key=key
        self.data = state
