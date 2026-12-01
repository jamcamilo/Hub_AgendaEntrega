@echo off
rem Para e remove o servico HubFluxo. Executar como Administrador.
cd /d "%~dp0"
net session >nul 2>&1 || (echo Execute este arquivo como Administrador. & pause & exit /b 1)
HubFluxo.exe stop
HubFluxo.exe remove
pause
