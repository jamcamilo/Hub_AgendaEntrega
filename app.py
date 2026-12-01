"""
Agenda de Entregas — Flask App
===============================
Calendário de Ordens de Compra com integração SOAP Senior.

Uso:
    pip install -r requirements.txt
    python app.py
"""

import os
import secrets
import requests
import urllib3
from datetime import datetime
from flask import Flask, Response, redirect, render_template, jsonify, request, session
from soap_service import SeniorSoapService, SoapSettings

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)
# Chave secreta para criptografar a sessão (cookies assinados)
app.secret_key = os.environ.get("SECRET_KEY", secrets.token_hex(32))
# Cookie seguro: httponly impede acesso via JS, samesite protege contra CSRF
app.config.update(
    SESSION_COOKIE_HTTPONLY = True,
    SESSION_COOKIE_SAMESITE = "Lax",
    PERMANENT_SESSION_LIFETIME = 28800,  # 8 horas
)

# Endereco dos web services do Senior (pode ser trocado por variavel de ambiente / config.ini da versao local)
SENIOR_BASE_URL = os.environ.get("SENIOR_BASE_URL", "https://ocweb08s1p.seniorcloud.com.br:30991/g5-senior-services/").rstrip("/") + "/"
SOAP_ENDPOINT = SENIOR_BASE_URL + "sapiens_SyncSuply"

# Credenciais de serviço para o portal do fornecedor
# Configure aqui ou via variáveis de ambiente
SUPPLIER_SOAP_USER = os.environ.get("SUPPLIER_SOAP_USER", "agendador")
SUPPLIER_SOAP_PASS = os.environ.get("SUPPLIER_SOAP_PASS", "agendador")

# Instância global para manter debug info entre chamadas
_last_soap = None

def get_soap() -> SeniorSoapService:
    """Cria SoapService com credenciais da sessão do usuário."""
    global _last_soap
    user = session.get("soap_user", "")
    pwd  = session.get("soap_pass", "")
    _last_soap = SeniorSoapService(SoapSettings(
        endpoint   = SOAP_ENDPOINT,
        user       = user,
        password   = pwd,
        encryption = 0,
    ))
    return _last_soap


# ── Recursos liberados ─────────────────────────────────────
# HUB_RECURSOS = lista separada por virgula (ex.: "fluxo,cashflow"). Sem a variavel, tudo liberado.
# Recurso desligado: o card aparece desativado na tela inicial e as rotas dele sao recusadas.
RECURSOS = {
    "agenda":     ["/agenda", "/api/orders"],
    "fornecedor": ["/fornecedor", "/api/fornecedor"],
    "vendas":     ["/vendas", "/api/vendas"],
    "cashflow":   ["/cashflow", "/api/cashflow"],
    "fluxo":      ["/fluxo", "/api/fluxo"],
}
_rec_env = os.environ.get("HUB_RECURSOS")
RECURSOS_ATIVOS = (set(RECURSOS) if _rec_env is None
                   else {r.strip().lower() for r in _rec_env.split(",") if r.strip().lower() in RECURSOS})


def _recurso_da_rota(path):
    if path.startswith("/api/cashflow/saldos") and "fluxo" in RECURSOS_ATIVOS:
        return None                          # a tela do Fluxo usa a lista de empresas/filiais
    for rec, prefixos in RECURSOS.items():
        if any(path == p or path.startswith(p + "/") for p in prefixos):
            return rec
    return None


@app.before_request
def _bloquear_recurso():
    rec = _recurso_da_rota(request.path)
    if rec and rec not in RECURSOS_ATIVOS:
        if request.path.startswith("/api/"):
            return jsonify({"error": "Recurso não disponível nesta instalação."}), 403
        return redirect("/")


# ── Páginas ────────────────────────────────────────────────
@app.route("/")
def landing():
    return render_template("landing.html", ativos=RECURSOS_ATIVOS)

@app.route("/agenda")
def agenda():
    return render_template("index.html")

@app.route("/fornecedor")
def fornecedor():
    return render_template("fornecedor.html")

@app.route("/vendas")
def vendas():
    return render_template("vendas.html")

