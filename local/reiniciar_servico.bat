@echo off
rem Reinicia o servico (use depois de alterar o config.ini). Executar como Administrador.
cd /d "%~dp0"
net session >nul 2>&1 || (echo Execute este arquivo como Administrador. & pause & exit /b 1)
HubFluxo.exe stop
timeout /t 3 /nobreak >nul
HubFluxo.exe start
pause
