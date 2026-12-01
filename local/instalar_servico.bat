@echo off
rem Instala e inicia o servico HubFluxo. Executar como Administrador.
cd /d "%~dp0"
net session >nul 2>&1 || (echo Execute este arquivo como Administrador ^(botao direito ^> Executar como administrador^). & pause & exit /b 1)
HubFluxo.exe install
HubFluxo.exe start
echo.
echo Servico instalado. Ele inicia junto com o Windows.
echo Acesse pelo navegador: http://localhost:PORTA  (porta definida no config.ini)
pause
