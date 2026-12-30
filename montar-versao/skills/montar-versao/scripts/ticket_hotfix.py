import argparse, os, re
from datetime import date

import tracker_engage as engage

PROJETO, CAMPO = "PID", "Versão"
TIPO, PRIORIDADE, CAMPOS = "tarefa", "critica", {"Projeto": "Release e CI/CD"}
RESPONSAVEL = os.environ.get("PREPARAR_RESPONSAVEL", "Hugo_Freitas")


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
        saida += [f"Tickets no hotfix: {', '.join(sorted({engage.chave_atual(i) for i in todos}))}"]
    return "\n".join(saida).strip()


def ticket_do_dia(titulo):
    achados = [i for i in engage.buscar(PROJETO, titulo, limite=20) if i["summary"] == titulo]
    return engage.ticket(achados[0]["idReadable"]) if achados else None


def campos_do_novo(tag):
    return {**CAMPOS, CAMPO: tag} if tag in engage.valores(PROJETO, CAMPO) else dict(CAMPOS)


def main(argv=None, hoje=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--plano", action="store_true")
    ap.add_argument("ambiente", choices=("app", "insider"))
    ap.add_argument("imagem")
    ap.add_argument("tag")
    ap.add_argument("tickets", nargs="*")
    a = ap.parse_args(argv)
    titulo = f"Hotfix - {(hoje or date.today()):%d/%m}"
    existente = ticket_do_dia(titulo)
    desc = montar((existente or {}).get("description") or "", a.ambiente, a.imagem, a.tag, a.tickets)
    if existente:
        chave = existente["idReadable"]
        print(f"Ticket {chave} ({titulo}): atualizar descrição")
    else:
        campos = campos_do_novo(a.tag)
        print(f"Ticket {titulo}: criar no {PROJETO} para {RESPONSAVEL} ({', '.join(f'{k}: {v}' for k, v in campos.items())})")
    print("  " + desc.replace("\n", "\n  "))
    if a.plano:
        print("(plano: nada gravado)")
        return
    if existente:
        mudou = engage.por_descricao(chave, desc)
        print(f"Ticket {chave} ({titulo}) {'atualizado' if mudou else 'já estava em dia'}: {engage.link(chave)}")
        return
    chave = engage.criar(PROJETO, titulo, desc, TIPO, PRIORIDADE, RESPONSAVEL, campos)
    print(f"Ticket {chave} ({titulo}) criado: {engage.link(chave)}")


if __name__ == "__main__":
    main()
