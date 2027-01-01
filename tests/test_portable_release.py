"""Portable entry and artifact layout checks. All executables here are dummy text."""
from io import BytesIO
from importlib.util import find_spec
from pathlib import Path
from runpy import run_path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from xml.etree import ElementTree as ET

import desktop
from keeper import updates,upgrade,version


ROOT=Path(__file__).resolve().parents[1]


class PortableRelease(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(sys,'path',sys.path.copy()):
            sys.path.insert(0,str(ROOT/'packaging'))
            import freeze
            import installer
        self.installer=installer
        self.release=freeze
        self.enterContext(patch.multiple(freeze,OUT=self.root,PORTABLE_OUT=self.root/'portable'))
        self.app=self.root/'portable'/'dist'/'TG Keeper'
        self.target=self.root/updates.filename(version.VERSION,True)

    def fake_distribution(self):
        assets=self.app/'_internal'/'src'
        assets.mkdir(parents=True)
        (self.app/upgrade.EXE).write_bytes(b'fixture only')
        for name in self.release.ASSETS.split():
            shutil.copyfile(ROOT/'src'/name,assets/name)
        self.file_info=self.release.version_strings(self.app.parent.parent==self.root/'portable')
        major,minor,patch_number=updates.number(version.VERSION)
        self.fixed_info={'FileVersionMS':major<<16|minor,'ProductVersionMS':major<<16|minor,
                         'FileVersionLS':patch_number<<16,'ProductVersionLS':patch_number<<16}
        def read_info(path,field):
            self.assertEqual(Path(path),self.app/upgrade.EXE)
            if field=='\\':
                return self.fixed_info
            self.assertTrue(field.startswith('\\StringFileInfo\\080404B0\\'))
            return self.file_info[field.rsplit('\\',1)[1]]
        self.enterContext(patch.object(self.release.win32api,'GetFileVersionInfo',side_effect=read_info))

    @unittest.skipUnless(find_spec('PyInstaller'),'requires the Windows build tools')
    def test_resource_round_trip_in_memory(self):
        from PyInstaller.utils.win32 import versioninfo as v
        path=self.root/'version-info.txt'
        for portable in (False,True):
            self.release.write_version_file(path,portable)
            resource=v.load_version_info_from_text_file(str(path))
            parsed=v.VSVersionInfo()
            parsed.fromRaw(resource.toRaw())
            strings=parsed.kids[0].kids[0]
            self.assertEqual(strings.name,'080404B0')
            values={item.name:item.val for item in strings.kids}
            self.assertEqual(values['FileDescription'],'TG Keeper 便携版' if portable else 'TG Keeper 常规版')
            self.assertEqual(values['FileVersion'],version.VERSION)
            self.assertEqual(values['ProductVersion'],version.VERSION)
            numbers=updates.number(version.VERSION)
            self.assertEqual(parsed.ffi.fileVersionMS,numbers[0]<<16|numbers[1])
            self.assertEqual(parsed.ffi.productVersionLS,numbers[2]<<16)
        with patch.object(self.release,'VERSION','1.0.65536'):
            with self.assertRaises(ValueError):
                self.release.write_version_file(path,True)

    def test_wrong_edition_or_version_stops_release(self):
        self.fake_distribution()
        with self.assertRaisesRegex(ValueError,'发行类型'):
            self.release.payload_files(self.app,portable=False)
        with patch.dict(self.file_info,ProductVersion='0.0.0'):
            with self.assertRaisesRegex(ValueError,'产品信息'):
                self.release.portable_zip(self.app,self.target)
        with patch.dict(self.fixed_info,FileVersionLS=-1):
            with self.assertRaisesRegex(ValueError,'版本'):
                self.release.portable_zip(self.app,self.target)
        self.assertFalse(self.target.exists())

    def test_check_only_never_starts_build_or_writes_files(self):
        self.fake_distribution()
        before=upgrade.installed_tree(self.app)
        with patch.object(self.release.subprocess,'run',side_effect=AssertionError),patch('builtins.print'):
            self.release.check_build(True)
        self.assertEqual(before,upgrade.installed_tree(self.app))
        self.assertFalse(self.target.exists())

    def test_double_click_and_standard_entry_use_different_vaults(self):
        with patch.object(sys,'argv',['TG Keeper.exe']),patch.object(sys,'frozen',True,create=True), \
                patch.object(sys,'executable',str(self.app/upgrade.EXE)), \
                patch.object(upgrade,'dispatch',return_value=False) as dispatch, \
                patch.object(desktop,'launch') as launch:
            run_path(str(ROOT/'portable_entry.py'),run_name='__main__')
            launch.assert_called_once_with(self.app/'local-data',login_tray=False,due_check=False,portable=True)
            dispatch.assert_called_once()
            launch.reset_mock()
            desktop.main()
            launch.assert_called_once_with(desktop.data_directory(False),login_tray=False,due_check=False,portable=False)
            self.assertNotEqual(desktop.data_directory(False),self.app/'local-data')
            dispatch.assert_called_once()

    def test_regular_executable_cannot_pass_portable_probe(self):
        with patch.object(sys,'argv',['TG Keeper.exe','--update-probe',version.VERSION]), \
                patch.object(sys,'frozen',True,create=True),patch.object(desktop,'launch') as launch:
            with self.assertRaises(SystemExit) as rejected:
                desktop.main()
            self.assertEqual(rejected.exception.code,2)
            launch.assert_not_called()
            desktop.main(portable_build=True)
            self.assertTrue(launch.call_args.kwargs['probe'])
            self.assertTrue(launch.call_args.kwargs['portable'])

    def test_build_isolated_and_verified_without_running_pyinstaller(self):
        def simulate(args,**options):
            self.assertEqual(Path(args[-1]),ROOT/'portable_entry.py')
            self.assertEqual(Path(args[args.index('--distpath')+1]),self.app.parent)
            self.assertEqual(Path(args[args.index('--version-file')+1]),self.root/'portable'/'version-info.txt')
            self.fake_distribution()
        with patch.object(self.release.subprocess,'run',side_effect=simulate) as run, \
                patch.object(self.release,'write_version_file') as write:
            self.release.freeze(portable=True)
            write.assert_called_once_with(self.root/'portable'/'version-info.txt',True)
            self.assertEqual(upgrade.archive_tree(self.target),upgrade.installed_tree(self.app))
            with zipfile.ZipFile(self.target) as archive:
                self.assertEqual(archive.read(upgrade.EXE),b'fixture only')
                self.assertIn('_internal/src/desktop.js',archive.namelist())
            self.assertFalse((self.root/'dist').exists())
            with self.assertRaises(FileExistsError):
                self.release.freeze(portable=True)
            run.assert_called_once()

    def test_mixed_data_rejected_before_overwrite_and_at_archive_read(self):
        self.fake_distribution()
        for name in ('local-data/accounts.vault','_internal/LOCAL-DATA/notes.txt',
                     '_internal/debug.session-journal','_internal/backup.tkp','_internal/.ENV',
                     '_internal/keeper.lock','_internal/资料备份/example.txt','_internal/x.pfx'):
            with self.subTest(name=name):
                path=self.app/name
                path.parent.mkdir(exist_ok=True,parents=True)
                path.write_bytes(b'fixture')
                with patch.object(self.release.subprocess,'run') as run:
                    with self.assertRaises(ValueError):
                        self.release.freeze(portable=True)
                    run.assert_not_called()
                self.assertEqual(path.read_bytes(),b'fixture')
                path.unlink()
                if path.parent not in (self.app,self.app/'_internal'):
                    path.parent.rmdir()
                buf=BytesIO()
                with zipfile.ZipFile(buf,'w') as archive:
                    archive.writestr(upgrade.EXE,b'fixture')
                    archive.writestr('_internal/test',b'fixture')
                    archive.writestr(name,b'fixture')
                with self.assertRaises(updates.UpdateError):
                    upgrade.archive_tree(buf)
        self.assertFalse(self.target.exists())

    def test_stale_assets_and_failed_verification_leave_no_zip(self):
        self.fake_distribution()
        with patch.object(upgrade,'archive_tree',return_value='incorrect'):
            with self.assertRaises(ValueError):
                self.release.portable_zip(self.app,self.target)
        self.assertFalse(self.target.exists())
        (self.app/'_internal'/'src'/'desktop.js').write_bytes(b'stale')
        with self.assertRaisesRegex(ValueError,'界面资源'):
            self.release.portable_zip(self.app,self.target)
        self.assertFalse(self.target.exists())

    def test_installer_plan_and_validation_before_publish(self):
        self.app=self.root/'dist'/'TG Keeper'
        self.fake_distribution()
        msi=self.root/updates.filename(version.VERSION,False)
        def simulate(args,**kwargs):
            if '-out' in args:
                Path(args[args.index('-out')+1]).write_bytes(b'mock installer')
        with patch.multiple(self.installer,OUT=self.root,APP=self.app,MSI=msi), \
                patch.object(self.installer,'artwork'), \
                patch.object(self.installer.subprocess,'run',side_effect=simulate) as run, \
                patch.object(self.installer,'validate_msi') as validate:
            validate.side_effect=updates.UpdateError('invalid fixture')
            with self.assertRaises(updates.UpdateError):
                self.installer.build()
            self.assertFalse(msi.exists())
            self.assertFalse(validate.call_args.args[0].exists())
            xml=ET.parse(self.root/'keeper.wxs')
            self.assertEqual(xml.find('.//{*}Package').get('InstallScope'),'perUser')
            self.assertEqual(xml.find('.//{*}MajorUpgrade').get('Schedule'),'afterInstallInitialize')
            self.assertEqual(xml.find('.//{*}Condition').text,'Installed OR NOT RollbackDisabled')
            self.assertEqual({Path(node.get('Source')) for node in xml.findall('.//{*}File')},
                             set(self.release.payload_files(self.app)))
            validate.side_effect=None
            self.installer.build()
            self.assertEqual(msi.read_bytes(),b'mock installer')
            run.reset_mock()
            with self.assertRaises(FileExistsError):
                self.installer.build()
            with self.assertRaises(FileExistsError):
                self.release.freeze()
            run.assert_not_called()
