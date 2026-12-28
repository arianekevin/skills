import datetime, json, os, sys, time, urllib.error, urllib.parse, urllib.request

ARQUIVO_DE_CREDENCIAIS = "~/.config/youtrack/env.engage"
URL_PADRAO = "https://engage.nectarcrm.com.br"
LIMITE_POR_PAGINA = 200
TENTATIVAS_EM_429 = 3
ESPERA_MAXIMA = 180
CODIGOS_SEM_ADMIN = ("precisa_ser_admin",)
LISTA_DE_PROJETOS = "*"

_projetos = {}


class ErroEngage(Exception):
    def __init__(self, status, codigo, mensagem):
        super().__init__(f"HTTP {status}: {mensagem}")
        self.status, self.codigo, self.mensagem = status, codigo, mensagem


class PrecisaSerAdmin(Exception):
    def __init__(self, projeto_chave, mensagem):
        super().__init__(f"{projeto_chave}: {mensagem}")
        self.projeto = projeto_chave


def arquivo_de_credenciais():
    return os.path.expanduser(os.environ.get("ENGAGE_ENV", ARQUIVO_DE_CREDENCIAIS))


def ler_credenciais_de(caminho):
    valores = {}
    if not os.path.exists(caminho):
        return valores
    with open(caminho) as arquivo:
        for linha in arquivo:
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            nome, _, valor = linha.removeprefix("export ").partition("=")
            valores[nome.strip()] = valor.strip().strip("'\"")
    return valores


def credenciais():
    url, token = os.environ.get("ENGAGE_URL"), os.environ.get("ENGAGE_TOKEN_ARI")
    if not (url and token):
        do_arquivo = ler_credenciais_de(arquivo_de_credenciais())
        url = url or do_arquivo.get("ENGAGE_URL") or URL_PADRAO
        token = token or do_arquivo.get("ENGAGE_TOKEN_ARI")
    if not token:
        sair(f"ENGAGE_TOKEN_ARI não está no ambiente nem em {arquivo_de_credenciais()}", 2)
    return url.rstrip("/"), token


def token_do_bot():
    return os.environ.get("ENGAGE_TOKEN_BOT") or ler_credenciais_de(arquivo_de_credenciais()).get("ENGAGE_TOKEN_BOT")


def sair(mensagem, codigo):
    print(f"ERRO: {mensagem}", file=sys.stderr)
    sys.exit(codigo)


def _corpo_do_erro(e):
    bruto = e.read()[:2000].decode(errors="replace")
    e.close()
    try:
        dados = json.loads(bruto)
    except ValueError:
        return None, bruto[:300]
    extra = dados.get("data") if isinstance(dados.get("data"), dict) else {}
    codigo = extra.get("code") or dados.get("code")
    mensagem = dados.get("message") or dados.get("statusMessage") or bruto[:300]
    return codigo, mensagem


def chamar(caminho, params=None, metodo="GET", corpo=None, outro_token=None):
    url, token = credenciais()
    endereco = f"{url}/api/tracker/{caminho}"
    if params:
        endereco += "?" + urllib.parse.urlencode(params, doseq=True)
    cabecalhos = {"Accept": "application/json", "Authorization": f"Bearer {outro_token or token}"}
    dados = None
    if corpo is not None:
        cabecalhos["Content-Type"] = "application/json"
        dados = json.dumps(corpo).encode()
    for tentativa in range(TENTATIVAS_EM_429 + 1):
        pedido = urllib.request.Request(endereco, method=metodo, data=dados, headers=cabecalhos)
        try:
            with urllib.request.urlopen(pedido, timeout=60) as resposta:
                bruto = resposta.read()
                return json.loads(bruto) if bruto else None
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativa < TENTATIVAS_EM_429:
                espera = min(int(e.headers.get("Retry-After") or 30 * (tentativa + 1)), ESPERA_MAXIMA)
                e.close()
                print(f"429 em {caminho}: esperando {espera}s", file=sys.stderr)
                time.sleep(espera)
                continue
            codigo, mensagem = _corpo_do_erro(e)
            raise ErroEngage(e.code, codigo, mensagem)


def pedir(caminho, params=None, metodo="GET", corpo=None, outro_token=None):
    try:
        return chamar(caminho, params, metodo, corpo, outro_token)
    except ErroEngage as e:
        sair(f"Engage: {metodo} {caminho} → HTTP {e.status}: {e.mensagem}", 4)


