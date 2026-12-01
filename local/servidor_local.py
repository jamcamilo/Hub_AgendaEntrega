"""HubFluxo - versao local (cliente unico) do Hub, para rodar num servidor Windows.

Uso (o .exe gerado pelo PyInstaller aceita os mesmos comandos):
    HubFluxo.exe console            roda na janela (teste); Ctrl+C para parar
    HubFluxo.exe install            instala o servico do Windows (como administrador)
    HubFluxo.exe start | stop       inicia / para o servico
    HubFluxo.exe remove             remove o servico

A configuracao fica em config.ini, na mesma pasta do .exe.
"""
import configparser
import logging
import os
import secrets
import sys
import threading

NOME_SERVICO = "HubFluxo"
TITULO_SERVICO = "HUB Senior - Fluxo de Caixa"


def pasta_base():
    """Pasta do .exe (ou deste script, quando roda pelo Python)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


BASE = pasta_base()
ARQ_CONFIG = os.path.join(BASE, "config.ini")
ARQ_CHAVE = os.path.join(BASE, "chave_sessao.txt")
ARQ_LOG = os.path.join(BASE, "hubfluxo.log")

CONFIG_PADRAO = """[senior]
; Endereco dos web services do Senior, ate /g5-senior-services/
endereco = https://servidor-senior:8443/g5-senior-services/
; Tempo limite das consultas ao Senior, em segundos
tempo_limite = 110

[servidor]
; Porta em que o HUB atende os navegadores (http://este-servidor:porta)
porta = 18080
; 0.0.0.0 = aceita acesso da rede; 127.0.0.1 = so deste servidor
endereco = 0.0.0.0
; Conexoes atendidas ao mesmo tempo
threads = 8

[fornecedor]
; Usuario do Senior usado pelo Portal do Fornecedor (deixe em branco se nao usar)
usuario =
senha =

[recursos]
; sim = liberado; nao = aparece desativado na tela inicial e fica bloqueado
fluxo = sim
cashflow = nao
vendas = nao
agenda = nao
fornecedor = nao
"""


def ler_config():
    if not os.path.exists(ARQ_CONFIG):
        with open(ARQ_CONFIG, "w", encoding="utf-8") as f:
            f.write(CONFIG_PADRAO)
    cp = configparser.ConfigParser(inline_comment_prefixes=(";",))
    cp.read(ARQ_CONFIG, encoding="utf-8")
    return cp


def chave_sessao():
    """Chave fixa por instalacao: reiniciar o servico nao derruba quem esta logado."""
    if os.path.exists(ARQ_CHAVE):
        with open(ARQ_CHAVE, encoding="utf-8") as f:
            k = f.read().strip()
        if len(k) >= 32:
            return k
    k = secrets.token_hex(32)
    with open(ARQ_CHAVE, "w", encoding="utf-8") as f:
        f.write(k)
    return k


def preparar_ambiente(cp):
    os.environ["SENIOR_BASE_URL"] = cp.get("senior", "endereco", fallback="").strip()
    os.environ["FLUXO_SOAP_TIMEOUT"] = str(cp.getint("senior", "tempo_limite", fallback=110))
    os.environ["SECRET_KEY"] = chave_sessao()
    if cp.has_section("recursos"):     # sem a secao: tudo liberado
        sim = {"sim", "s", "1", "true", "yes", "on"}
        os.environ["HUB_RECURSOS"] = ",".join(k for k, v in cp.items("recursos") if v.strip().lower() in sim)
    usu = cp.get("fornecedor", "usuario", fallback="").strip()
    if usu:
        os.environ["SUPPLIER_SOAP_USER"] = usu
        os.environ["SUPPLIER_SOAP_PASS"] = cp.get("fornecedor", "senha", fallback="")


def configurar_log():
    logging.basicConfig(filename=ARQ_LOG, level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return logging.getLogger("hubfluxo")


def criar_servidor():
    """Monta o servidor waitress (sem iniciar o loop)."""
    cp = ler_config()
    preparar_ambiente(cp)
    log = configurar_log()
    from waitress.server import create_server
    import app as aplicacao                       # importa depois de preparar o ambiente
    host = cp.get("servidor", "endereco", fallback="0.0.0.0")
    porta = cp.getint("servidor", "porta", fallback=18080)
    srv = create_server(aplicacao.app, host=host, port=porta,
                        threads=cp.getint("servidor", "threads", fallback=8),
                        channel_timeout=cp.getint("senior", "tempo_limite", fallback=110) + 30)
    log.info("HubFluxo em http://%s:%s  Senior: %s  Recursos: %s", host, porta, os.environ["SENIOR_BASE_URL"],
             os.environ.get("HUB_RECURSOS", "todos"))
    return srv, host, porta


def rodar_console():
    srv, host, porta = criar_servidor()
    print()
    print("  HUB Senior - Fluxo de Caixa (versao local)")
    print(f"  Senior:   {os.environ['SENIOR_BASE_URL']}")
    print(f"  Acesse:   http://localhost:{porta}  (ou pelo nome/IP deste servidor)")
    print(f"  Recursos: {os.environ.get('HUB_RECURSOS', 'todos')}")
    print(f"  Config:   {ARQ_CONFIG}")
    print("  Ctrl+C para parar")
    print()
    try:
        srv.run()
    except KeyboardInterrupt:
        pass


# ── Servico do Windows ──────────────────────────────────────────
try:
    import servicemanager
    import win32event
    import win32service
    import win32serviceutil

    class ServicoHub(win32serviceutil.ServiceFramework):
        _svc_name_ = NOME_SERVICO
        _svc_display_name_ = TITULO_SERVICO
        _svc_description_ = "Fluxo de Caixa e demais telas do HUB, ligados ao ERP Senior."

        def __init__(self, args):
            super().__init__(args)
            self.parar = win32event.CreateEvent(None, 0, 0, None)
            self.srv = None

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            if self.srv:
                self.srv.close()
            win32event.SetEvent(self.parar)

        def SvcDoRun(self):
            try:
                self.srv, _, _ = criar_servidor()
                t = threading.Thread(target=self.srv.run, daemon=True)
                t.start()
                servicemanager.LogInfoMsg(f"{NOME_SERVICO} iniciado")
                win32event.WaitForSingleObject(self.parar, win32event.INFINITE)
            except Exception:
                logging.getLogger("hubfluxo").exception("Falha no servico")
                raise
except ImportError:          # sem pywin32: so o modo console
    ServicoHub = None


def main():
    args = sys.argv[1:]
    if args[:1] == ["console"]:
        rodar_console()
        return
    if ServicoHub is None:
        print("pywin32 nao disponivel: use 'console'.")
        sys.exit(1)
    if not args:                         # chamado pelo Gerenciador de Servicos
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(ServicoHub)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        if args[0] == "install" and "--startup" not in args:
            sys.argv.insert(1, "--startup=auto")     # inicia junto com o Windows
        win32serviceutil.HandleCommandLine(ServicoHub)


if __name__ == "__main__":
    main()