@app.route("/cashflow")
def cashflow():
    return render_template("cashflow.html")


# ── CashFlow API ──────────────────────────────────────
CF_ENDPOINTS = {
    "cashflow": SENIOR_BASE_URL + "sapiens_SyncFinancing",
    "saldos":   SENIOR_BASE_URL + "sapiens_Synccom.Senior.g5.co.mfi.tes.contas",
}

def cf_soap_call(endpoint, envelope):
    """SOAP call for CashFlow"""
    import time as _time
    start = _time.time()
    try:
        r = requests.post(endpoint, data=envelope.encode("utf-8"),
            headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '""'},
            verify=False, timeout=30)
        ms = int((_time.time() - start) * 1000)
        if r.status_code >= 400:
            return None, f"HTTP {r.status_code}"
        return r.text, None
    except Exception as ex:
        return None, str(ex)

@app.route("/api/cashflow/saldos", methods=["GET"])
def cf_saldos():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401
    user = session["soap_user"]
    pwd = session["soap_pass"]

    env = f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ser="http://services.senior.com.br">
<soapenv:Header/><soapenv:Body>
<ser:obterSaldo><user>{user}</user><password>{pwd}</password><encryption></encryption>
<parameters><flowInstanceID></flowInstanceID><flowName></flowName><indicePagina></indicePagina><limitePagina></limitePagina></parameters>
</ser:obterSaldo></soapenv:Body></soapenv:Envelope>"""

    text, err = cf_soap_call(CF_ENDPOINTS["saldos"], env)
    if err:
        return jsonify({"error": err}), 502

    import xml.etree.ElementTree as ET
    root = ET.fromstring(text)
    contas = []
    for el in root.iter():
        tag = el.tag.split('}')[-1] if '}' in el.tag else el.tag
        if tag != "extrato":
            continue
        def _g(t):
            for ch in el:
                ct = ch.tag.split('}')[-1] if '}' in ch.tag else ch.tag
                if ct.lower() == t.lower():
                    return (ch.text or "").strip()
            return ""
        try: saldo = float(_g("saldo") or 0)
        except: saldo = 0.0
        contas.append({
            "emp": _g("codigoEmpresa"), "fil": _g("codigoFilial"),
            "conta": _g("descricaoConta"), "numConta": _g("numeroConta"),
            "saldo": saldo, "empresa": _g("nomeEmpresa"), "filial": _g("nomeFilial"),
            "id": f"{_g('codigoEmpresa')}_{_g('codigoFilial')}_{_g('numeroConta')}".replace(" ","_"),
        })
    return jsonify({"contas": contas})

@app.route("/api/cashflow/fluxo", methods=["GET"])
def cf_fluxo():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401
    user = session["soap_user"]
    pwd = session["soap_pass"]
    dat_ini = request.args.get("datIni", "")
    dat_fim = request.args.get("datFim", "")

    soap = SeniorSoapService(SoapSettings(endpoint=CF_ENDPOINTS["cashflow"], user=user, password=pwd, encryption=0))
    dat_ini_br = soap._format_date_br(dat_ini) if dat_ini else ""
    dat_fim_br = soap._format_date_br(dat_fim) if dat_fim else ""

    env = f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ser="http://services.senior.com.br">
<soapenv:Header/><soapenv:Body>
<ser:RequestVlr><user>{user}</user><password>{pwd}</password><encryption></encryption>
<parameters><datIni>{dat_ini_br}</datIni><datFim>{dat_fim_br}</datFim>
<flowInstanceID></flowInstanceID><flowName></flowName></parameters>
</ser:RequestVlr></soapenv:Body></soapenv:Envelope>"""

    text, err = cf_soap_call(CF_ENDPOINTS["cashflow"], env)
    if err:
        return jsonify({"error": err}), 502

    import xml.etree.ElementTree as ET
    root = ET.fromstring(text)
    titulos = []
    for el in root.iter():
        tag = el.tag.split('}')[-1] if '}' in el.tag else el.tag
        if tag != "titulos":
            continue
        def _g(t):
            for ch in el:
                ct = ch.tag.split('}')[-1] if '}' in ch.tag else ch.tag
                if ct.lower() == t.lower():
                    return (ch.text or "").strip()
            return ""
        try: valor = float(_g("valor") or 0)
        except: valor = 0.0
        if valor == 0:
            continue
        tipo_raw = (_g("pagRec") or "").upper().strip()
        if tipo_raw not in ("PAG", "REC"):
            if any(x in tipo_raw for x in ("PAG","PG","CP","DES")): tipo_raw = "PAG"
            elif any(x in tipo_raw for x in ("REC","RC","CR","ENT")): tipo_raw = "REC"
        raw_vct = _g("vct")
        data_iso = ""
        data_br = raw_vct
        for fmt_str in ("%d/%m/%Y", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw_vct, fmt_str)
                data_iso = dt.strftime("%Y-%m-%d")
                data_br = dt.strftime("%d/%m/%Y")
                break
            except: continue

        titulos.append({
            "dataIso": data_iso, "dataBr": data_br,
            "tipo": tipo_raw, "valor": abs(valor),
            "nome": _g("nome"), "emp": _g("emp"), "fil": _g("fil"),
        })

    print(f"  [CASHFLOW] {len(titulos)} títulos parseados")
    return jsonify({"titulos": titulos})