def link(chave):
    return f"{URL_PADRAO}/admin/tracker/issues?issue={chave}"


def projetos():
    if LISTA_DE_PROJETOS not in _projetos:
        _projetos[LISTA_DE_PROJETOS] = [p["key"] for p in pedir("projects").get("projects") or []]
    return _projetos[LISTA_DE_PROJETOS]


def projeto(chave_do_projeto):
    if chave_do_projeto not in _projetos:
        _projetos[chave_do_projeto] = pedir(f"projects/{chave_do_projeto}")
    return _projetos[chave_do_projeto]


def esquecer_projeto(chave_do_projeto):
    _projetos.pop(chave_do_projeto, None)


def campo_do_projeto(chave_do_projeto, nome):
    return next((f for f in projeto(chave_do_projeto)["project"].get("fields") or [] if f["name"] == nome), None)


def valores(chave_do_projeto, campo="Versão"):
    definicao = campo_do_projeto(chave_do_projeto, campo)
    return [o["name"] for o in (definicao or {}).get("options") or []]


def _milissegundos(iso):
    if not iso:
        return None
    return int(datetime.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def _campos_no_formato_antigo(estado, pares):
    campos = [{"name": "State", "value": {"name": estado}}]
    for nome, valor in pares:
        campos.append({"name": nome, "value": {"name": valor} if valor is not None else None})
    return campos


def _da_busca(issue):
    pares = [(f["name"], f.get("value")) for f in issue.get("fieldValues") or []]
    return {"idReadable": issue["key"], "summary": issue.get("title") or "", "description": issue.get("description"),
            "customFields": _campos_no_formato_antigo((issue.get("state") or {}).get("name"), pares),
            "comments": [], "updated": _milissegundos(issue.get("updatedAt")), "updatedAt": issue.get("updatedAt"),
            "tipo": issue.get("type"), "responsavel": (issue.get("assignee") or {}).get("name"),
            "tags": [tag["name"] for tag in issue.get("tags") or []]}


def _do_detalhe(issue):
    pares = [(f["name"], f.get("text")) for f in issue.get("fields") or []]
    return {"idReadable": issue["key"], "summary": issue.get("title") or "", "description": issue.get("description"),
            "customFields": _campos_no_formato_antigo((issue.get("state") or {}).get("name"), pares),
            "comments": [], "updated": _milissegundos(issue.get("updatedAt")), "updatedAt": issue.get("updatedAt"),
            "projeto": (issue.get("project") or {}).get("key")}


def buscar(chave_do_projeto, consulta, campos=("Versão",), limite=500):
    achados, pagina = [], 1
    while len(achados) < limite:
        por_pagina = min(LIMITE_POR_PAGINA, limite - len(achados))
        resposta = pedir(f"projects/{chave_do_projeto}/issues",
                         {"q": consulta, "campos": list(campos), "limite": por_pagina, "pagina": pagina})
        lote = resposta.get("issues") or []
        achados += [_da_busca(i) for i in lote]
        if not lote or len(lote) < por_pagina or len(achados) >= (resposta.get("total") or 0):
            break
        pagina += 1
    return achados[:limite]


def _detalhe_bruto(chave):
    return pedir(f"issues/{chave}")["issue"]


def achar(chave):
    try:
        return _do_detalhe(chamar(f"issues/{chave}")["issue"])
    except ErroEngage as e:
        if e.status == 404:
            return None
        sair(f"Engage: GET issues/{chave} → HTTP {e.status}: {e.mensagem}", 4)


def atividades(chave):
    return pedir(f"issues/{chave}/activities").get("activities") or []


def ticket(chave, comentarios=False):
    convertido = _do_detalhe(_detalhe_bruto(chave))
    if comentarios:
        convertido["comments"] = [{"text": a.get("body") or ""} for a in atividades(convertido["idReadable"])
                                  if a.get("kind") == "comentario"]
    return convertido


def _opcao(chave_do_projeto, nome_do_campo, valor):
    definicao = campo_do_projeto(chave_do_projeto, nome_do_campo)
    if not definicao:
        sair(f"Engage: projeto {chave_do_projeto} não tem o campo {nome_do_campo}", 4)
    opcao = next((o for o in definicao.get("options") or [] if o["name"] == valor), None)
    if not opcao:
        sair(f"Engage: {nome_do_campo} do projeto {chave_do_projeto} não tem o valor {valor}", 4)
    return definicao["id"], opcao["id"]


def criar_valor(chave_do_projeto, valor, campo="Versão"):
    if valor in valores(chave_do_projeto, campo):
        return False
    definicao = campo_do_projeto(chave_do_projeto, campo)
    if not definicao:
        sair(f"Engage: projeto {chave_do_projeto} não tem o campo {campo}", 4)
    try:
        chamar(f"fields/{definicao['id']}/options", metodo="POST", corpo={"name": valor})
    except ErroEngage as e:
        if e.status == 403 and str(e.codigo or e.mensagem).startswith(CODIGOS_SEM_ADMIN):
            raise PrecisaSerAdmin(chave_do_projeto, e.mensagem)
        if e.status == 409:
            esquecer_projeto(chave_do_projeto)
            if valor in valores(chave_do_projeto, campo):
                return False
        sair(f"Engage: POST fields/{definicao['id']}/options → HTTP {e.status}: {e.mensagem}", 4)
    esquecer_projeto(chave_do_projeto)
    return True


def por_campo(chave, nome, valor):
    atual = _detalhe_bruto(chave)
    if any(f["name"] == nome and f.get("text") == valor for f in atual.get("fields") or []):
        return False
    id_do_campo, id_do_valor = _opcao(atual["project"]["key"], nome, valor)
    pedir(f"issues/{atual['key']}", metodo="PATCH", corpo={"fields": {id_do_campo: id_do_valor}})
    return True


def por_responsavel(chave, responsavel):
    atual = _detalhe_bruto(chave)
    if atual.get("assignee"):
        return False
    pedir(f"issues/{atual['key']}", metodo="PATCH",
          corpo={"assigneeId": id_da_pessoa(atual["project"]["key"], responsavel)})
    return True


def por_descricao(chave, texto):
    atual = _detalhe_bruto(chave)
    if (atual.get("description") or "") == texto:
        return False
    pedir(f"issues/{atual['key']}", metodo="PATCH", corpo={"description": texto})
    return True


def _normalizar_pessoa(texto):
    return (texto or "").lower().replace("_", ".").replace(" ", ".")


def id_da_pessoa(chave_do_projeto, responsavel):
    procurado = _normalizar_pessoa(responsavel)
    for pessoa in projeto(chave_do_projeto).get("people") or []:
        apelidos = {_normalizar_pessoa(pessoa.get("name")), _normalizar_pessoa((pessoa.get("email") or "").split("@")[0]),
                    _normalizar_pessoa(pessoa.get("email"))}
        if procurado in apelidos:
            return pessoa["id"]
    sair(f"Engage: {responsavel} não está entre as pessoas do projeto {chave_do_projeto}", 4)


def id_do_estado(chave_do_projeto, nome):
    estado = next((s for s in projeto(chave_do_projeto)["project"].get("states") or [] if s["name"] == nome), None)
    if not estado:
        sair(f"Engage: projeto {chave_do_projeto} não tem o estado {nome}", 4)
    return estado["id"]


def por_estado(chave, de, para):
    atual = _detalhe_bruto(chave)
    if (atual.get("state") or {}).get("name") != de:
        return False
    pedir(f"issues/{atual['key']}", metodo="PATCH", corpo={"stateId": id_do_estado(atual["project"]["key"], para)})
    return True


def comentar(chave, texto):
    pedir(f"issues/{chave}/comments", metodo="POST", corpo={"body": texto}, outro_token=token_do_bot())


def criar(chave_do_projeto, titulo, descricao, tipo, prioridade, responsavel, campos, estado=None):
    corpo = {"title": titulo, "description": descricao, "type": tipo, "priority": prioridade,
             "assigneeId": id_da_pessoa(chave_do_projeto, responsavel),
             "fields": dict(_opcao(chave_do_projeto, nome, valor) for nome, valor in campos.items())}
    if estado:
        corpo["stateId"] = id_do_estado(chave_do_projeto, estado)
    resposta = pedir(f"projects/{chave_do_projeto}/issues", metodo="POST", corpo=corpo) or {}
    return (resposta.get("issue") or resposta).get("key")
