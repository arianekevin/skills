import copy, io, json, pathlib, re, sys, urllib.error, urllib.parse
from unittest import mock

import teamcity_falso

PASTA = pathlib.Path(__file__).resolve().parent
FIXTURES = PASTA / "fixtures" / "engage"
SCRIPTS = PASTA.parent / "skills" / "montar-versao" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

URL = "http://engage.teste"
AMBIENTE = {"ENGAGE_URL": URL, "ENGAGE_TOKEN_ARI": "token-de-teste", "ENGAGE_ENV": "/nao/existe", "ENGAGE_TOKEN_BOT": "token-do-bot",
            **teamcity_falso.AMBIENTE}


def fixture(nome):
    return json.loads((FIXTURES / f"{nome}.json").read_text())


class Resposta:
    def __init__(self, corpo):
        self.corpo = corpo

    def read(self):
        return b"" if self.corpo is None else json.dumps(self.corpo).encode()

    def __enter__(self):
        return self

    def __exit__(self, *erro):
        return False


def erro_http(url, status, corpo, cabecalhos=None):
    return urllib.error.HTTPError(url, status, "erro", cabecalhos or {}, io.BytesIO(json.dumps(corpo).encode()))


class EngageFalso:
    def __init__(self, sem_admin=False):
        self.sem_admin = sem_admin
        self.chamadas = []
        self.teamcity = teamcity_falso.TeamCityFalso()
        self.tokens = {}
        self.forcadas = []
        self.criados = 0
        self.projetos = {k: fixture(f"projeto_{k.lower()}") for k in ("WEB", "PID", "FI", "DEL")}
        self.buscas = {"aptos": fixture("busca_aptos")["issues"],
                       "WEB": fixture("busca_versao_web")["issues"],
                       "PID": fixture("busca_versao_pid")["issues"]}
        self.detalhes = {}
        for nome in ("ticket_web31102", "ticket_pid2395", "ticket_web31099"):
            issue = fixture(nome)["issue"]
            self.detalhes[issue["key"]] = issue
        self.detalhes["WEB-31099"] = self.detalhes["DEL-2594"]
        self.atividades = {"WEB-31102": fixture("atividades_web31102")}

    def __enter__(self):
        self._ambiente = mock.patch.dict("os.environ", AMBIENTE)
        self._ambiente.start()
        import tracker_engage
        tracker_engage._projetos.clear()
        self._urlopen = mock.patch.object(tracker_engage.urllib.request, "urlopen", side_effect=self.responder)
        self._urlopen.start()
        self._dormir = mock.patch.object(tracker_engage.time, "sleep")
        self.dormir = self._dormir.start()
        return self

    def __exit__(self, *erro):
        self._dormir.stop()
        self._urlopen.stop()
        self._ambiente.stop()
        return False

    def compartilhar_valores(self, *projetos):
        opcoes = self._campo(projetos[0], "Versão")["options"]
        for chave_do_projeto in projetos[1:]:
            self._campo(chave_do_projeto, "Versão")["options"] = opcoes

    def escritas(self):
        return [c for c in self.chamadas if c[0] != "GET"]

    def caminhos(self, metodo="GET"):
        return [c[1] for c in self.chamadas if c[0] == metodo]

    def _campo(self, chave_do_projeto, nome):
        return next((f for f in self.projetos[chave_do_projeto]["project"]["fields"] if f["name"] == nome), None)

    def _detalhe(self, chave):
        if chave in self.detalhes:
            return self.detalhes[chave]
        da_busca = next((i for lista in self.buscas.values() for i in lista if i["key"] == chave), None)
        if not da_busca:
            return None
        detalhe = copy.deepcopy(da_busca)
        prefixo = chave.split("-")[0]
        detalhe["project"] = {"id": self.projetos[prefixo]["project"]["id"], "key": prefixo}
        detalhe["description"] = f"Descrição de {chave}"
        versao = next((f["value"] for f in da_busca.get("fieldValues") or [] if f["name"] == "Versão"), None)
        campo = self._campo(prefixo, "Versão")
        detalhe["fields"] = [{"id": campo["id"], "name": "Versão", "kind": "versao", "text": versao,
                              "value": next((o["id"] for o in campo["options"] if o["name"] == versao), None)}]
        self.detalhes[chave] = detalhe
        return detalhe

    def responder(self, pedido, timeout=None):
        if pedido.full_url.startswith(teamcity_falso.URL):
            return Resposta(self.teamcity.responder(pedido))
        partes = urllib.parse.urlsplit(pedido.full_url)
        caminho = partes.path.removeprefix("/api/tracker/")
        params = urllib.parse.parse_qs(partes.query)
        corpo = json.loads(pedido.data) if pedido.data else None
        metodo = pedido.get_method()
        self.chamadas.append((metodo, caminho, params, corpo))
        self.tokens[caminho] = pedido.get_header("Authorization")
        if self.forcadas:
            status, dados, cabecalhos = self.forcadas.pop(0)
            raise erro_http(pedido.full_url, status, dados, cabecalhos)
        segmentos = caminho.split("/")
        if metodo == "GET" and segmentos == ["projects"]:
            return Resposta({"projects": [{"key": k} for k in self.projetos]})
        if metodo == "GET" and segmentos[0] == "projects" and len(segmentos) == 2:
            return Resposta(self.projetos[segmentos[1]])
        if metodo == "GET" and segmentos[0] == "projects" and segmentos[2] == "issues":
            return self._busca(pedido.full_url, segmentos[1], params)
        if metodo == "GET" and segmentos[0] == "issues" and len(segmentos) == 2:
            detalhe = self._detalhe(segmentos[1])
            if not detalhe:
                raise erro_http(pedido.full_url, 404, {"error": True, "message": "Issue não encontrada"})
            return Resposta({"issue": detalhe})
        if metodo == "GET" and segmentos[0] == "issues" and segmentos[2] == "activities":
            return Resposta(self.atividades.get(segmentos[1], {"activities": []}))
        if metodo == "POST" and segmentos[0] == "issues" and segmentos[2] == "comments":
            self._registrar(segmentos[1], kind="comentario", body=corpo["body"])
            return Resposta({"comment": {"body": corpo["body"]}})
        if metodo == "POST" and segmentos[0] == "fields":
            return self._criar_valor(pedido.full_url, segmentos[1], corpo)
        if metodo == "PATCH" and segmentos[0] == "issues":
            return self._alterar(segmentos[1], corpo)
        if metodo == "POST" and segmentos[0] == "projects" and segmentos[2] == "issues":
            self.criados += 1
            return Resposta({"issue": {"key": f"{segmentos[1]}-{9000 + self.criados}"}})
        raise AssertionError(f"rota não simulada: {metodo} {caminho}")

    def _busca(self, url, chave_do_projeto, params):
        consulta = params["q"][0]
        limite, pagina = int(params["limite"][0]), int(params.get("pagina", ["1"])[0])
        if limite > 200:
            raise erro_http(url, 400, {"error": True, "message": "Dados inválidos: limite",
                                       "data": {"code": "entrada_invalida", "field": "limite"}})
        if consulta.startswith("estado:"):
            estados = re.findall(r"\{([^}]+)\}", consulta)
            achados = [i for i in self.buscas["aptos"]
                       if i["key"].split("-")[0] == chave_do_projeto and i["state"]["name"] in estados]
        elif consulta.startswith("Versão:"):
            versao, _, texto = consulta.split(":", 1)[1].strip().partition(" ")
            campo = self._campo(chave_do_projeto, "Versão")
            if not campo or versao not in [o["name"] for o in campo["options"]]:
                raise erro_http(url, 400, {"error": True, "message": f"“{versao}” não existe em Versão."})
            achados = [i for i in self.buscas.get(chave_do_projeto, [])
                       if any(f["value"] == versao for f in i["fieldValues"]) and texto.lower() in i["title"].lower()]
        else:
            achados = [i for i in self.buscas.get(chave_do_projeto, []) if consulta.lower() in i["title"].lower()]
        pedaco = achados[(pagina - 1) * limite: pagina * limite]
        return Resposta({"issues": pedaco, "total": len(achados), "pagina": pagina, "limite": limite,
                         "sortedByQuery": False})

    def _criar_valor(self, url, id_do_campo, corpo):
        if self.sem_admin:
            raise erro_http(url, 403, {"error": True, "statusCode": 403, "message": "Precisa ser admin do projeto",
                                       "data": {"code": "precisa_ser_admin"}})
        for dados in self.projetos.values():
            for campo in dados["project"]["fields"]:
                if campo["id"] == id_do_campo:
                    if any(o["name"] == corpo["name"] for o in campo["options"]):
                        raise erro_http(url, 409, {"error": True, "message": "Esse valor já existe nesse campo"})
                    opcao = {"id": f"opcao-{corpo['name']}-{id_do_campo[-4:]}", "name": corpo["name"], "color": None}
                    campo["options"].append(opcao)
                    return Resposta({"option": opcao})
        raise AssertionError(f"campo desconhecido: {id_do_campo}")

    def _registrar(self, chave, **atividade):
        self.atividades.setdefault(chave, {"activities": []})["activities"].append(atividade)

    def _alterar(self, chave, corpo):
        detalhe = self._detalhe(chave)
        if "stateId" in corpo:
            estados = self.projetos[chave.split("-")[0]]["project"]["states"]
            para = next(e["name"] for e in estados if e["id"] == corpo["stateId"])
            self._registrar(chave, kind="mudanca_estado", meta={"campo": "estado", "de": detalhe["state"]["name"], "para": para})
            detalhe["state"] = {"name": para}
            for achado in (i for lista in self.buscas.values() for i in lista if i["key"] == chave):
                achado["state"] = {"name": para}
        if "description" in corpo:
            detalhe["description"] = corpo["description"]
        if "assigneeId" in corpo:
            pessoa = next(p for dados in self.projetos.values() for p in dados["people"] if p["id"] == corpo["assigneeId"])
            detalhe["assignee"] = {"id": pessoa["id"], "name": pessoa["name"]}
        for id_do_campo, id_do_valor in (corpo.get("fields") or {}).items():
            campo = next(f for dados in self.projetos.values() for f in dados["project"]["fields"] if f["id"] == id_do_campo)
            nome = next(o["name"] for o in campo["options"] if o["id"] == id_do_valor)
            existente = next((f for f in detalhe["fields"] if f["id"] == id_do_campo), None)
            if existente:
                existente.update(value=id_do_valor, text=nome)
            else:
                detalhe["fields"].append({"id": id_do_campo, "name": campo["name"], "value": id_do_valor, "text": nome})
        return Resposta({"issue": detalhe})