# ── Fluxo de Caixa por Plano Financeiro (portas FluxoPlano/FluxoValores/FluxoDetalhe) ──
FX_ENDPOINT = CF_ENDPOINTS["cashflow"]          # sapiens_SyncFinancing
FX_TIMEOUT = int(os.environ.get("FLUXO_SOAP_TIMEOUT", "110"))   # abaixo do --timeout 120 do gunicorn

@app.route("/fluxo")
def fluxo():
    return render_template("fluxo.html")

def _fx_tag(el):
    return el.tag.split('}')[-1] if '}' in el.tag else el.tag

def _fx_campo(root, nome):
    """Primeiro campo simples (sem filhos) com esse nome."""
    for el in root.iter():
        if _fx_tag(el) == nome and len(el) == 0:
            return (el.text or "").strip()
    return ""

def _fx_lista(root, nome):
    """Linhas de uma lista de saída: cada uma vira dict campo -> texto."""
    linhas = []
    for el in root.iter():
        if _fx_tag(el) == nome and len(el) > 0:
            linhas.append({_fx_tag(ch): (ch.text or "").strip() for ch in el})
    return linhas

def _fx_num(v):
    try:
        return float(str(v).replace(",", ".")) if v not in (None, "") else 0.0
    except ValueError:
        return 0.0

def _fx_int(v):
    try:
        return int(float(str(v).replace(",", "."))) if v not in (None, "") else 0
    except ValueError:
        return 0

