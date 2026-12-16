# -*- mode: python ; coding: utf-8 -*-
import os
import re

# The version comes from the VERSION file only. It is written into the Windows version
# resource (from the template Customer_Platform_Health_Check_version_info.txt) and the
# VERSION file is bundled in the EXE, where the script reads it.
with open(os.path.join(SPECPATH, 'VERSION'), encoding='utf-8') as f:
    version = f.read().strip()
if not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', version):
    raise SystemExit(f'VERSION must have four numbers, such as 1.0.0.7 (found: {version!r})')

with open(os.path.join(SPECPATH, 'Customer_Platform_Health_Check_version_info.txt'), encoding='utf-8') as f:
    version_info = f.read()
version_info = version_info.replace('{version_tuple}', '(' + ', '.join(version.split('.')) + ')')
version_info = version_info.replace('{version}', version)
os.makedirs(workpath, exist_ok=True)
version_info_path = os.path.join(workpath, 'version_info.txt')
with open(version_info_path, 'w', encoding='utf-8') as f:
    f.write(version_info)


a = Analysis(
    ['Customer_Platform_Health_Check.py'],
    pathex=[],
    binaries=[],
    datas=[(os.path.join(SPECPATH, 'VERSION'), '.')],
    hiddenimports=['keyring.backends.Windows', 'truststore', 'Crypto.Cipher.AES'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Customer_Platform_Health_Check',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    # Console program: the command line options (--version, --check-config,
    # --test-notification) print their result. A scheduled task that runs whether the
    # user is logged on or not shows no window.
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=version_info_path,
)
