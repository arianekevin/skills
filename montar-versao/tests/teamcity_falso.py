import re, urllib.parse

URL = "http://teamcity.teste"
AMBIENTE = {"TEAMCITY_URL": URL, "TEAMCITY_TOKEN": "token-do-teamcity", "TEAMCITY_ENV": "/nao/existe", "SEM_CONFERIR_AMBIENTE": ""}


class TeamCityFalso:
    def __init__(self):
        self.builds = []
        self.pedidos = []
        self.erro = None

    def build(self, tipo, ramo, revisao, status="SUCCESS", texto="Success", state="finished", **parametros):
        n = len(self.builds) + 1
        nova = {"id": n, "number": f"{ramo}-{n}", "branchName": ramo, "state": state, "status": status, "statusText": texto,
                "tipo": tipo, "properties": {"property": [{"name": k.replace("_", "."), "value": v} for k, v in parametros.items()]},
                "revisions": {"revision": [{"version": revisao}]}}
        if state == "finished":
            nova["finishDate"] = f"20261224T10{n:02d}00-0300"
        self.builds.insert(0, nova)
        return nova

    def responder(self, pedido):
        self.pedidos.append(pedido)
        if self.erro:
            raise self.erro
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(pedido.full_url).query)
        localizador = params["locator"][0]
        achadas = [b for b in self.builds if f"buildType:(id:{b['tipo']})" in localizador]
        ramo = re.search(r"branch:\(name:([^)]+)\)", localizador)
        if ramo:
            achadas = [b for b in achadas if b["branchName"] == ramo.group(1)]
        elif "branch:(default:any)" not in localizador:
            achadas = []
        if "status:SUCCESS" in localizador:
            achadas = [b for b in achadas if b["status"] == "SUCCESS"]
        if "state:finished" in localizador:
            achadas = [b for b in achadas if b["state"] == "finished"]
        return {"build": achadas}
