"""Read the MSI without executing it. Reassemble a verified copy for --smoke."""
import _msi
import ctypes as c
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from installer import MSI, OUT, APP, VERSION, payload, validate_msi


def check(status):
    if status:
        raise c.WinError(status)


def read_cab(path):
    api=c.WinDLL('msi')
    db,query,row=c.c_uint(),c.c_uint(),c.c_uint()
    try:
        check(api.MsiOpenDatabaseW(str(MSI),None,c.byref(db)))
        sql="SELECT Data FROM _Streams WHERE Name='cab1.cab'"
        check(api.MsiDatabaseOpenViewW(db,sql,c.byref(query)))
        check(api.MsiViewExecute(query,0))
        check(api.MsiViewFetch(query,c.byref(row)))
        buf=c.create_string_buffer(1024*1024)
        with path.open('wb') as stream:
            while True:
                n=c.c_uint(len(buf))
                check(api.MsiRecordReadStream(row,1,buf,c.byref(n)))
                if not n.value:
                    break
                stream.write(buf.raw[:n.value])
    finally:
        for handle in (row,query,db):
            if handle.value:
                api.MsiCloseHandle(handle)


def verify():
    validate_msi(MSI,VERSION)
    db=_msi.OpenDatabase(str(MSI),0)
    def rows(table):
        view=db.OpenView('SELECT * FROM '+table)
        view.Execute(None)
        while r:=view.Fetch():
            yield [r.GetString(i+1) for i in range(r.GetFieldCount())]
    props=dict(rows('Property'))
    assert props['ProductLanguage']=='2052' and props['WIXUI_INSTALLDIR']=='INSTALLFOLDER'
    assert {r[1] for r in rows('Shortcut') if r[4]=='[#AppExe]'}=={'ProgramMenuFolder','DesktopFolder'}
    events=list(rows('ControlEvent'))
    assert ['WelcomeDlg','Next','NewDialog','InstallDirDlg','NOT Installed','10'] in events
    assert any(e[:4]==['InstallDirDlg','ChangeFolder','SpawnDialog','BrowseDlg'] for e in events)
    assert all(not r[2] for r in rows('RemoveFile'))
    dirs={r[0]:r[1:] for r in rows('Directory')}
    assert dirs['INSTALLFOLDER'][0]=='ProgramsDir' and dirs['ProgramsDir'][0]=='LocalAppDataFolder'
    components={r[0]:r[2] for r in rows('Component')}
    files=payload()
    records=list(rows('File'))
    assert {r[0] for r in records}==set(files)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        tmp=Path(tmp)
        cab=tmp/'cab1.cab'
        read_cab(cab)
        expanded=tmp/'raw'
        expanded.mkdir()
        subprocess.run([Path(os.environ['SystemRoot'])/'System32'/'expand.exe',cab,'-F:*',expanded],
                       check=True,stdout=subprocess.DEVNULL)
        assert {p.name.lower() for p in expanded.iterdir()}=={k.lower() for k in files}
        extracted=Path(tempfile.mkdtemp(prefix='自选路径 ',dir=OUT))/'TG Keeper'
        for key,component,name,size,*_ in records:
            rel=Path(name.split('|')[-1])
            folder=components[component]
            while folder!='INSTALLFOLDER':
                folder,label=dirs[folder]
                rel=Path(label.split('|')[-1])/rel
            assert rel==files[key].relative_to(APP)
            raw=expanded/key
            assert raw.stat().st_size==int(size)
            assert sha256(raw.read_bytes()).digest()==sha256(files[key].read_bytes()).digest()
            dest=extracted/rel
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(raw,dest)
    print('PASS MSI',VERSION,'custom directory UI, shortcuts and embedded files:',len(files))
    print(extracted/'TG Keeper.exe')


if __name__=='__main__':
    verify()
