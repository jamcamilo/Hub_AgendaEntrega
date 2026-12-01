# PyInstaller: gera dist\HubFluxo\HubFluxo.exe (pasta, nao arquivo unico: inicia mais rapido e e menos barrado por antivirus)
#   .venv\Scripts\pyinstaller local\HubFluxo.spec --noconfirm --distpath local\dist --workpath local\build
import os

RAIZ = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(SPECPATH, "servidor_local.py")],
    pathex=[RAIZ],
    datas=[(os.path.join(RAIZ, "templates"), "templates"), (os.path.join(RAIZ, "static"), "static")],
    hiddenimports=["app", "soap_service", "xlsx_export", "win32timezone", "waitress", "openpyxl"],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="HubFluxo", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="HubFluxo", upx=False)