def _fx_iso(v):
    """Data do Senior (DD/MM/YYYY ou YYYY-MM-DD...) -> YYYY-MM-DD."""
    v = (v or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(v[:19] if "T" in v else v[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""

def _fx_br(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        return ""

def _fx_call(porta, params):
    """Chama uma porta do sapiens_SyncFinancing. params: lista de (campo, valor) ou ('ccos', [contas])."""
    from xml.sax.saxutils import escape as _x
    import xml.etree.ElementTree as ET
    user = session["soap_user"]
    pwd = session["soap_pass"]
    corpo = ""
    for k, v in params:
        if k == "ccos":
            corpo += "".join(f"<ccos><numCco>{_x(str(c))}</numCco></ccos>" for c in v)
        else:
            corpo += f"<{k}>{_x(str(v))}</{k}>"
    env = f"""<?xml version="1.0" encoding="UTF-8"?>
<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ser="http://services.senior.com.br">
<soapenv:Header/><soapenv:Body>
<ser:{porta}><user>{_x(user)}</user><password>{_x(pwd)}</password><encryption>0</encryption>
<parameters>{corpo}</parameters>
</ser:{porta}></soapenv:Body></soapenv:Envelope>"""
    try:
        r = requests.post(FX_ENDPOINT, data=env.encode("utf-8"),
                          headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '""'},
                          verify=False, timeout=FX_TIMEOUT)
    except requests.Timeout:
        return None, "O Senior demorou demais para responder. Reduza o período."
    except Exception as ex:
        return None, f"Falha ao chamar o Senior: {ex}"
    if r.status_code >= 400:
        return None, f"Senior respondeu HTTP {r.status_code}."
    try:
        root = ET.fromstring(r.text)
    except ET.ParseError:
        return None, "Resposta inválida do Senior."
    erro = _fx_campo(root, "erroExecucao")
    if erro:
        return None, erro
    if _fx_campo(root, "resultado").upper() == "ERRO":
        return None, _fx_campo(root, "retorno") or "O Senior devolveu ERRO."
    return root, None

def _fx_filtros():
    """Lê e valida os filtros comuns da query string."""
    emp = _fx_int(request.args.get("codEmp"))
    fil = _fx_int(request.args.get("codFil"))
    visao = (request.args.get("visao") or "R").upper()
    ini = request.args.get("datIni", "")
    fim = request.args.get("datFim", "")
    ccos = [c.strip() for c in (request.args.get("ccos") or "").split(",") if c.strip()]
    if emp <= 0:
        return None, "Selecione a empresa."
    if visao not in ("R", "P"):
        return None, "Visão inválida."
    if not _fx_br(ini) or not _fx_br(fim):
        return None, "Período inválido."
    return {"emp": emp, "fil": fil, "visao": visao, "ini": ini, "fim": fim, "ccos": ccos}, None

@app.route("/api/fluxo/plano", methods=["GET"])
def fx_plano():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401
    emp = _fx_int(request.args.get("codEmp"))
    if emp <= 0:
        return jsonify({"error": "Selecione a empresa."}), 400
    root, err = _fx_call("FluxoPlano", [("codEmp", emp)])
    if err:
        return jsonify({"error": err}), 502
    contas = [{
        "ctaFin": _fx_int(c.get("ctaFin")), "claFin": c.get("claFin", ""), "desCta": c.get("desCta", ""),
        "nivFin": _fx_int(c.get("nivFin")), "anaSin": c.get("anaSin", ""), "natFin": c.get("natFin", ""),
        "ctaPai": _fx_int(c.get("ctaPai")),
    } for c in _fx_lista(root, "contas")]
    return jsonify({"contas": contas})

@app.route("/api/fluxo/valores", methods=["GET"])
def fx_valores():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401
    f, err = _fx_filtros()
    if err:
        return jsonify({"error": err}), 400
    root, err = _fx_call("FluxoValores", [
        ("codEmp", f["emp"]), ("codFil", f["fil"]), ("visao", f["visao"]),
        ("datIni", _fx_br(f["ini"])), ("datFim", _fx_br(f["fim"])), ("ccos", f["ccos"])])
    if err:
        return jsonify({"error": err}), 502
    valores = [{
        "ctaFin": _fx_int(v.get("ctaFin")), "data": _fx_iso(v.get("datLan")), "origem": v.get("origem", ""),
        "tipLan": v.get("tipLan", ""), "valor": _fx_num(v.get("vlrLan")), "qtdDoc": _fx_int(v.get("qtdDoc")),
    } for v in _fx_lista(root, "valores")]
    return jsonify({"salIni": _fx_num(_fx_campo(root, "salIni")), "valores": valores,
                    "retorno": _fx_campo(root, "retorno")})

@app.route("/api/fluxo/detalhe", methods=["GET"])
def fx_detalhe():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401
    f, err = _fx_filtros()
    if err:
        return jsonify({"error": err}), 400
    cta = _fx_int(request.args.get("ctaFin"))
    root, err = _fx_call("FluxoDetalhe", [
        ("codEmp", f["emp"]), ("codFil", f["fil"]), ("visao", f["visao"]),
        ("datIni", _fx_br(f["ini"])), ("datFim", _fx_br(f["fim"])), ("ctaFin", cta), ("ccos", f["ccos"])])
    if err:
        return jsonify({"error": err}), 502
    docs = [{
        "origem": d.get("origem", ""), "tipLan": d.get("tipLan", ""), "data": _fx_iso(d.get("datDoc")),
        "codFil": _fx_int(d.get("codFil")), "numTit": d.get("numTit", ""), "codTpt": d.get("codTpt", ""),
        "codPar": _fx_int(d.get("codPar")), "nomPar": d.get("nomPar", ""), "numCco": d.get("numCco", ""),
        "seqBco": d.get("seqBco", ""), "codTns": d.get("codTns", ""), "hisDoc": d.get("hisDoc", ""),
        "valor": _fx_num(d.get("vlrDoc")),
    } for d in _fx_lista(root, "docs")]
    return jsonify({"docs": docs, "total": _fx_num(_fx_campo(root, "totDoc")),
                    "retorno": _fx_campo(root, "retorno")})


# ── Auth ───────────────────────────────────────────────────


@app.route("/api/fluxo/excel", methods=["POST"])
def fx_excel():
    """Recebe as linhas montadas na tela e devolve um .xlsx."""
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401
    import xlsx_export
    try:
        nome, conteudo = xlsx_export.gerar(request.get_json(silent=True))
    except xlsx_export.ErroExport as e:
        return jsonify({"error": str(e)}), 400
    return Response(conteudo, headers={"Content-Disposition": f'attachment; filename="{nome}"'},
                    mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# Chamada leve usada para validar o login, por recurso: (servico, porta, parametros).
# Usa o servico do primeiro recurso liberado, porque cada cliente publica servicos diferentes.
SONDAS_LOGIN = [
    ("fluxo",      "sapiens_SyncFinancing", "FluxoPlano", "<codEmp>0</codEmp>"),
    ("cashflow",   "sapiens_SyncFinancing", "RequestVlr", "<datIni>01/01/2000</datIni><datFim>01/01/2000</datFim>"),
    ("vendas",     "sapiens_SyncSales",     "Sales",      "<DAT_INI>01/01/2000</DAT_INI><DAT_FIM>01/01/2000</DAT_FIM>"),
    ("agenda",     "sapiens_SyncSuply",     "ListarOrdensResponse",
     "<cgcCpf>0</cgcCpf><datIni>01/01/2000</datIni><datFim>01/01/2000</datFim>"),
]
# Senha/usuario recusados: para na hora. Outras recusas (sem permissao no servico, servico inexistente)
# so impedem aquela sonda; tenta a do proximo recurso liberado.
PALAVRAS_CREDENCIAL = ("senha", "password", "autentica", "credencia", "desabilitad", "expirad", "unauthorized")


def _sonda_login(user, pwd, servico, porta, params):
    """Uma chamada de teste. Devolve ("ok"|"credencial"|"falha", detalhe)."""
    import re as _re
    from xml.sax.saxutils import escape as _x
    env = (f'<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
           f'xmlns:ser="http://services.senior.com.br"><soapenv:Header/><soapenv:Body><ser:{porta}>'
           f"<user>{_x(user)}</user><password>{_x(pwd)}</password><encryption>0</encryption>"
           f"<parameters>{params}</parameters></ser:{porta}></soapenv:Body></soapenv:Envelope>")
    try:
        r = requests.post(SENIOR_BASE_URL + servico, data=env.encode("utf-8"), verify=False, timeout=30,
                          headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '""'})
    except requests.Timeout:
        return "falha", "o Senior não respondeu a tempo"
    except Exception as ex:
        return "falha", f"não foi possível conectar ao Senior: {ex}"
    txt = r.text or ""
    m = (_re.search(r"<faultstring[^>]*>(.*?)</faultstring>", txt, _re.S | _re.I)
         or _re.search(r"<erroExecucao[^/>]*>([^<]+)</erroExecucao>", txt, _re.S | _re.I))
    msg = (m.group(1).strip() if m else "")
    if msg and any(p in msg.lower() for p in PALAVRAS_CREDENCIAL):
        return "credencial", msg
    if (r.status_code >= 400 or "Response>" not in txt
            or _re.search(r"permiss|acesso negado|modo de execu", msg, _re.I)):
        return "falha", f"{servico}/{porta}: {(msg or 'HTTP ' + str(r.status_code))[:150]}"
    return "ok", ""          # respondeu pelo servico (mesmo com erro de dados): credencial aceita


def _validar_login(user, pwd):
    """Devolve (ok, mensagem, http_status). So aceita quando um servico do Senior confirmou a credencial."""
    sondas = [s for s in SONDAS_LOGIN if s[0] in RECURSOS_ATIVOS] or SONDAS_LOGIN[-1:]
    falhas = []
    for _, servico, porta, params in sondas:
        res, det = _sonda_login(user, pwd, servico, porta, params)
        if res == "ok":
            return True, "", 200
        if res == "credencial":
            return False, "Usuário ou senha inválidos.", 401
        falhas.append(det)
    return False, "Não foi possível validar o login no Senior (" + "; ".join(falhas) + ").", 503


@app.route("/api/login", methods=["POST"])
def login():
    """
    Recebe user/password, valida via SOAP antes de armazenar na sessão.
    """
    data = request.get_json() or {}
    user = data.get("user", "").strip()
    pwd  = data.get("password", "").strip()

    if not user or not pwd:
        return jsonify({"ok": False, "error": "Usuário e senha são obrigatórios."}), 400

    # Valida no Senior ANTES de gravar na sessao. So aceita quando o Senior respondeu de fato.
    ok, erro, status = _validar_login(user, pwd)
    if not ok:
        print(f"  [LOGIN] Recusado user={user}: {erro[:200]}")
        return jsonify({"ok": False, "error": erro}), status

    # Armazena na sessão após validação
    session.permanent = True
    session["soap_user"] = user
    session["soap_pass"] = pwd

    return jsonify({"ok": True, "user": user})


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/session", methods=["GET"])
def check_session():
    """Verifica se há sessão ativa."""
    user = session.get("soap_user")
    if user:
        return jsonify({"logged": True, "user": user})
    return jsonify({"logged": False})


# ── API REST ──────────────────────────────────────────────
@app.route("/api/orders", methods=["GET"])
def get_orders():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401

    dat_ini = request.args.get("datIni", "")
    dat_fim = request.args.get("datFim", "")
    print(f"  [API] GET /api/orders → datIni={dat_ini!r}  datFim={dat_fim!r}  user={session.get('soap_user')}")

    soap = get_soap()
    try:
        orders = soap.listar_ordens(dat_ini, dat_fim)
        return jsonify([o.to_dict() for o in orders])
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/orders/save", methods=["POST"])
def save_changes():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401

    data    = request.get_json() or {}
    changes = data.get("changes", [])
    soap    = get_soap()

    results = []
    for ch in changes:
        oid       = ch.get("orderId", "")
        emp       = ch.get("emp", "")
        fil       = ch.get("fil", "")
        old_date  = ch.get("oldDate", "")
        new_date  = ch.get("newDate", "")
        chave_nfe  = ch.get("chaveNfe", "")
        observacao = ch.get("observacao", "")
        dist_oc    = ch.get("distOC", [])
        print(f"  [SAVE] OC={oid} emp={emp} fil={fil} dtAnt={old_date} dtNew={new_date} chaveNfe={chave_nfe!r} obs={observacao!r} distOC={len(dist_oc)} itens")
        if not oid or not new_date or not old_date:
            results.append({"orderId": oid, "ok": False, "error": "Dados inválidos"})
            continue
        try:
            soap.atualizar_data_entrega(oid, emp, fil, old_date, new_date, chave_nfe, observacao, dist_oc)
            results.append({"orderId": oid, "ok": True})
        except Exception as e:
            results.append({"orderId": oid, "ok": False, "error": str(e)})

    ok_count   = sum(1 for r in results if r["ok"])
    fail_count = sum(1 for r in results if not r["ok"])
    return jsonify({"results": results, "summary": {"ok": ok_count, "failed": fail_count}})

# ── Supplier Portal API ────────────────────────────────────
@app.route("/api/fornecedor/login", methods=["POST"])
def fornecedor_login():
    """
    Login do fornecedor: CPF/CNPJ como usuário, 5 primeiros dígitos como senha.
    """
    data = request.get_json() or {}
    documento = data.get("documento", "").strip()
    senha     = data.get("senha", "").strip()

    # Extrai só dígitos
    doc_digits = ''.join(c for c in documento if c.isdigit())

    if len(doc_digits) < 11:
        return jsonify({"ok": False, "error": "CPF deve ter 11 dígitos ou CNPJ 14 dígitos."}), 400

    # Valida: senha = 5 primeiros dígitos do documento
    expected = doc_digits[:5]
    if senha != expected:
        return jsonify({"ok": False, "error": "Senha incorreta."}), 401

    # Armazena na sessão
    session.permanent = True
    session["fornecedor_doc"] = doc_digits
    session["fornecedor_logged"] = True

    return jsonify({"ok": True, "documento": doc_digits})


@app.route("/api/fornecedor/session", methods=["GET"])
def fornecedor_session():
    if session.get("fornecedor_logged"):
        return jsonify({"logged": True, "documento": session.get("fornecedor_doc", "")})
    return jsonify({"logged": False})


@app.route("/api/fornecedor/logout", methods=["POST"])
def fornecedor_logout():
    session.pop("fornecedor_doc", None)
    session.pop("fornecedor_logged", None)
    return jsonify({"ok": True})


@app.route("/api/fornecedor/buscar", methods=["POST"])
def buscar_fornecedor():
    """Busca ordens abertas do fornecedor logado via SOAP."""
    if not session.get("fornecedor_logged"):
        return jsonify({"error": "Não autenticado."}), 401

    doc_digits = session.get("fornecedor_doc", "").lstrip('0')

    # Credencial de serviço para chamar SOAP
    user = SUPPLIER_SOAP_USER or session.get("soap_user", "")
    pwd  = SUPPLIER_SOAP_PASS or session.get("soap_pass", "")

    if not user:
        return jsonify({"error": "Credenciais de serviço não configuradas. Configure SUPPLIER_SOAP_USER e SUPPLIER_SOAP_PASS."}), 500

    soap = SeniorSoapService(SoapSettings(
        endpoint = SOAP_ENDPOINT, user = user, password = pwd, encryption = 0,
    ))

    try:
        from datetime import datetime
        dat_ini = f"{datetime.today().year}-01-01"
        dat_fim = "2050-12-31"

        print(f"  [FORNECEDOR] Buscando OCs para cgcCpf={doc_digits} de {dat_ini} a {dat_fim}")
        orders = soap.listar_ordens(dat_ini, dat_fim, cgc_cpf=doc_digits)

        # Debug: mostra resposta SOAP
        resp_text = soap.debug.last_response
        print(f"  [FORNECEDOR] Request SOAP:")
        print(f"  {soap.debug.last_request[:800]}")
        print(f"  [FORNECEDOR] Resposta ({len(resp_text)} chars): {resp_text[:1500]}")
        print(f"  [FORNECEDOR] {len(orders)} ordens parseadas")

        return jsonify({"orders": [o.to_dict() for o in orders], "total": len(orders)})
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/fornecedor/agendar", methods=["POST"])
def agendar_entrega():
    """
    Recebe agendamento de entrega do fornecedor.
    Por enquanto salva em memória; depois persistirá via webservice.
    """
    data = request.get_json() or {}
    agendamento = {
        "orderId":     data.get("orderId", ""),
        "dataEntrega": data.get("dataEntrega", ""),
        "horaEntrega": data.get("horaEntrega", ""),
        "chaveNfe":    data.get("chaveNfe", ""),
        "nomeMotorista": data.get("nomeMotorista", ""),
        "cpfMotorista":  data.get("cpfMotorista", ""),
        "placaVeiculo":  data.get("placaVeiculo", ""),
        "documento":     data.get("documento", ""),
    }

    # Validações
    if not agendamento["orderId"]:
        return jsonify({"ok": False, "error": "Ordem não informada."}), 400
    if not agendamento["dataEntrega"]:
        return jsonify({"ok": False, "error": "Data de entrega não informada."}), 400

    print(f"  [AGENDAMENTO] OC={agendamento['orderId']} data={agendamento['dataEntrega']} "
          f"hora={agendamento['horaEntrega']} NFe={agendamento['chaveNfe'][:20]}... "
          f"motorista={agendamento['nomeMotorista']} placa={agendamento['placaVeiculo']}")

    # TODO: Persistir via webservice no Senior
    return jsonify({"ok": True, "agendamento": agendamento})


# ── Sales Dashboard API ────────────────────────────────
SALES_ENDPOINT = SENIOR_BASE_URL + "sapiens_SyncSales"

@app.route("/api/vendas", methods=["GET"])
def get_vendas():
    if not session.get("soap_user"):
        return jsonify({"error": "Não autenticado."}), 401

    dat_ini = request.args.get("datIni", "")
    dat_fim = request.args.get("datFim", "")
    print(f"  [VENDAS] GET /api/vendas → datIni={dat_ini!r}  datFim={dat_fim!r}")

    soap = SeniorSoapService(SoapSettings(
        endpoint   = SALES_ENDPOINT,
        user       = session.get("soap_user", ""),
        password   = session.get("soap_pass", ""),
        encryption = 0,
    ))

    try:
        dat_ini_br = soap._format_date_br(dat_ini) if dat_ini else ""
        dat_fim_br = soap._format_date_br(dat_fim) if dat_fim else ""
        params = (
            f"<DAT_INI>{dat_ini_br}</DAT_INI>"
            f"<DAT_FIM>{dat_fim_br}</DAT_FIM>"
        )
        xml_text = soap._call("Sales", params)

        # Parse XML response
        import xml.etree.ElementTree as ET
        root = ET.fromstring(xml_text)
        registros = []
        for el in root.iter():
            tag = el.tag.split('}')[-1] if '}' in el.tag else el.tag
            if tag == "dados":
                def _get(t):
                    for ch in el:
                        ct = ch.tag.split('}')[-1] if '}' in ch.tag else ch.tag
                        if ct == t:
                            return (ch.text or "").strip()
                    return ""
                vlr_fin = 0.0
                vlr_liq = 0.0
                try: vlr_fin = float(_get("NVlrFin") or 0)
                except: pass
                try: vlr_liq = float(_get("NVlrLiq") or 0)
                except: pass
                registros.append({
                    "codPro":  _get("CCodPro"),
                    "desPro":  _get("CDesPro"),
                    "codFam":  _get("CCodFam"),
                    "desFam":  _get("CDesFam"),
                    "codOri":  _get("CCodOri"),
                    "desOri":  _get("CDesOri"),
                    "tnsPro":  _get("CTnsPro"),
                    "desTns":  _get("CDesTns"),
                    "nomCli":  _get("CNomCli"),
                    "codCli":  _get("NCodCli"),
                    "nomRep":  _get("CNomRep"),
                    "codRep":  _get("NCodRep"),
                    "datEmi":  _get("DDatEmi"),
                    "codEmp":  _get("NCodEmp"),
                    "codFil":  _get("NCodFil"),
                    "vlrFin":  vlr_fin,
                    "vlrLiq":  vlr_liq,
                })

        print(f"  [VENDAS] {len(registros)} registros parseados")
        return jsonify({"data": registros, "total": len(registros), "ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 502


@app.route("/api/debug", methods=["GET"])
def get_debug():
    if _last_soap is None:
        return jsonify({"lastRequest":"","lastResponse":"","lastError":"Nenhuma chamada realizada.","lastStatus":0,"lastMs":0})
    d = _last_soap.debug
    return jsonify({
        "lastRequest":  d.last_request,
        "lastResponse": d.last_response,
        "lastError":    d.last_error,
        "lastStatus":   d.last_status,
        "lastMs":       d.last_ms,
    })


# ── Iniciar ────────────────────────────────────────────────
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3000))
    print()
    print("  🚚 Agenda de Entregas — Flask + Senior SOAP")
    print("  ──────────────────────────────────────────────")
    print(f"  ✓ Abra no browser: http://localhost:{port}")
    print("  ✓ Ctrl+C para parar")
    print("  ──────────────────────────────────────────────")
    print()
    app.run(host="0.0.0.0", port=port, debug=True)
