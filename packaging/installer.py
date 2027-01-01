"""Per-user, offline MSI. Never source the profile or the development tree."""
from pathlib import Path
import subprocess
import tempfile
import uuid
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw
from freeze import ROOT, OUT, VERSION, METADATA, icon, payload_files

from keeper.upgrade import validate_msi

NAME = 'TG Keeper'
UPGRADE = uuid.UUID(METADATA['UPGRADE_CODE'])
APP = OUT/'dist'/NAME
TOOLS = ROOT/'desktop-build'/'tools'/'nuget'/'tools'
MSI = OUT/f'TG-Keeper-{VERSION}-x64.msi'


def artwork():
    for name, height, x, y, size in [('dialog',312,40,110,88),('banner',58,432,7,44)]:
        bmp = Image.new('RGB',(493,height),'white')
        if name=='dialog':
            draw = ImageDraw.Draw(bmp)
            for row in range(height):
                draw.line((0,row,166,row),fill=(225-row//7,241-row//11,255))
        mark = icon().resize((size,size),Image.Resampling.LANCZOS)
        bmp.paste(mark,(x,y),mark)
        bmp.save(OUT/(name+'.bmp'))


def identifier(path):
    return uuid.uuid5(UPGRADE,path.relative_to(APP).as_posix().lower()).hex


def payload():
    paths = payload_files(APP)
    return {('AppExe' if p.parent==APP else 'F'+identifier(p)):p for p in paths}


def build():
    if MSI.exists():
        raise FileExistsError('已有同名安装包，未覆盖。')
    artwork()
    add = ET.SubElement
    root = ET.Element('Wix',xmlns='http://schemas.microsoft.com/wix/2006/wi')
    prod = add(root,'Product',Id='*',UpgradeCode=str(UPGRADE),Name=NAME,Language='2052',
               Codepage='936',Version=VERSION,Manufacturer=NAME)
    add(prod,'Package',InstallerVersion='500',Compressed='yes',InstallScope='perUser',
        InstallPrivileges='limited',Platform='x64',SummaryCodepage='936')
    add(prod,'MajorUpgrade',Schedule='afterInstallInitialize',DowngradeErrorMessage='已安装较新的 TG Keeper。')
    add(prod,'Condition',Message='Windows Installer 已禁用回退，无法安全升级。').text='Installed OR NOT RollbackDisabled'
    add(prod,'MediaTemplate',EmbedCab='yes',CompressionLevel='high')
    add(prod,'Icon',Id='keeper.ico',SourceFile=str(OUT/'keeper.ico'))
    for key,val in [('ARPPRODUCTICON','keeper.ico'),
                    ('WIXUI_INSTALLDIR','INSTALLFOLDER')]:
        add(prod,'Property',Id=key,Value=val)
    top = add(prod,'Directory',Id='TARGETDIR',Name='SourceDir')
    menu = ['ProgramMenuFolder','DesktopFolder']
    for loc in menu:
        add(top,'Directory',Id=loc)
    programs = add(add(top,'Directory',Id='LocalAppDataFolder'),'Directory',
                   Id='ProgramsDir',Name='Programs')
    base = add(programs,'Directory',Id='INSTALLFOLDER',Name=NAME)
    feature = add(prod,'Feature',Id='App',Title=NAME,Level='1',Display='hidden')
    dirs = {APP:base}

    def directory(folder):
        if folder not in dirs:
            dirs[folder] = add(directory(folder.parent),'Directory',
                               Id='D'+identifier(folder),Name=folder.name)
        return dirs[folder]

    def component(parent,uid):
        cid='C'+uid.hex
        c = add(parent,'Component',Id=cid,Guid=str(uid),Win64='yes')
        add(feature,'ComponentRef',Id=cid)
        add(c,'RegistryValue',Root='HKCU',Key=r'Software\TG Keeper\Installer',
            Name=cid,Type='integer',Value='1',KeyPath='yes')
        return c

    groups = {}
    for file_id,p in payload().items():
        folder=p.parent
        if folder not in groups:
            groups[folder]=component(directory(folder),uuid.uuid5(UPGRADE,'files/'+identifier(folder)))
            add(groups[folder],'RemoveFolder',Id='R'+identifier(folder),On='uninstall')
        add(groups[folder],'File',Id=file_id,Source=str(p),Name=p.name)
    links = component(base,uuid.uuid5(UPGRADE,'shortcuts'))
    for loc in menu:
        add(links,'Shortcut',Id='Link'+loc,Directory=loc,Name=NAME,
            Target='[#AppExe]',WorkingDirectory='INSTALLFOLDER',Icon='keeper.ico')
    ui = add(prod,'UI')
    add(ui,'UIRef',Id='WixUI_InstallDir')
    for dlg,button,dest,condition in [('WelcomeDlg','Next','InstallDirDlg','NOT Installed'),
                                      ('InstallDirDlg','Back','WelcomeDlg','1')]:
        add(ui,'Publish',Dialog=dlg,Control=button,Event='NewDialog',Value=dest,Order='10').text=condition
    for key,name in [('WixUIBannerBmp','banner.bmp'),('WixUIDialogBmp','dialog.bmp')]:
        add(prod,'WixVariable',Id=key,Value=str(OUT/name))
    ET.indent(root)
    ET.ElementTree(root).write(OUT/'keeper.wxs',encoding='utf-8',xml_declaration=True)
    subprocess.run([TOOLS/'candle.exe','-nologo','-arch','x64','keeper.wxs'],cwd=OUT,check=True)
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        candidate=Path(folder)/MSI.name
        subprocess.run([TOOLS/'light.exe','-nologo','-ext',TOOLS/'WixUIExtension.dll',
                        '-cultures:zh-CN','-sval','-out',candidate,'keeper.wixobj'],cwd=OUT,check=True)
        validate_msi(candidate,VERSION)
        candidate.rename(MSI)


if __name__=='__main__':
    build()
