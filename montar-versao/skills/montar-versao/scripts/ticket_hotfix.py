import json, os, re, sys, urllib.request, urllib.parse
from datetime import date

YT = os.environ.get("YOUTRACK_URL", "https://nectar.myjetbrains.com/youtrack").rstrip("/")
TOKEN = os.environ.get("YOUTRACK_API_TOKEN")
PID = "0-18"


def api(path, params=None, method="GET", body=None):
    url = f"{YT}/api/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def campo(nome, tipo, valor):
    return {"name": nome, "$type": tipo, "value": valor}


def secao_linhas(desc, secao):
    m = re.search(rf"^--- {secao} ---\n(.*?)(?=^--- |\Z)", desc, re.S | re.M)
    return [l for l in m.group(1).split("\n") if l.strip()] if m else []


def montar(desc_atual, ambiente, imagem, tag, tickets):
    app = secao_linhas(desc_atual, "App")
    ins = secao_linhas(desc_atual, "Insider")
    alvo = app if ambiente == "app" else ins
    todos = set(tickets)
    for l in app + ins + [x for x in desc_atual.split("\n") if x.startswith("Tickets no hotfix")]:
        if l.startswith("Tickets no hotfix"):
            todos |= set(re.findall(r"[A-Z]+-\d+", l))
    app[:] = [l for l in app if not l.startswith("Tickets no hotfix")]
    ins[:] = [l for l in ins if not l.startswith("Tickets no hotfix")]
    alvo[:] = [l for l in alvo if not l.startswith(f"{imagem}:")]
    alvo.append(f"{imagem}: {tag}")
    alvo.sort(key=lambda l: (not l.startswith("Imagem do crm"), l))
    saida = []
    if app:
        saida += ["--- App ---"] + app + [""]
    if ins:
        saida += ["--- Insider ---"] + ins
    if todos:
        saida += [f"Tickets no hotfix: {', '.join(sorted(todos))}"]
    return "\n".join(saida).strip()


def main():
    if not TOKEN:
        sys.exit("YOUTRACK_API_TOKEN não está no ambiente")
    ambiente, imagem, tag = sys.argv[1], sys.argv[2], sys.argv[3]
    tickets = sys.argv[4:]
    hoje = date.today()
    titulo = f"Hotfix - {hoje:%d/%m}"
    achados = api("issues", {"query": f'project: PID summary: "{titulo}"', "fields": "idReadable,summary,description", "$top": 5})
    achados = [i for i in achados if i["summary"] == titulo]
    if achados:
        pid = achados[0]["idReadable"]
        desc = montar(achados[0].get("description") or "", ambiente, imagem, tag, tickets)
        api(f"issues/{pid}", {"fields": "idReadable"}, "POST", {"description": desc})
        print(f"Ticket {pid} ({titulo}) atualizado")
        return
    desc = montar("", ambiente, imagem, tag, tickets)
    novo = api("issues", {"fields": "idReadable"}, "POST", {
        "project": {"id": PID}, "summary": titulo, "description": desc,
        "customFields": [
            campo("Type", "SingleEnumIssueCustomField", {"name": "Rotina"}),
            campo("Responsável", "SingleUserIssueCustomField", {"login": "Hugo_Freitas"}),
            campo("Projeto", "SingleEnumIssueCustomField", {"name": "Release e CI/CD"}),
            campo("Priority", "SingleEnumIssueCustomField", {"name": "1 - Urgente"}),
        ]})
    print(f"Ticket {novo['idReadable']} ({titulo}) criado: {YT}/issue/{novo['idReadable']}")


main()
