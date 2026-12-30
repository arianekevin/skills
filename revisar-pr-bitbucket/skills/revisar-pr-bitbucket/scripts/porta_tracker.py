import datetime, json, os, pathlib, re, sys

COMUM_PADRAO = "~/esteira/comum"
CHAVE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
RENOMEADOS = {"WEB": "NEC"}


class SemPorta(RuntimeError):
    pass


def projeto_atual(projeto):
    return RENOMEADOS.get(projeto, projeto)


def chave_atual(chave):
    projeto, hifen, numero = chave.partition("-")
    return projeto_atual(projeto) + hifen + numero


def chaves_equivalentes(chave):
    if not CHAVE.fullmatch(chave):
        return [chave]
    projeto, hifen, numero = chave_atual(chave).partition("-")
    antigos = [velho for velho, novo in RENOMEADOS.items() if novo == projeto]
    return [p + hifen + numero for p in (projeto, *antigos)]


def tickets_em(texto):
    return list(dict.fromkeys(chave_atual(c) for c in CHAVE.findall(texto)))


def comum():
    return pathlib.Path(os.environ.get("ESTEIRA_COMUM") or COMUM_PADRAO).expanduser()


def modulo():
    pasta = str(comum())
    if pasta not in sys.path:
        sys.path.append(pasta)
    try:
        from esteira_comum import tracker
    except ImportError as e:
        raise SemPorta(f"porta do tracker (esteira_comum) não encontrada em {pasta}; defina ESTEIRA_COMUM "
                       f"com a pasta de ~/esteira/comum ({e})") from None
    return tracker


def eh_recusa(erro):
    t = modulo()
    return isinstance(erro, (t.SomenteLeitura, t.SemPermissao, t.SemTokenDoBot, t.TicketNaoExiste))


_abertos = {}


def abrir(ensaio=False):
    if ensaio not in _abertos:
        _abertos[ensaio] = modulo().abrir(ensaio=ensaio)
    return _abertos[ensaio]


def em_ms(quando):
    if isinstance(quando, datetime.datetime):
        if quando.tzinfo is None:
            quando = quando.replace(tzinfo=datetime.timezone.utc)
        return int(quando.timestamp() * 1000)
    return quando


def valor_cru(valor):
    if valor is None or valor == "" or valor == []:
        return None
    if isinstance(valor, datetime.datetime):
        return em_ms(valor)
    if isinstance(valor, (list, tuple, set)):
        return [{"name": str(v)} for v in valor]
    if isinstance(valor, (int, float)):
        return valor
    return {"name": str(valor)}


def nome_da_pessoa(pessoa):
    return (pessoa.apelido or pessoa.nome or pessoa.id) if pessoa else None


def prioridade_youtrack(nivel):
    return {1: "1 - Urgente", 2: "2 - Alta", 3: "3 - Média", 4: "4 - Baixa"}.get(nivel)


def campos_crus(t):
    crus = {nome: valor_cru(v) for nome, v in (t.campos or {}).items()}
    da_porta = {"State": t.estado, "Priority": prioridade_youtrack(t.prioridade), "Type": t.tipo,
                "Assignee": nome_da_pessoa(t.responsavel), "Solicitante": t.solicitantes()}
    for nome, valor in da_porta.items():
        crus[nome] = valor_cru(valor) or crus.get(nome)
    return crus


def como_json(t, comentarios, link=None, tracker=None):
    return {"idReadable": t.chave, "summary": t.titulo, "description": t.descricao,
            "customFields": [{"name": n, "value": v} for n, v in campos_crus(t).items()],
            "comments": [{"text": c.texto, "created": em_ms(c.criado), "author": {"login": nome_da_pessoa(c.autor)}}
                         for c in comentarios],
            "resolved": em_ms(t.resolvido) if t.estado_resolvido else None,
            "tags": sorted(t.tags or []), "tracker": tracker, "link": link}


def linha(d):
    cf = {c["name"]: (c["value"] or {}).get("name") if isinstance(c["value"], dict) else c["value"]
          for c in d["customFields"]}
    txt = " ".join(c["text"] or "" for c in d["comments"])
    prs = sorted(set(re.findall(r"pull-requests/(\d+)", txt)))
    commits = sorted(set(re.findall(r"commits? `([0-9a-f]{7,40})`", txt)))
    return (f"{d['idReadable']} | {cf.get('Priority')} | {cf.get('State')} | PRs={','.join(prs) or '-'} | "
            f"commits={','.join(commits) or '-'} | {d['summary']}")


def registrar_pulado(ticket, decisao, erro):
    caminho = pathlib.Path(os.environ.get("REVISOR_PULADOS")
                           or pathlib.Path(os.environ.get("REVISOR_DIR") or "~/revisor") / "pulados-engage.jsonl").expanduser()
    nome, codigo = type(erro).__name__, getattr(erro, "codigo", None)
    try:
        vistos = {(d.get("ticket"), d.get("decisao"), d.get("erro"))
                  for d in map(json.loads, filter(str.strip, caminho.read_text().splitlines()))}
    except (OSError, ValueError):
        vistos = set()
    if (ticket, decisao, nome) in vistos:
        return
    try:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        with caminho.open("a") as f:
            f.write(json.dumps({"ticket": ticket, "projeto": ticket.split("-")[0], "decisao": decisao, "erro": nome,
                                "codigo": codigo, "origem": "revisor",
                                "em": datetime.datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False) + "\n")
    except OSError:
        pass
