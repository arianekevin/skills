#!/usr/bin/env python3
"""Prepara no Engage a próxima versão principal do nectarcrm (e a acerta na montagem).

  preparar.py --versao vYY.T.NNN [--plano] [--montagem]

1. Cria o valor <versão> no campo "Versão" do WEB e do PID (cada projeto tem o seu).
2. Acha os tickets em qualquer estado não encerrado (inclusive Reprovado) que têm commit na
   alpha ainda fora da última versão, no nectarcrm ou num serviço que
   sobe junto (sparknectarbi, automation-flow). Põe a versão no campo "Versão" deles.
   Serviço com commit no ramo de teste que a última principal dele não tem entra na versão
   mesmo sem ticket: a versão leva tudo que foi commitado. Projeto "fora" não.
3. Cria (ou atualiza, se já existe) o ticket de versão no PID para o Hugo:
   "Versão - DD/MM", com DD/MM = a segunda mais próxima que não acabou (hoje, se for segunda).
   A linha "App" sai com a versão que está no insider hoje (a mais recente da principal
   anterior, com hotfix), já no preparo, e é refeita a cada rodada (preparo e montagem).

4. --outros-material imprime em JSON os commits da versão sem ticket nela (LAT, DEL, sem
   ticket...). --outros <json> recebe o agrupamento em seções que o agente faz e cria ou
   atualiza no WEB os tickets "Outros ajustes - <seções>". Ticket que
   junta seções vai até $OUTROS_LIMITE itens (8). --manter <IDs>: ticket com Versão de outra
   linha fica nela e sai desta.

--plano mostra tudo e não grava nada. Rodar de novo é seguro: o que já está feito fica.

Ambiente: $ENGAGE_URL + $ENGAGE_TOKEN_ARI (ou ~/.config/youtrack/env.engage), $BITBUCKET_EMAIL + $BITBUCKET_API_TOKEN (ou
$BITBUCKET_ACCESS_TOKEN). Repositórios: $REPO (nectarcrm, padrão: o diretório atual) e
$SERVICOS ("caminho:rótulo ..."; padrão sparknectarbi:BI3 e automation-flow:automation-flow,
irmãos do nectarcrm). $SEM_TICKET ("DEL-2594 ..."): tickets que ficam fora desta versão a pedido
(não ganham Versão nem pedem o valor no projeto deles). Saída: 0 ok · 2 uso/validação · 4 falha de API · 5 projeto a confirmar (nada gravado).
"""
import argparse, base64, concurrent.futures, datetime, hashlib, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request

import ambiente
import tracker_engage as engage

BB = "https://api.bitbucket.org/2.0/repositories"
PROJETOS_FORA_DO_ENGAGE = ("IN",)
PREFIXOS_QUE_NAO_SAO_TICKET = ("UTF", "SHA", "ISO")
PROJETO_DA_VERSAO = "PID"
DIAS_DE_APTO = 90
ESTADO = "Apto para teste"
ESTADO_SEM_BUILD = "Commit feito"
ESTADOS_DA_BUSCA = (ESTADO, "Aprovado")
ESTADOS_DE_VALIDACAO = ("Commit feito", ESTADO, "Em teste", "Reprovado", "Aguardando resposta")
LIMITE_DE_PENDENTES = 5000
CONSULTAS_EM_PARALELO = 6
FORA_SO_PR = "pendente, só PR aberto"
FORA_PUBLICADO = "código já publicado, validação pendente"
FORA_HOTFIX = "código já saiu em hotfix, sem commit novo"
FORA_SOBRA = "fica na versão anterior, sem commit novo"
FORA_ENCERRADO = "com código, mas encerrado"
FORA_SO_CITADO = "só citado"
FORA_APROVADO = "aprovado, fica na versão que já tem"
FORA_ANTIGA = "versão de mais de duas atrás, não troca nem com commit novo"
FORA_SEM_CAMPO = "projeto sem o campo Versão"
FORA_NAO_ACHADO = "ticket não encontrado no Engage"
FORA_PID = "ticket PID não troca de versão"
FORA_DO_PEDIDO = "projeto fora do PREPARAR_PROJETOS"
FORA_NAO_SOBE = "só em projeto que não sobe na versão"
FORA_OUTRA_LINHA = "fica na versão de outra linha"
FORA_A_PEDIDO = "fora a pedido (SEM_TICKET)"
FORA_SEM_CODIGO = "com outra versão no campo, sem código achado"
MOTIVOS_DE_FORA = (FORA_SO_PR, FORA_HOTFIX, FORA_SOBRA, FORA_PUBLICADO, FORA_SEM_CODIGO, FORA_SO_CITADO, FORA_ANTIGA, FORA_APROVADO, FORA_ENCERRADO, FORA_SEM_CAMPO, FORA_NAO_ACHADO, FORA_PID,
                   FORA_DO_PEDIDO, FORA_NAO_SOBE, FORA_OUTRA_LINHA, FORA_A_PEDIDO)
ESTADO_APROVADO = "Aprovado"
ESTADOS_ENCERRADOS = ("Finalizado", "Cancelado", "Duplicado", "Done")
CAMPO = "Versão"
PID_TIPO, PID_PRIORIDADE, PID_CAMPOS = "tarefa", "critica", {"Projeto": "Release e CI/CD"}
OUTROS_LIMITE = int(os.environ.get("OUTROS_LIMITE", "8"))  # itens num ticket que junta seções
RESPONSAVEL = os.environ.get("PREPARAR_RESPONSAVEL", "Hugo_Freitas")
BOT = os.environ.get("PREPARAR_BOT", "Claude Bot")
PROJETO_DO_BOT = "WEB"
AVISAR = os.environ.get("PREPARAR_AVISAR", "ariane.casas")
PEDIDO_DE_LIBERACAO = "precisa liberar para teste à mão"
LIBERACAO_MANUAL = "liberação manual"
LISTA_DE_COMMITS = "Commits"
TAGS_FORA_DO_BOT = {"Backlog", "Aguardando produto"}
RESPONSAVEL_OUTROS = os.environ.get("PREPARAR_RESPONSAVEL_OUTROS", "Claude_Bot")
PROJETO_DOS_OUTROS, OUTROS_TIPO, OUTROS_PRIORIDADE = "WEB", "bug", "baixa"
OUTROS_PROJETO, OUTROS_APLICACAO, OUTROS_AMBIENTE = "BugFix e Melhorias", "WEB", "Alpha"
OUTROS_CAMPOS = {"Projeto": OUTROS_PROJETO, "Aplicação": OUTROS_APLICACAO, "Ambiente de Teste": OUTROS_AMBIENTE}
RE_VERSAO = re.compile(r"^v\d{2}\.[1-4]\.\d{3}$")
RE_BACKEND = re.compile(r"^v\d{2}\.[1-4]\.\d{3}(\.\d+)?$")  # o que a troca automática pode sobrescrever
RE_SOLTA = re.compile(r"^v\d{2}\.[1-4]\.\d{1,3}(\.\d+)?$")
CHAVE = r"[A-Z][A-Z0-9]*-\d+"
CHAVES = rf"{CHAVE}(?:(?:\s*[,/;+&]\s*|\s+e\s+|\s+and\s+|\s+){CHAVE})*"
MARCADOR = r"\s*(?:[-*•+]|\d+[.)])\s+"
RE_ITEM = re.compile(rf"(?:{MARCADOR}|\s*)[*_`\[(]*({CHAVES})[*_`\])]*(?:\s*\([^)]*\))?\s*:", re.I)
RE_ITEM_DE_SQUASH = re.compile(rf"{MARCADOR}\w+\s*\(({CHAVES})\)!?:", re.I)
RE_SO_CHAVES = re.compile(rf"(?:{MARCADOR}|\s*)({CHAVES})\s*$", re.I)
RE_MERGE_DE_PR = re.compile(r"Merged in .+ \(pull request #\d+\)|Merge pull request #\d+")
VERSOES_ATRAS = 2


def normalizar(tag):
    p = tag.split(".")
    if len(p) >= 3 and p[2].isdigit():
        p[2] = p[2].zfill(3)
    return ".".join(p)


def tags_de_versao(repo):
    mapa = {}
    for t in git(repo, "tag", "-l", "v*").split():
        if RE_SOLTA.match(t):
            n = normalizar(t)
            if n not in mapa or t == n:
                mapa[n] = t
    return mapa


def tag_real(repo, tag):
    return tags_de_versao(repo).get(tag, tag)
ASSUNTOS_DE_BUMP = ("chore: bump versao", "chore(version): bump pra ")
RE_VUE = re.compile(r"^vue\d{2}\.[1-4]\.\d{3}(\.\d+)?$")
A_DEFINIR = "a definir"
# Linhas que são sempre do script: a App acompanha o insider de agora (principal anterior com o
# hotfix mais recente), então é refeita a cada rodada, mesmo já preenchida.
DO_SCRIPT = {("App", "Imagem do crm"), ("Insider", "Imagem do crm")}
WORKSPACE = os.environ.get("BITBUCKET_WORKSPACE", "gitcolmeia")
CONF = os.path.expanduser(os.environ.get("PREPARAR_CONF", "~/.claude/montar-versao/projetos.conf"))
CONF_INICIAL = """# Projetos com ambiente de teste (alpha ou homolog) e se sobem na versão de bugfix de segunda.
# <slug do Bitbucket> <entra|fora> [rótulo no ticket de versão]
# O nectarcrm sempre entra. Projeto com ticket que entra ou commit da versão que não está aqui trava a gravação até alguém
# confirmar com quem acionou a skill; a resposta vem para cá.
sparknectarbi    entra  BI3
automation-flow  entra  automation-flow
nectar-reloaded  entra  Vue  app
"""


def erro(msg, code=2):
    print(f"ERRO: {msg}", file=sys.stderr)
    sys.exit(code)


# ---------- HTTP ----------

def http(url, method="GET", body=None, auth=None):
    headers = {"Accept": "application/json", "Authorization": auth}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    for tentativa in range(4):
        req = urllib.request.Request(url, method=method, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativa < 3:
                espera = min(int(e.headers.get("Retry-After") or 30 * (tentativa + 1)), 180)
                print(f"429 em {url.split('?')[0]}: esperando {espera}s", file=sys.stderr)
                time.sleep(espera)
                continue
            erro(f"{method} {url.split('?')[0]} → HTTP {e.code}: {e.read()[:300].decode(errors='replace')}", 4)


def bb(path, params):
    bearer = os.environ.get("BITBUCKET_ACCESS_TOKEN")
    email, token = os.environ.get("BITBUCKET_EMAIL"), os.environ.get("BITBUCKET_API_TOKEN")
    if bearer:
        auth = f"Bearer {bearer}"
    elif email and token:
        auth = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()
    else:
        erro("credencial do Bitbucket ausente: BITBUCKET_ACCESS_TOKEN, ou BITBUCKET_EMAIL + BITBUCKET_API_TOKEN")
    url = f"{BB}/{path}?{urllib.parse.urlencode(params)}"
    arquivo = os.path.join(tempfile.gettempdir(), "montar-versao-bb", hashlib.sha1(url.encode()).hexdigest() + ".json")
    validade = int(os.environ.get("BB_CACHE_SEGUNDOS", "600"))
    if validade and os.path.exists(arquivo) and time.time() - os.path.getmtime(arquivo) < validade:
        with open(arquivo) as f:
            return json.load(f)
    valores = []
    while url:
        r = http(url, auth=auth)
        valores += r.get("values", [])
        url = r.get("next")
    if validade:
        os.makedirs(os.path.dirname(arquivo), exist_ok=True)
        with open(arquivo, "w") as f:
            json.dump(valores, f)
    return valores


# ---------- git ----------

def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout


def slug(repo):
    url = git(repo, "remote", "get-url", "origin").strip()
    m = re.search(r"bitbucket\.org[:/]([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not m:
        raise SystemExit(f"{repo}: origin não é do Bitbucket")
    return f"{m.group(1)}/{m.group(2)}"


def ultima_principal(repo, antes_de=None):
    """Tag de versão principal mais recente do repo (opcionalmente anterior a antes_de)."""
    tags = [t for t in tags_de_versao(repo) if RE_VERSAO.match(t)]
    tags.sort(key=lambda t: [int(x) for x in t[1:].split(".")])
    if antes_de:
        tags = [t for t in tags if t != antes_de]
    return tags[-1] if tags else None


def contem(repo, tag, ramo):
    """A tag existe e (com ramo) é ancestral dele."""
    if subprocess.run(["git", "-C", repo, "rev-parse", "-q", "--verify", f"refs/tags/{tag_real(repo, tag)}"],
                      capture_output=True).returncode:
        return False
    return ramo is None or subprocess.run(
        ["git", "-C", repo, "merge-base", "--is-ancestor", f"refs/tags/{tag_real(repo, tag)}", ramo]).returncode == 0


def base_no_ramo(repo, ramo, antes_de=None):
    """Última versão (principal ou hotfix) que o ramo já contém. Tag de versão posta fora do ramo
    (ex.: numa feature na master) não serve de base. Sem nenhuma vYY.T.NNN, a tag mais próxima."""
    tags = [t for t in tags_de_versao(repo)
            if RE_BACKEND.match(t) and not (antes_de and (t == antes_de or t.startswith(antes_de + ".")))]
    tags.sort(key=lambda t: [int(x) for x in t[1:].split(".")], reverse=True)
    for t in tags:
        if contem(repo, t, ramo):
            return t
    r = subprocess.run(["git", "-C", repo, "describe", "--tags", "--abbrev=0", ramo], capture_output=True, text=True)
    return r.stdout.strip() or None


def chave(tag):
    return [int(x) for x in tag[1:].split(".")] if RE_BACKEND.match(tag or "") else []


def base_da_versao(repo, ramo, antes_de=None):
    base = base_no_ramo(repo, ramo, antes_de)
    ultima = ultima_principal(repo, antes_de=antes_de)
    if ultima and chave(ultima) > chave(base)[:3] and not contem(repo, ultima, ramo):
        return ultima, f"{ultima} fora de {ramo}"
    return base, None


def mais_recente_da(repo, principal):
    """A principal ou o hotfix mais recente dela (vYY.T.NNN.H)."""
    tags = [t for t in tags_de_versao(repo)
            if t == principal or re.match(re.escape(principal) + r"\.\d+$", t)]
    tags.sort(key=lambda t: [int(x) for x in t[1:].split(".")])
    return tags[-1] if tags else None


def buscar(repo):
    git(repo, "fetch", "-q", "origin")
    # Tag local divergente do origin não derruba: avisa e segue com a local (como o montar.sh).
    if subprocess.run(["git", "-C", repo, "fetch", "-q", "origin", "--tags"], capture_output=True).returncode:
        print(f"AVISO: {os.path.basename(repo)}: tags locais diferentes do origin (ficou a local)", file=sys.stderr)


def ramo_de_teste(repo, slug=None):
    """alpha se existe; senão development (talk); senão homolog (ex.: for-whats); senão, só para projeto que entra no projetos.conf, master ou main (ex.: mailcenter)."""
    ramos = git(repo, "branch", "-r", "--format=%(refname:short)").split()
    ordem = ("origin/alpha", "origin/development", "origin/homolog")
    if slug and slug in ENTRAM:
        ordem += ("origin/master", "origin/main")
    return next((r for r in ordem if r in ramos), None)


def clones_locais(pasta):
    """slug -> caminho, para cada clone do workspace em `pasta` (o de nome igual ao slug vence)."""
    achados = {}
    for nome in sorted(os.listdir(pasta)):
        caminho = os.path.join(pasta, nome)
        if not os.path.isdir(os.path.join(caminho, ".git")):
            continue
        try:
            s = slug(caminho)
        except (SystemExit, subprocess.CalledProcessError):  # sem origin, ou fora do Bitbucket
            continue
        ws, _, repo = s.partition("/")
        if ws == WORKSPACE and (repo not in achados or nome == repo):
            achados[repo] = caminho
    return achados


def tags_proprias(repo, slug):
    prefixo = re.escape(TAG_PROPRIA[slug]["tag"])
    tags = {}
    for linha in git(repo, "tag", "-l", f"{TAG_PROPRIA[slug]['tag']}*", "--format=%(refname:short)%09%(contents:subject)").splitlines():
        tag, _, assunto = linha.partition("\t")
        if re.match(prefixo + r"\d+\.\d+\.\d+\.\d+$", tag):
            tags[tag] = assunto
    return dict(sorted(tags.items(), key=lambda t: [int(x) for x in t[0][len(TAG_PROPRIA[slug]["tag"]):].split(".")]))


def tags_proprias_da_versao(repo, slug, versao):
    citada = re.compile(re.escape(versao) + r"(?![\d.]*\d)")
    return [tag for tag, assunto in tags_proprias(repo, slug).items() if citada.search(assunto)]


def base_propria(repo, slug, versao):
    tags = list(tags_proprias(repo, slug))
    da_versao = tags_proprias_da_versao(repo, slug, versao)
    if da_versao:
        tags = tags[:tags.index(da_versao[0])]
    return tags[-1] if tags else None


def base_do_servico(repo, slug, ramo, versao):
    if slug in TAG_PROPRIA:
        return base_propria(repo, slug, versao), None
    return base_da_versao(repo, ramo, versao)


def ramos_de_producao(slug):
    return [TAG_PROPRIA[slug]["producao"]] if slug in TAG_PROPRIA else []


def imagem_do_servico(repo, slug, versao):
    if slug in TAG_PROPRIA:
        return next(reversed(tags_proprias_da_versao(repo, slug, versao)), None)
    return mais_recente_da(repo, versao)


def marcas_dos_hotfixes(repo, base, versao):
    marcas = {}
    if not chave(base):
        return marcas
    mapa = tags_de_versao(repo)
    hotfixes = [t for t in mapa if len(chave(t)) == 4 and chave(base)[:3] <= chave(t)[:3] < chave(versao)]
    for tag in sorted(hotfixes, key=chave):
        log = git(repo, "log", "--format=%x1e%H%x1f%at %s%x1f%b", f"refs/tags/{tag_real(repo, base)}..refs/tags/{mapa[tag]}")
        for bloco in log.split("\x1e")[1:]:
            sha, autoria, corpo = bloco.split("\x1f")
            for marca in (sha, autoria, *re.findall(r"cherry picked from commit ([0-9a-f]{40})", corpo)):
                marcas.setdefault(marca, tag)
    return marcas


def publicados_em_hotfix(repo, base, versao, fim):
    marcas = marcas_dos_hotfixes(repo, base, versao)
    if not marcas:
        return {}
    excluir = f"^refs/tags/{tag_real(repo, base)}"
    publicados, merges = {}, []
    for linha in git(repo, "log", "--format=%H%x1f%P%x1f%at %s", fim, excluir).split("\n")[:-1]:
        sha, pais, autoria = linha.split("\x1f")
        tag = marcas.get(sha) or marcas.get(autoria)
        if tag:
            publicados[sha] = tag
        elif " " in pais:
            merges.append(sha)
    for sha in merges:
        trazidos = git(repo, "rev-list", "--no-merges", sha, f"^{sha}^1", excluir).split()
        if trazidos and all(c in publicados for c in trazidos):
            publicados[sha] = max((publicados[c] for c in trazidos), key=chave)
    return publicados


def ids_em_commits(repo, ramo, base, producao=(), em_hotfix=None):
    """IDs mexidos nos commits do ramo de teste que a última versão ainda não tem, e os só citados neles."""
    ramos = git(repo, "branch", "-r", "--format=%(refname:short)").split()
    if base:
        excluir = f"refs/tags/{tag_real(repo, base)}"
    else:
        excluir = next((r for r in ("origin/master", "origin/main") if r in ramos and r != ramo), None)
    log = git(repo, "log", f"{excluir}..{ramo}" if excluir else ramo, *producao, "--since=90 days ago", "--format=%x1e%H%x1f%h%x1f%s%x1f%b")
    ids, de_hotfix, citados = set(), {}, {}
    for bloco in log.split("\x1e")[1:]:
        sha, curto, assunto, corpo = bloco.split("\x1f")
        mexidas = chaves_mexidas(assunto, corpo)
        tag = (em_hotfix or {}).get(sha)
        if tag:
            for i in mexidas:
                de_hotfix[i] = max(tag, de_hotfix.get(i, tag), key=chave)
            continue
        ids |= mexidas
        for i in chaves_citadas(f"{assunto}\n{corpo}") - mexidas:
            citados.setdefault(i, []).append(curto)
    return ids, {i: tag for i, tag in de_hotfix.items() if i not in ids}, citados


def ids_em_prs(repo_slug):
    """IDs no título ou na branch dos PRs abertos para alpha, development ou homolog."""
    prs = bb(f"{repo_slug}/pullrequests",
             {"q": 'state="OPEN" AND (destination.branch.name="alpha" OR destination.branch.name="development" OR destination.branch.name="homolog")',
              "pagelen": 50, "fields": "next,values.id,values.title,values.source.branch.name"})
    achados = {}
    for pr in prs:
        for i in chaves_citadas(f"{pr['title']} {pr['source']['branch']['name']}"):
            achados.setdefault(i, []).append(pr["id"])
    return achados


def publicado_em(repo, chaves, antes_de):
    mapa = tags_de_versao(repo)
    tags = sorted((t for t in mapa if RE_BACKEND.match(t) and chave(t)[:3] < chave(antes_de)), key=chave)
    achadas, faltam = {}, set(chaves)
    while tags and faltam:
        tag = tags.pop()
        anteriores = [f"refs/tags/{mapa[t]}" for t in tags]
        log = git(repo, "log", f"refs/tags/{mapa[tag]}", "--since=400 days ago", "--format=%x1e%s%x1f%b", "--not", *anteriores)
        nesta = faltam & {i for bloco in log.split("\x1e")[1:] for i in chaves_mexidas(*bloco.split("\x1f"))}
        achadas.update(dict.fromkeys(nesta, tag))
        faltam -= nesta
    return achadas


def publicado_em_tag_propria(repo, slug, chaves):
    log = git(repo, "log", f"--tags={TAG_PROPRIA[slug]['tag']}*", "--since=400 days ago", "--format=%x1e%H%x1f%s%x1f%b")
    por_commit = {}
    for bloco in log.split("\x1e")[1:]:
        sha, assunto, corpo = bloco.split("\x1f")
        mexidas = set(chaves) & chaves_mexidas(assunto, corpo)
        if mexidas:
            por_commit[sha] = mexidas
    if not por_commit:
        return {}
    nomes = git(repo, "name-rev", f"--refs=refs/tags/{TAG_PROPRIA[slug]['tag']}*", "--name-only", *por_commit).split("\n")
    ordem = {tag: n for n, tag in enumerate(tags_proprias(repo, slug))}
    achadas = {}
    for mexidas, nome in zip(por_commit.values(), nomes):
        tag = re.split(r"[~^]", nome.removeprefix("tags/"))[0]
        for i in mexidas:
            if tag in ordem and ordem[tag] >= ordem.get(achadas.get(i), -1):
                achadas[i] = tag
    return achadas


def no_ambiente(repo, sha, revisao):
    return subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", sha, revisao], capture_output=True).returncode == 0


def commits_da_versao(repo, base, fim, *producao, em_hotfix=()):
    """Commits (sem merge e sem bump) de base..fim: [{sha, assunto, corpo, arquivos}]."""
    saida = git(repo, "log", "--no-merges", f"refs/tags/{tag_real(repo, base)}..{fim}" if base else fim, *producao, "--since=90 days ago",
                "--format=%x1e%H%x1f%h%x1f%s%x1f%b%x1f", "--name-only")
    commits = []
    for bloco in saida.split("\x1e")[1:]:
        completo, sha, assunto, corpo, arquivos = bloco.split("\x1f")
        if assunto.startswith(ASSUNTOS_DE_BUMP) or completo in em_hotfix:
            continue
        commits.append({"sha": sha, "assunto": assunto, "corpo": corpo.strip(),
                        "arquivos": [l for l in arquivos.split("\n") if l.strip()]})
    return commits


def material_outros(crm, crm_slug, clones, servicos, versao, entram):
    """Commits da versão que não pertencem a nenhum ticket dela: a matéria dos "Outros ajustes"."""
    mat = []
    for s in [crm_slug] + servicos:
        repo = clones[s]
        tag = f"refs/tags/{versao}"
        fim = tag if s == crm_slug and subprocess.run(
            ["git", "-C", repo, "rev-parse", "-q", "--verify", tag], capture_output=True).returncode == 0 \
            else ramo_da_versao(repo, s)
        if s == crm_slug:
            base = ultima_principal(repo, antes_de=versao)
        elif s in TAG_PROPRIA:
            base = base_propria(repo, s, versao)
        else:
            base = base_no_ramo(repo, ramo_da_versao(repo, s), versao)
        em_hotfix = publicados_em_hotfix(repo, base, versao, fim)
        for c in commits_da_versao(repo, base, fim, *ramos_de_producao(s), em_hotfix=em_hotfix):
            if chaves_mexidas(c["assunto"], c["corpo"]):
                continue
            mat.append({"repo": s, "sha": c["sha"], "assunto": c["assunto"], "arquivos": c["arquivos"][:20]})
    return mat


def conferencia_pulada(slug):
    pulados = os.environ.get("SEM_CONFERIR_AMBIENTE", "").split()
    return "1" in pulados or slug in pulados


def commits_fora_do_ambiente(repo, revisao, *refs):
    log = git(repo, "log", "--no-merges", "--format=%x1e%s%x1f%b", *refs, "--not", revisao)
    commits = [bloco.partition("\x1f") for bloco in log.split("\x1e")[1:]]
    return [chaves_mexidas(assunto, corpo) for assunto, _, corpo in commits if not assunto.startswith(ASSUNTOS_DE_BUMP)]


def ler_ambiente(repo, slug):
    if conferencia_pulada(slug):
        return {"pulado": True, "motivo": "conferência pulada (SEM_CONFERIR_AMBIENTE)"}
    if not repo:
        return {"motivo": "sem clone local"}
    tipo = BUILD_DE_TESTE.get(slug)
    if not tipo:
        return {"motivo": "sem build de teste mapeada"}
    ramo = ramo_de_teste(repo, slug)
    try:
        atual, ultima = ambiente.no_ar(tipo, ramo.removeprefix("origin/"), TAG_PROPRIA.get(slug, {}).get("tag"))
    except ambiente.NaoConferido as e:
        return {"motivo": str(e)}
    revisao = next((r for r in ambiente.revisoes(atual) if no_ambiente(repo, r, r)), None)
    if not revisao:
        return {"motivo": f"a revisão da {ambiente.nome(atual)} não está no clone"}
    refs = [ramo_da_versao(repo, slug), *ramos_de_producao(slug)]
    return {"repo": repo, "revisao": revisao, "atual": atual, "ultima": ultima, "refs": refs,
            "fora": commits_fora_do_ambiente(repo, revisao, *refs)}


def linhas_do_ambiente(ambientes, entram, chave_antiga):
    linhas = ["Ambiente de teste (o que já está publicado):"]
    for slug, amb in ambientes.items():
        if "revisao" not in amb:
            linhas.append(f"  {slug}: NÃO CONFERIDO: {amb['motivo']}")
            continue
        falta = f"faltam {len(amb['fora'])} commit(s) de {' e '.join(amb['refs'])}" if amb["fora"] else "nada falta"
        depois = f"; {ambiente.situacao(amb['ultima'])}" if amb["ultima"]["id"] != amb["atual"]["id"] else ""
        linhas.append(f"  {slug}: em {amb['revisao'][:10]} ({ambiente.nome(amb['atual'])}, {ambiente.quando(amb['atual'])}); {falta}{depois}")
        mexidas = set().union(*amb["fora"])
        fora = [i for i in entram if i in mexidas or chave_antiga.get(i) in mexidas]
        if fora:
            linhas.append(f"    tickets da versão com commit fora ({len(fora)}): {' '.join(fora)}")
    return linhas


def falta_na_build(secoes, por_sha, ambientes):
    faltam = []
    for sha in dict.fromkeys(sha for x in secoes for it in x["itens"] for sha in it["commits"]):
        c = por_sha[sha]
        amb = ambientes.get(c["repo"]) or {"motivo": "ambiente não lido"}
        if amb.get("pulado") or ("revisao" in amb and no_ambiente(amb["repo"], sha, amb["revisao"])):
            continue
        faltam.append({**c, "motivo": "" if "revisao" in amb else f" (não conferido: {amb['motivo']})"})
    return faltam


def organizador_confere(slug):
    return bool(BUILD_DE_TESTE.get(slug)) and BUILD_DE_TESTE[slug] == ambiente.BUILDS_DE_TESTE.get(slug)


def commits_do_ticket(secoes, por_sha, ambientes):
    por_repo = {}
    for sha in dict.fromkeys(sha for x in secoes for it in x["itens"] for sha in it["commits"]):
        slug = por_sha[sha]["repo"]
        if organizador_confere(slug) or not (ambientes.get(slug) or {}).get("pulado"):
            por_repo.setdefault(slug, []).append(sha)
    return por_repo


def motivos_de_gente(secoes, por_repo, faltam):
    motivos = [it["gente"] for x in secoes for it in x["itens"] if "gente" in it]
    if faltam:
        motivos += [f"{slug} sem build de teste para conferir ({', '.join(shas)})" for slug, shas in por_repo.items()
                    if not organizador_confere(slug)]
    return "; ".join(dict.fromkeys(motivos))


def linhas_de_conferencia(por_repo, gente):
    linhas = [f"{LIBERACAO_MANUAL.capitalize()}: {gente}", ""] if gente else []
    if por_repo:
        marca = f" ({LIBERACAO_MANUAL})" if gente else ""
        linhas.append(f"{LISTA_DE_COMMITS}{marca}: " + "; ".join(f"{slug} {' '.join(shas)}" for slug, shas in por_repo.items()))
    return linhas


def ja_liberado(chave_do_ticket, gente):
    anterior = engage.ticket(chave_do_ticket)["description"] or ""
    return f"{LIBERACAO_MANUAL.capitalize()}: {gente}\n" in anterior or f"\n{LISTA_DE_COMMITS}" not in anterior


def estado_dos_outros(chave_do_ticket, atual, esperam_build, gente):
    if atual not in (None, ESTADO, ESTADO_SEM_BUILD):
        return atual
    if esperam_build or gente and not (atual == ESTADO and ja_liberado(chave_do_ticket, gente)):
        return ESTADO_SEM_BUILD
    return ESTADO


def aviso_de_liberacao(esperando):
    linhas = ["", f"Avisar Ariane: {PEDIDO_DE_LIBERACAO} ({len(esperando)} em {ESTADO_SEM_BUILD})"]
    for chave_do_ticket, titulo, gente, faltam in esperando:
        linhas.append(f"  {titulo}: {engage.link(chave_do_ticket) if chave_do_ticket else 'ainda não criado'}")
        linhas.append(f"    motivo: {gente}")
        linhas += [f"    falta na build: {c['repo']} {c['sha']} {c['assunto']}{c['motivo']}" for c in faltam]
    return linhas + [f"  Conferido isso, passe o ticket para {ESTADO} no Engage"]


def ja_avisado(chave_do_ticket, gente):
    avisado = False
    for atividade in engage.atividades(chave_do_ticket):
        if atividade.get("kind") == "comentario" and f"{PEDIDO_DE_LIBERACAO}: {gente}" in (atividade.get("body") or ""):
            avisado = True
        elif atividade.get("kind") == "mudanca_estado" and (atividade.get("meta") or {}).get("para") == ESTADO:
            avisado = False
    return avisado


def avisar_nos_tickets(esperando):
    comentados = []
    for chave_do_ticket, _, gente, faltam in esperando:
        if ja_avisado(chave_do_ticket, gente):
            continue
        linhas = [f"@{AVISAR} {PEDIDO_DE_LIBERACAO}: {gente}"]
        if faltam:
            linhas += ["", "Ainda fora do ambiente de teste:", *(f"- {c['repo']} `{c['sha']}` {c['assunto']}{c['motivo']}" for c in faltam)]
        engage.comentar(chave_do_ticket, "\n".join(linhas))
        comentados.append(chave_do_ticket)
    if comentados:
        print(f"Comentário para @{AVISAR}: {' '.join(comentados)}")
        if not engage.token_do_bot():
            print("AVISO: sem ENGAGE_TOKEN_BOT o comentário saiu pelo token da Ariane, e o Engage não notifica "
                  "quem é dona do token; avise por fora", file=sys.stderr)


def titulo_outros(secoes):
    nomes = [x["nome"] for x in secoes]
    return "Outros ajustes - " + (nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1])


def outros(a, mat, gravar, ambientes, tem_valor=True):
    """Valida o agrupamento do agente (arquivo --outros) e cria ou atualiza os tickets no WEB."""
    with open(a.outros) as arquivo:
        plano = json.load(arquivo)["tickets"]
    por_sha = {c["sha"]: c for c in mat}
    usados, vistas = set(), set()
    for t in plano:
        secoes = t["secoes"]
        n = sum(len(x["itens"]) for x in secoes)
        if len(secoes) > 1 and n > OUTROS_LIMITE:
            erro(f"{titulo_outros(secoes)}: {n} itens juntando seções (máx. {OUTROS_LIMITE}); separe")
        for x in secoes:
            if x["nome"] in vistas:
                erro(f"seção repetida em mais de um ticket: {x['nome']}")
            vistas.add(x["nome"])
            for it in x["itens"]:
                if "gente" in it:
                    it["gente"] = " ".join(it["gente"].split()) if isinstance(it["gente"], str) else ""
                    it["gente"] or erro(f"\"gente\" sem o motivo (item: {it['testar']})")
                for sha in it["commits"]:
                    if sha not in por_sha:
                        erro(f"commit {sha} não é da versão (item: {it['testar']})")
                    usados.add(sha)
    faltam = [c for c in mat if c["sha"] not in usados]
    if faltam:
        erro("commits da versão sem item: " + "; ".join(f"{c['sha']} {c['assunto'][:60]}" for c in faltam))

    # Sem o valor no campo Versão, a busca por ele é recusada: não há ticket ainda.
    existentes = {} if not tem_valor else {i["summary"]: i for i in engage.buscar(
        PROJETO_DOS_OUTROS, f"{CAMPO}: {a.versao} Outros ajustes", campos=(CAMPO,), limite=50)
        if i["summary"].startswith("Outros ajustes")}
    feitos, esperando, sozinhos = [], [], []
    for t in plano:
        titulo = titulo_outros(t["secoes"])
        linhas = [f"Ajustes da {a.versao} sem ticket próprio na versão. O que testar:", ""]
        for x in t["secoes"]:
            linhas += [f"**{x['nome']}**"]
            for it in x["itens"]:
                # Só o primeiro ID do assunto: os seguintes costumam ser contexto ("desde a DEL-432").
                ref = sorted({m.group(1) for sha in it["commits"]
                              for m in [re.search(r"\b([A-Z]{2,5}-\d+)\b", por_sha[sha]["assunto"])] if m})
                linhas.append(f"- {it['testar']}" + (f" ({', '.join(ref)})" if ref else ""))
            linhas.append("")
        faltam = falta_na_build(t["secoes"], por_sha, ambientes)
        por_repo = commits_do_ticket(t["secoes"], por_sha, ambientes)
        gente = motivos_de_gente(t["secoes"], por_repo, faltam)
        desc = "\n".join(linhas + linhas_de_conferencia(por_repo, gente)).rstrip() + "\n"
        ex = existentes.pop(titulo, None)
        n = sum(len(x["itens"]) for x in t["secoes"])
        chave_do_ticket, atual = (ex["idReadable"], campo(ex, "State")) if ex else (None, None)
        esperam_build = [c for c in faltam if BUILD_DE_TESTE.get(c["repo"])]
        estado = estado_dos_outros(chave_do_ticket, atual, esperam_build, gente)
        de_para = f"{atual} → {estado}" if atual and atual != estado else estado
        print(f"{chave_do_ticket or 'criar'}: {titulo} ({n} itens) [{de_para}]")
        for c in faltam:
            print(f"  falta na build: {c['repo']} {c['sha']} {c['assunto']}{c['motivo']}")
        espera = estado == ESTADO_SEM_BUILD
        if not gravar:
            print("  " + desc.replace("\n", "\n  ").rstrip())
        elif ex:
            engage.por_descricao(chave_do_ticket, desc)
            if atual != estado and not engage.por_estado(chave_do_ticket, atual, estado):
                print(f"  {chave_do_ticket}: saiu de {atual} nesse meio-tempo; estado não mexido")
                espera = False
        else:
            chave_do_ticket = engage.criar(PROJETO_DOS_OUTROS, titulo, desc, OUTROS_TIPO, OUTROS_PRIORIDADE,
                                           RESPONSAVEL_OUTROS, {**OUTROS_CAMPOS, CAMPO: a.versao}, estado=estado)
        feitos.append(chave_do_ticket)
        if espera and gente:
            esperando.append((chave_do_ticket, titulo, gente, faltam))
        elif espera:
            sozinhos.append(chave_do_ticket or titulo)
    for titulo, ex in existentes.items():
        print(f"SOBROU: {ex['idReadable']} ({titulo}) não está mais no agrupamento; trate à mão")
    if gravar:
        print(f"Outros ajustes: {' '.join(feitos)}")
    if sozinhos:
        print(f"Esperando a build: {', '.join(sozinhos)}. O organizador passa cada um para {ESTADO} sozinho quando "
              "todos os commits estiverem no ambiente de teste")
    try:
        if gravar:
            avisar_nos_tickets(esperando)
    finally:
        if esperando:
            print("\n".join(aviso_de_liberacao(esperando)))


def carregar_conf():
    """slug -> (entra|fora, rótulo). Cria o arquivo com o que já se sabe se ele não existe."""
    if not os.path.exists(CONF):
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        with open(CONF, "w") as f:
            f.write(CONF_INICIAL)
    conf = {}
    for linha in open(CONF):
        linha = linha.split("#")[0].strip()
        if linha:
            partes = linha.split()
            if len(partes) < 2 or partes[1] not in ("entra", "fora"):
                erro(f"{CONF}: linha inválida: {linha}")
            # ramo=<branch>: a versão do serviço sai desse ramo, não do de teste (ex.: nectar-auth,
            # cuja alpha leva o que não vai para produção; a versão é master + o fix).
            for x in partes[2:]:
                if x.startswith("ramo="):
                    RAMO_DA_VERSAO[partes[0].lower()] = "origin/" + x[5:]
            for x in partes[2:]:
                if x.startswith("build="):
                    BUILD_DE_TESTE[partes[0].lower()] = "" if x[6:] == "nenhuma" else x[6:]
            proprias = {k: v for k, _, v in (x.partition("=") for x in partes[2:]) if k in ("producao", "tag")}
            if proprias:
                if not all(proprias.get(k) for k in ("producao", "tag")):
                    erro(f"{CONF}: producao= e tag= andam juntos: {linha}")
                TAG_PROPRIA[partes[0].lower()] = {"producao": "origin/" + proprias["producao"], "tag": proprias["tag"]}
            if partes[1] == "entra":
                ENTRAM.add(partes[0].lower())
            if "app" in partes[2:]:
                APP_TAMBEM.add(partes[0].lower())
            resto = [x for x in partes[2:] if not x.startswith(("ramo=", "producao=", "tag=", "build=")) and x != "app"]
            conf[partes[0].lower()] = (partes[1], " ".join(resto) or partes[0])
    return conf


APP_TAMBEM = set()  # slugs cuja imagem também vai na seção App (token "app" no projetos.conf)
ENTRAM = set()
TAG_PROPRIA = {}
BUILD_DE_TESTE = dict(ambiente.BUILDS_DE_TESTE)
RAMO_DA_VERSAO = {}  # slug -> ramo de onde a versão sai, quando não é o de teste


def ramo_da_versao(repo, slug):
    return RAMO_DA_VERSAO.get(slug) or ramo_de_teste(repo, slug)


# ---------- Engage ----------

PROJETO_DOS_VALORES = "WEB"


def valor_existe(versao, projeto=PROJETO_DOS_VALORES):
    return versao in engage.valores(projeto, CAMPO)


def projeto_de(chave_do_ticket):
    return chave_do_ticket.split("-")[0]


def ordenar(chaves):
    return sorted(chaves, key=lambda i: (projeto_de(i), int(i.split("-")[1])))


def projetos_da_versao():
    pedidos = os.environ.get("PREPARAR_PROJETOS", "").replace(",", " ").split()
    return pedidos or [k for k in engage.projetos() if k != PROJETO_DA_VERSAO and engage.campo_do_projeto(k, CAMPO)]


def chaves_citadas(texto):
    conhecidos = {*engage.projetos(), *PROJETOS_FORA_DO_ENGAGE}
    citadas = {i for i in re.findall(r"\b[A-Z][A-Z0-9]*-\d+\b", texto.upper()) if projeto_de(i) in conhecidos}
    outras = {i for i in re.findall(r"\b[A-Z]{2,5}-\d+\b", texto) if projeto_de(i) not in PREFIXOS_QUE_NAO_SAO_TICKET}
    return citadas | outras


def chaves_mexidas(assunto, corpo):
    linhas = [""] + corpo.strip().split("\n") + [""]
    trechos = [assunto]
    if RE_MERGE_DE_PR.match(assunto):
        trechos.append(linhas[1])
    for n, linha in enumerate(linhas[1:-1], 1):
        item = RE_ITEM.match(linha) or RE_ITEM_DE_SQUASH.match(linha)
        if not item and not linhas[n - 1].strip() and not linhas[n + 1].strip():
            item = RE_SO_CHAVES.match(linha)
        if item:
            trechos.append(item.group(1))
    return chaves_citadas("\n".join(trechos))


def principal_mais_antiga_que_troca(repo, versao):
    principais = sorted((t for t in tags_de_versao(repo) if RE_VERSAO.match(t) and chave(t) < chave(versao)), key=chave)
    return principais[-VERSOES_ATRAS] if len(principais) >= VERSOES_ATRAS else None


def motivo_de_nao_trocar(issue, versao, limite):
    atual, estado = campo(issue, CAMPO), campo(issue, "State")
    if not atual or atual == versao:
        return None
    principal = chave(normalizar(re.sub(r"^vue", "v", atual)))[:3]
    if limite and principal and principal < chave(limite):
        return FORA_ANTIGA
    if estado == ESTADO_APROVADO:
        return FORA_APROVADO
    return FORA_ENCERRADO if estado in ESTADOS_ENCERRADOS else None


def em_paralelo(funcao, itens):
    with concurrent.futures.ThreadPoolExecutor(CONSULTAS_EM_PARALELO) as executor:
        return list(executor.map(funcao, itens))


def projetos_com_o_campo(extras=()):
    return [k for k in dict.fromkeys((PROJETO_DOS_VALORES, PROJETO_DA_VERSAO) + tuple(extras))
            if engage.campo_do_projeto(k, CAMPO)]


def projetos_sem_o_valor(versao, extras=()):
    return [k for k in projetos_com_o_campo(extras) if not valor_existe(versao, k)]


def motivo_do_projeto(projeto):
    if projeto not in engage.projetos():
        return FORA_NAO_ACHADO
    if projeto == PROJETO_DA_VERSAO:
        return FORA_PID
    if not engage.campo_do_projeto(projeto, CAMPO):
        return FORA_SEM_CAMPO
    return None


def agrupar(mapa, motivo, nome, grupo=""):
    mapa.setdefault(motivo, {}).setdefault(grupo, set()).add(nome)


def tickets_citados(citados, por_id, com_encerrados=False):
    achados, fora, consultar = {}, {}, []
    pedidos = projetos_da_versao()
    for citada in ordenar(set(citados) - set(por_id)):
        motivo = motivo_do_projeto(projeto_de(citada))
        if not motivo and projeto_de(citada) not in pedidos:
            motivo = FORA_DO_PEDIDO
        if motivo:
            agrupar(fora, motivo, citada)
        else:
            consultar.append(citada)
    for citada, atual in zip(consultar, em_paralelo(engage.achar, consultar)):
        if not atual:
            agrupar(fora, FORA_NAO_ACHADO, citada)
            continue
        chave_atual, estado = atual["idReadable"], campo(atual, "State")
        nome = citada if chave_atual == citada else f"{citada} (hoje {chave_atual})"
        motivo = motivo_do_projeto(projeto_de(chave_atual))
        if estado in ESTADOS_ENCERRADOS and not com_encerrados:
            agrupar(fora, FORA_ENCERRADO, nome, estado)
        elif motivo:
            agrupar(fora, motivo, nome)
        else:
            achados[citada] = por_id.get(chave_atual) or {**atual, "pelo_codigo": True}
    return achados, fora


def juntar_no_mapa(mapa, outro):
    for motivo, grupos in outro.items():
        for grupo, nomes in grupos.items():
            for nome in nomes:
                agrupar(mapa, motivo, nome, grupo)


def agrupar_so_citados(citacoes, por_id, com_trabalho, fora):
    achados, sem_versao = tickets_citados(citacoes, por_id, com_encerrados=True)
    juntar_no_mapa(fora, sem_versao)
    so_citados = set()
    for citada, onde in citacoes.items():
        issue = por_id.get(citada) or achados.get(citada)
        if not issue or issue["idReadable"] in com_trabalho:
            continue
        atual = issue["idReadable"]
        so_citados.add(atual)
        antiga = "" if atual == citada else f"como {citada}, "
        commits = ", ".join(sha for shas in onde.values() for sha in shas)
        agrupar(fora, FORA_SO_CITADO, f"{atual} ({antiga}commit {commits})", " + ".join(onde))
    return so_citados


def aptos_do_engage(hoje=None):
    estados = ", ".join("{%s}" % e for e in ESTADOS_DA_BUSCA)
    agora = hoje or datetime.datetime.now(datetime.timezone.utc)
    desde_ms = int((agora - datetime.timedelta(days=DIAS_DE_APTO)).timestamp() * 1000)
    aptos = [i for k in projetos_da_versao() for i in engage.buscar(k, f"estado: {estados}", campos=(CAMPO,))
             if i["updated"] is None or i["updated"] >= desde_ms]
    detalhes = em_paralelo(lambda i: engage.ticket(i["idReadable"], comentarios=True), aptos)
    for i, detalhe in zip(aptos, detalhes):
        i.update(description=detalhe["description"], comments=detalhe["comments"])
    return aptos


def pendentes_do_engage():
    estados = ", ".join("{%s}" % e for e in ESTADOS_DE_VALIDACAO)
    return {i["idReadable"]: i for k in projetos_da_versao()
            for i in engage.buscar(k, f"estado: {estados}", campos=(CAMPO,), limite=LIMITE_DE_PENDENTES)}


def ticket_de_versao(versao):
    if not valor_existe(versao, PROJETO_DA_VERSAO):
        return []
    achados = engage.buscar(PROJETO_DA_VERSAO, f"{CAMPO}: {versao}", campos=(CAMPO,), limite=5)
    return [engage.ticket(t["idReadable"]) for t in achados[:1]]


def campo(issue, nome):
    for c in issue["customFields"]:
        if c["name"] == nome:
            v = c["value"]
            return v.get("name") if isinstance(v, dict) else v
    return None


QUARTA = 2
DIAS_ATE_A_SUBIDA = {0: 0, 1: 1, 2: 0, 3: 4, 4: 3, 5: 2, 6: 1}


def proxima_subida(hoje=None):
    hoje = hoje or datetime.date.today()
    return hoje + datetime.timedelta(days=DIAS_ATE_A_SUBIDA[hoje.weekday()])


def subida_do_titulo(titulo, hoje=None):
    m = re.search(r"(\d{1,2})/(\d{1,2})\s*$", titulo or "")
    if not m:
        return None
    hoje = hoje or datetime.date.today()
    dia, mes = int(m.group(1)), int(m.group(2))
    datas = []
    for ano in (hoje.year - 1, hoje.year, hoje.year + 1):
        try:
            datas.append(datetime.date(ano, mes, dia))
        except ValueError:
            pass
    return min(datas, key=lambda d: abs((d - hoje).days)) if datas else None


def nome_do_dia(data):
    return "quarta" if data.weekday() == QUARTA else "segunda"


def descricao(versao, servicos, app, app_servicos=(), insider=None, com_app=True):
    linhas = []
    if com_app:
        linhas += ["--- App ---", f"Imagem do crm: {app or A_DEFINIR}"]
        linhas += [f"Imagem do serviço {rot}: {tag}" for rot, tag in app_servicos]
        linhas += ["", ""]
    linhas += ["--- Insider ---", f"Imagem do crm: {insider or versao}"]
    linhas += [f"Imagem do serviço {rot}: {tag}" for rot, tag in servicos]
    return "\n".join(linhas)


def _secao(l):
    """'--- Insider --- 10/11' e '--- Insider ---' são a mesma seção."""
    m = re.match(r"-+\s*(\w+)", l)
    return m.group(1) if m else l


def mesclar(antiga, nova):
    """Mantém o que alguém já preencheu à mão: linha "chave: valor" só é trocada se estava 'a definir';
    cabeçalho de seção editado fica; linha à mão que o modelo não tem (outro serviço, nota) fica no fim
    da seção. Só "Imagem do serviço ..." é do script: a que saiu da lista sai da descrição."""
    if not antiga:
        return nova
    feitas, cabecalhos, extras = {}, {}, {}
    chaves_novas, secao = set(), ""
    for l in nova.splitlines():
        if l.startswith("---"):
            secao = _secao(l)
        elif ":" in l:
            chaves_novas.add((secao, l.split(":")[0]))
    secao = ""
    for l in antiga.splitlines():
        if l.startswith("---"):
            secao = _secao(l)
            cabecalhos[secao] = l
        elif ":" in l and (secao, l.split(":")[0]) in chaves_novas:
            do_script = (secao, l.split(":")[0]) in DO_SCRIPT or (secao == "App" and l.startswith("Imagem do serviço "))
            if A_DEFINIR not in l and not do_script:
                feitas[(secao, l.split(":")[0])] = l
        elif l.strip() and not (l.startswith("Imagem do serviço ") and secao != "App") and l != f"Vue: {A_DEFINIR}" \
                and not (l.startswith("Vue:") and (secao, "Imagem do serviço Vue") in chaves_novas):
            extras.setdefault(secao, []).append(l)
    saida, secao = [], ""
    linhas = nova.splitlines()
    for n, l in enumerate(linhas):
        if l.startswith("---"):
            secao = _secao(l)
            saida.append(cabecalhos.get(secao, l))
            continue
        saida.append(feitas.get((secao, l.split(":")[0]), l) if ":" in l else l)
        fim_da_secao = n + 1 == len(linhas) or linhas[n + 1].startswith("---") or not linhas[n + 1].strip()
        if secao and l.strip() and fim_da_secao:
            saida += extras.pop(secao, [])
    for secao, resto in extras.items():  # seção que o modelo não tem: vai inteira, com o cabeçalho
        saida += ["", cabecalhos[secao]] + resto if secao in cabecalhos else resto
    return "\n".join(saida)


def valores_da_versao():
    return engage.valores(PROJETO_DOS_VALORES, CAMPO)


def versoes_preparadas(depois_de):
    return sorted((v for v in valores_da_versao() if RE_VERSAO.match(v) and chave(v) > chave(depois_de)),
                  key=chave)


def sobras_da_anterior(anterior):
    sobras = {}
    for k in projetos_da_versao():
        existentes = set(engage.valores(k, CAMPO))
        for v in (anterior, "vue" + anterior[1:]):
            if v not in existentes:
                continue
            for i in engage.buscar(k, f"{CAMPO}: {v}", campos=(CAMPO,)):
                estado = campo(i, "State")
                if i["idReadable"].startswith("PID-"):
                    continue
                if estado == ESTADO_APROVADO or estado in ESTADOS_ENCERRADOS:
                    continue
                sobras[i["idReadable"]] = (i, f"sobra da {v} ({estado})")
    return sobras


def separar_a_pedido(entram):
    pedidos = set(os.environ.get("SEM_TICKET", "").split())
    return [i for i in entram if i not in pedidos], [i for i in entram if i in pedidos]


def separar_so_pr(achados, com_commit):
    so_pr = {}
    for s in list(achados):
        for i in [i for i, onde in achados[s].items() if onde[0].startswith("PR ")]:
            so_pr.setdefault(i, {})[s] = achados[s].pop(i)[0]
        if not achados[s] and s not in com_commit:
            del achados[s]
    return so_pr


def motivos_de_entrada(versao):
    return (("commit", "código no ramo de teste, ainda sem tag"), ("citado", "projeto sem clone, citado no ticket"),
            ("campo", f"já com a {versao} no campo, sem código novo"))


def ordenar_nomes(nomes):
    return sorted(nomes, key=lambda n: (projeto_de(n), int(n.split()[0].split("-")[1])))


def linhas_do_mapa(titulo, mapa, ordem):
    total = sum(len(nomes) for grupos in mapa.values() for nomes in grupos.values())
    linhas = [f"  {titulo} ({total}):"]
    for motivo in (m for m in ordem if m in mapa):
        grupos = mapa[motivo]
        em_ordem = sorted(grupos, key=lambda g: (chave(g), g), reverse=motivo == FORA_PUBLICADO)
        partes = [(f"{g}: " if g else "") + " ".join(ordenar_nomes(grupos[g])) for g in em_ordem]
        linhas.append(f"    {motivo} ({sum(map(len, grupos.values()))}): {' · '.join(partes)}")
    return linhas


def contagem_por_projeto(chaves):
    projetos = [projeto_de(i) for i in chaves]
    return " · ".join(f"{k} {projetos.count(k)}" for k in sorted(set(projetos)))


def vai_para_o_bot(chave, issue):
    return (chave.split("-")[0] == PROJETO_DO_BOT and campo(issue, "State") == "Novo" and not issue.get("responsavel")
            and not issue.get("pelo_codigo") and issue.get("tipo") != "tarefa"
            and not set(issue.get("tags") or []) & TAGS_FORA_DO_BOT)


def gravar_no_engage(versao, faltam_valor, entram, por_id, existente, titulo, desc):
    sem_admin = []
    for k in faltam_valor:
        try:
            engage.criar_valor(k, versao, CAMPO)
        except engage.PrecisaSerAdmin:
            sem_admin.append(k)
    if sem_admin:
        erro(f"o valor {versao} falta no campo {CAMPO} de {', '.join(sem_admin)} e o token não é admin "
             f"(precisa_ser_admin); peça a um admin que crie e rode de novo. Nenhum ticket gravado", 5)
    for i in entram:
        if campo(por_id[i], CAMPO) != versao:
            engage.por_campo(i, CAMPO, versao)
        if vai_para_o_bot(i, por_id[i]):
            engage.por_responsavel(i, BOT)
    if existente:
        pid = existente[0]["idReadable"]
        if existente[0].get("description") != desc:
            engage.por_descricao(pid, desc)
        return pid
    return engage.criar(PROJETO_DA_VERSAO, titulo, desc, PID_TIPO, PID_PRIORIDADE, RESPONSAVEL,
                        {**PID_CAMPOS, CAMPO: versao})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--versao", required=True)
    ap.add_argument("--plano", action="store_true")
    ap.add_argument("--montagem", action="store_true")
    ap.add_argument("--trocar", nargs="+", default=[], metavar="ID",
                    help="tickets cuja Versão de outra linha (ex.: vue26.4.005) pode ser trocada, já confirmado")
    ap.add_argument("--manter", nargs="+", default=[], metavar="ID",
                    help="tickets que ficam na Versão de outra linha e fora desta, já confirmado")
    ap.add_argument("--ticket", action="store_true",
                    help="só refaz a descrição do ticket de versão que já existe (depois de um hotfix) e sai")
    ap.add_argument("--candidatos", action="store_true",
                    help="imprime os serviços com commit desde a última versão (slug, n, ramo, clone, avisos) e sai")
    ap.add_argument("--outros-material", action="store_true",
                    help="imprime em JSON os commits da versão sem ticket nela e sai")
    ap.add_argument("--outros", metavar="ARQUIVO",
                    help="JSON com o agrupamento em tickets \"Outros ajustes\" (ver SKILL.md)")
    ap.add_argument("--preparada", action="store_true",
                    help="--versao é a última tag principal: imprime a versão do campo Versão depois dela, se houver, e sai")
    ap.add_argument("--subida", action="store_true",
                    help="imprime 'segunda|quarta<TAB>DD/MM' da subida da versão (pelo ticket de versão, ou pela data de hoje) e sai")
    a = ap.parse_args()
    RE_VERSAO.match(a.versao) or erro(f"versão inválida: {a.versao} (esperado vYY.T.NNN)")

    if a.preparada:
        preparadas = versoes_preparadas(a.versao)
        if len(preparadas) > 1:
            erro(f"mais de uma versão depois de {a.versao} no campo {CAMPO}: {' '.join(preparadas)}; resolva à mão")
        if preparadas:
            print(preparadas[0])
        return
    if a.subida:
        data = None
        if valor_existe(a.versao, PROJETO_DA_VERSAO):
            for t in engage.buscar(PROJETO_DA_VERSAO, f"{CAMPO}: {a.versao}", campos=(CAMPO,), limite=5):
                data = data or subida_do_titulo(t["summary"])
        data = data or proxima_subida()
        print(f"{nome_do_dia(data)}\t{data:%d/%m}")
        return

    crm = os.environ.get("REPO") or git(".", "rev-parse", "--show-toplevel").strip()
    crm_slug = slug(crm).split("/")[1]
    conf = carregar_conf()

    # 1. Tickets aptos e os projetos onde cada um tem commit ou PR.
    so_git = a.candidatos or a.ticket
    aptos = [] if so_git else aptos_do_engage()
    pendentes = {} if so_git else pendentes_do_engage()
    por_id = {**pendentes, **{i["idReadable"]: i for i in aptos}}
    anterior = ultima_principal(crm, antes_de=a.versao)
    sobras = {}
    if not so_git and anterior:
        sobras = sobras_da_anterior(anterior)
        for i, (issue, _) in sobras.items():
            por_id.setdefault(i, issue)
    na_versao = {} if so_git else {i: issue for i, (issue, _) in sobras_da_anterior(a.versao).items()
                                   if campo(issue, CAMPO) == a.versao}
    for i, issue in na_versao.items():
        por_id.setdefault(i, {**issue, "pelo_codigo": True})
    citados = {}  # slug -> ids que citam o repo no texto
    for i in aptos:
        texto = (i.get("description") or "") + " ".join(c.get("text") or "" for c in i.get("comments", []))
        for s in set(re.findall(r"bitbucket\.org/%s/([A-Za-z0-9._-]+)" % WORKSPACE, texto)):
            citados.setdefault(s.lower(), set()).add(i["idReadable"])

    clones = clones_locais(os.path.dirname(crm))
    clones[crm_slug] = crm
    achados = {}  # slug -> {id: ["commit", "PR #1"]}
    chave_antiga, vistos, fica_fora, so_hotfix, citacoes = {}, set(), {}, {}, {}
    for s in sorted(set(clones) | set(citados)):
        if s in clones:
            repo = clones[s]
            ramo = ramo_de_teste(repo, s)
            if not ramo:
                continue
            buscar(repo)
            base = ultima_principal(repo, antes_de=a.versao) if s == crm_slug else base_do_servico(repo, s, ramo, a.versao)[0]
            commits, de_hotfix, citados_no_ramo = set(), {}, {}
            if not so_git:
                em_hotfix = {} if conf.get(s, ("",))[0] == "fora" else publicados_em_hotfix(repo, base, a.versao, ramo)
                commits, de_hotfix, citados_no_ramo = ids_em_commits(repo, ramo, base, ramos_de_producao(s), em_hotfix)
        else:
            ramo, commits, de_hotfix, citados_no_ramo = None, set(), {}, {}
        for i, shas in citados_no_ramo.items():
            citacoes.setdefault(i, {})[s] = shas
        try:
            prs = {} if so_git else ids_em_prs(f"{WORKSPACE}/{s}")
        except SystemExit:
            if s in clones:
                raise
            print(f"AVISO: {s}: PRs não lidos (sem acesso?); fica pelo que o ticket cita", file=sys.stderr)
            prs = {}
        if not so_git:
            novos, nao_entram = tickets_citados((commits | set(de_hotfix) | set(prs)) - vistos, por_id)
            vistos |= commits | set(de_hotfix) | set(prs)
            juntar_no_mapa(fica_fora, nao_entram)
            for citada, atual in novos.items():
                por_id[atual["idReadable"]] = atual
                if atual["idReadable"] != citada:
                    chave_antiga[atual["idReadable"]] = citada
        for atual, antiga in chave_antiga.items():
            if antiga in commits:
                commits.add(atual)
            if antiga in prs:
                prs.setdefault(atual, prs[antiga])
            if antiga in de_hotfix:
                de_hotfix.setdefault(atual, de_hotfix[antiga])
        for i in set(de_hotfix) & set(por_id):
            so_hotfix[i] = max(de_hotfix[i], so_hotfix.get(i, de_hotfix[i]), key=chave)
        for i in por_id:
            onde = (["commit"] if i in commits else []) + (["PR " + ", ".join(f"#{n}" for n in prs[i])] if i in prs else [])
            if not onde and i not in sobras and i in citados.get(s, ()) and s not in clones and campo(por_id[i], "State") == ESTADO:
                onde = ["citado no ticket"]
            if onde and i in chave_antiga:
                onde.append(f"citado como {chave_antiga[i]}")
            if onde:
                achados.setdefault(s, {})[i] = onde

    # Candidatos a tag: todo serviço com ramo de teste, cada um com o que o ramo traz desde a
    # última versão que ele já contém. Quem decide quais recebem a tag é quem acionou a skill.
    candidatos = {}  # slug -> {"n", "base", "ramo", "avisos"}
    for s, repo in sorted(clones.items()):
        if s == crm_slug or conf.get(s, ("",))[0] == "fora":
            continue
        ramo = ramo_da_versao(repo, s) if ramo_de_teste(repo, s) else None
        if not ramo:
            continue
        base, fora_do_ramo = base_do_servico(repo, s, ramo, a.versao)
        avisos = []
        if contem(repo, a.versao, None):
            avisos.append(f"já tem {a.versao}" + ("" if contem(repo, a.versao, ramo) else f", fora de {ramo}"))
        if s in TAG_PROPRIA and imagem_do_servico(repo, s, a.versao):
            avisos.append(f"já tem {imagem_do_servico(repo, s, a.versao)} da {a.versao}")
        n = len(commits_da_versao(repo, base, ramo, *ramos_de_producao(s)))
        candidatos[s] = {"n": n, "base": base, "ramo": ramo, "avisos": avisos, "fora_do_ramo": fora_do_ramo}
        if n:
            achados.setdefault(s, {})

    if a.candidatos:
        for s, c in sorted(candidatos.items()):
            if c["n"]:
                print("\t".join([s, str(c["n"]), c["ramo"], clones[s], "; ".join(c["avisos"]) or "-"]))
        return

    prs_abertos = separar_so_pr(achados, {s for s, c in candidatos.items() if c["n"]})

    # Quem sobe na segunda. Projeto com ticket ou commit que a lista não conhece trava a gravação.
    # SEM_SERVICO="slug1 slug2": candidatos que quem acionou deixou fora desta versão.
    sem_servico = set(os.environ.get("SEM_SERVICO", "").split())
    a_confirmar = sorted(s for s in achados if s != crm_slug and s not in conf and s not in sem_servico)
    montada = contem(crm, a.versao, None)
    servicos = []
    for s in sorted(achados):
        if s == crm_slug or s in sem_servico or conf.get(s, ("",))[0] != "entra":
            continue
        tag = imagem_do_servico(clones[s], s, a.versao) if s in clones else None
        if tag or not montada:
            servicos.append((conf[s][1], tag or (A_DEFINIR if s in TAG_PROPRIA else a.versao)))
    origem, so_fora, tipos = {}, {}, {}
    for s, ids in achados.items():
        situacao = "entra" if s == crm_slug else conf.get(s, ("a confirmar",))[0]
        for i, onde in ids.items():
            alvo = origem if situacao in ("entra", "a confirmar") else so_fora
            alvo.setdefault(i, []).append(f"{s} ({'; '.join(onde)})" + ("" if situacao == "entra" else f" [{situacao}]"))
            if alvo is origem:
                tipos.setdefault(i, set()).add(onde[0].split()[0])
    for i, (_, motivo) in sobras.items():
        if i in origem:
            origem[i].append(motivo)
    publicados = {}
    for s in [crm_slug] + sorted(k for k in clones if conf.get(k, ("",))[0] == "entra" and k != crm_slug):
        faltam = set(pendentes) - set(origem)
        achadas = publicado_em_tag_propria(clones[s], s, faltam) if s in TAG_PROPRIA else publicado_em(clones[s], faltam, a.versao)
        for i, tag in achadas.items():
            if i not in publicados or chave(tag) > chave(publicados[i][0]):
                publicados[i] = (tag, s)
    for i in set(na_versao) | {i for i in prs_abertos if campo(por_id[i], CAMPO) == a.versao}:
        if i not in origem and i not in so_fora:
            origem[i] = [f"já com a {a.versao} no campo"]
            tipos[i] = {"campo"}
    for i, onde in prs_abertos.items():
        if i in origem:
            origem[i] += [f"{s} ({pr})" for s, pr in onde.items()]
        else:
            numeros = ", ".join(pr.removeprefix("PR ") for pr in onde.values())
            agrupar(fica_fora, FORA_SO_PR, f"{i} (PR {numeros})", " + ".join(onde))
    limite = principal_mais_antiga_que_troca(crm, a.versao)
    sem_troca = {i: motivo for i in origem if (motivo := motivo_de_nao_trocar(por_id[i], a.versao, limite))}
    for i, motivo in sem_troca.items():
        agrupar(fica_fora, motivo, i, campo(por_id[i], CAMPO))
    entram = ordenar(set(origem) - set(sem_troca))
    # Versão de outra linha (Vue, hotfix do Vue...) no campo: trocar apaga a dela; só com confirmação.
    outra_linha = [i for i in entram if campo(por_id[i], CAMPO) and campo(por_id[i], CAMPO) != a.versao
                   and not RE_BACKEND.match(campo(por_id[i], CAMPO)) and not RE_VUE.match(campo(por_id[i], CAMPO))
                   and i not in a.trocar and i not in sobras]
    # Confirmado que fica na outra linha: sai desta versão sem mexer no campo.
    mantidos = [i for i in outra_linha if i in a.manter]
    entram = [i for i in entram if i not in mantidos]
    outra_linha = [i for i in outra_linha if i not in mantidos]
    entram, a_pedido = separar_a_pedido(entram)
    outra_linha = [i for i in outra_linha if i not in a_pedido]

    for i in a_pedido:
        agrupar(fica_fora, FORA_A_PEDIDO, i)
    for i in mantidos:
        agrupar(fica_fora, FORA_OUTRA_LINHA, i, campo(por_id[i], CAMPO))
    for i in so_fora:
        if i not in origem and i not in prs_abertos:
            agrupar(fica_fora, FORA_NAO_SOBE, i, ", ".join(s for s in achados if i in achados[s]))
    com_trabalho = set(so_hotfix) | set(origem) | set(so_fora) | set(prs_abertos)
    so_citados = agrupar_so_citados({i: onde for i, onde in citacoes.items() if i not in vistos}, por_id, com_trabalho, fica_fora)
    for i in set(so_hotfix) - set(origem) - set(so_fora) - set(prs_abertos):
        agrupar(fica_fora, FORA_HOTFIX, i, so_hotfix[i])
    for i in set(sobras) - com_trabalho - so_citados:
        agrupar(fica_fora, FORA_SOBRA, i, campo(por_id[i], CAMPO))
    sem_codigo = []
    for i in set(pendentes) - set(sobras) - com_trabalho - so_citados:
        if i in publicados:
            agrupar(fica_fora, FORA_PUBLICADO, i, publicados[i][0])
        elif campo(por_id[i], CAMPO):
            agrupar(fica_fora, FORA_SEM_CODIGO, i, campo(por_id[i], CAMPO))
        else:
            sem_codigo.append(i)
    entradas = {}
    for i in entram:
        motivo = next(texto for tipo, texto in motivos_de_entrada(a.versao) if tipo in tipos[i])
        agrupar(entradas, motivo, i)

    servicos_slug = [s for s in sorted(achados) if s != crm_slug and conf.get(s, ("",))[0] == "entra"
                     and s not in sem_servico]
    if a.outros_material or a.outros:
        if a_confirmar or outra_linha:
            erro("resolva o que está A CONFIRMAR antes dos Outros ajustes", 5)
        mat = material_outros(crm, crm_slug, clones, servicos_slug, a.versao, entram)
        if a.outros_material:
            json.dump(mat, sys.stdout, ensure_ascii=False, indent=1)
            print()
            return

    # 2. Ticket de versão.
    faltam_valor = projetos_sem_o_valor(a.versao, sorted({projeto_de(i) for i in entram}))
    tem_valor = valor_existe(a.versao)
    # Sem o valor no campo, a busca por ele é recusada pelo Engage: não há ticket de versão ainda.
    existente = ticket_de_versao(a.versao)
    subida = (subida_do_titulo(existente[0]["summary"]) if existente else None) or proxima_subida()
    titulo = f"Versão - {subida:%d/%m}"
    com_app = subida.weekday() != QUARTA
    # App = o que está no insider hoje: a principal anterior com o hotfix mais recente criado até
    # agora. A linha é do script (DO_SCRIPT): cada rodada a refaz com o hotfix mais novo.
    app = mais_recente_da(crm, anterior) if anterior else None
    app_servicos = []
    for s in sorted(APP_TAMBEM):
        tag = imagem_do_servico(clones[s], s, anterior) if anterior and s in clones else None
        if tag:
            app_servicos.append((conf[s][1], tag))
    insider = mais_recente_da(crm, a.versao) if montada else None
    desc = descricao(a.versao, servicos, app, app_servicos, insider, com_app)
    if existente:
        desc = mesclar(existente[0].get("description"), desc)

    if a.ticket:
        if not existente:
            print(f"Ticket de versão de {a.versao}: não existe; nada feito")
            return
        pid = existente[0]["idReadable"]
        print(f"Ticket de versão: {pid} ({existente[0]['summary']})")
        print("  " + desc.replace("\n", "\n  "))
        if a.plano:
            print("(plano: nada gravado)")
        elif engage.por_descricao(pid, desc):
            print(f"Pronto: descrição de {pid} atualizada")
        else:
            print("Descrição já estava em dia")
        return

    print(f"Versão:  {a.versao}  (campo {CAMPO}: {'criar em ' + ', '.join(faltam_valor) if faltam_valor else 'já existe'})")
    print(f"Subida:  {nome_do_dia(subida)} {subida:%d/%m}" + ("" if com_app else " (só insider, sem App)"))
    print(f"Mapa da {a.versao}:")
    print("\n".join(linhas_do_mapa("Entra", entradas, [texto for _, texto in motivos_de_entrada(a.versao)])
                    + linhas_do_mapa("Fica fora", fica_fora, MOTIVOS_DE_FORA)))
    if sem_codigo:
        print(f"  Em estado de validação, sem versão e sem código achado ({len(sem_codigo)}): {contagem_por_projeto(sem_codigo)}")
    conferidos = [crm_slug, *servicos_slug]
    ambientes = dict(zip(conferidos, em_paralelo(lambda s: ler_ambiente(clones.get(s), s), conferidos)))
    print("\n".join(linhas_do_ambiente(ambientes, entram, chave_antiga)))
    print(f"Entram ({len(entram)}):")
    for i in entram:
        atual = campo(por_id[i], CAMPO)
        marca = "" if atual in (None, a.versao) else (f"  [A CONFIRMAR: tem {atual}]" if i in outra_linha else f"  [troca {atual}]")
        print(f"  {i}  {' + '.join(origem[i])}{marca}  {por_id[i]['summary'][:80]}")
    para_o_bot = [i for i in entram if vai_para_o_bot(i, por_id[i])]
    if para_o_bot:
        print(f"Vão para o {BOT} (Novo, sem responsável): {' '.join(para_o_bot)}")
    print(f"Serviços na versão: {', '.join(rot for rot, _ in servicos) or 'nenhum'}")
    print("Candidatos a tag (todo serviço com ramo de teste):")
    for s, c in sorted(candidatos.items()):
        if not c["n"]:
            continue
        situacao = "fora (SEM_SERVICO)" if s in sem_servico else conf.get(s, ("a confirmar",))[0]
        avisos = f"  AVISO: {'; '.join(c['avisos'])}" if c["avisos"] else ""
        montar = f"  (montar com ALPHA={c['ramo']})" if s in RAMO_DA_VERSAO else ""
        fora = f" ({c['fora_do_ramo']})" if c["fora_do_ramo"] else ""
        if s in TAG_PROPRIA:
            montar = f"  (tag própria {TAG_PROPRIA[s]['tag']}...; atualiza {TAG_PROPRIA[s]['producao']})"
        print(f"  {s} [{situacao}]: {c['n']} commit(s) em {' e '.join([c['ramo'], *ramos_de_producao(s)])} desde {c['base'] or '-'}{fora}{avisos}{montar}")
    parados = [s for s, c in sorted(candidatos.items()) if not c["n"]]
    print(f"  sem commit desde a última versão: {', '.join(parados) or '-'}")
    if existente:
        print(f"Ticket de versão: {existente[0]['idReadable']} ({existente[0]['summary']}) — atualizar descrição")
    else:
        print(f"Ticket de versão: criar \"{titulo}\" no PID para {RESPONSAVEL}")
    print("  " + desc.replace("\n", "\n  "))
    if a_confirmar:
        print(f"A CONFIRMAR: {', '.join(a_confirmar)} tem ticket que entra ou commit da versão e não está em {CONF}.")
        print("  Sobe na versão de bugfix de segunda? Pergunte a quem acionou e registre lá (entra|fora).")
    if outra_linha:
        print(f"A CONFIRMAR: {' '.join(outra_linha)} já têm versão de outra linha no campo {CAMPO}; trocar apaga a dela.")
        print("  Pergunte a quem acionou e rode de novo com --trocar <IDs> ou --manter <IDs>.")
    if a.plano:
        if a.outros:
            outros(a, mat, False, ambientes, tem_valor)
        print("(plano: nada gravado)")
        return
    if a_confirmar or outra_linha:
        erro("há projeto a confirmar; nada gravado", 5)

    # 3. Gravar.
    pid = gravar_no_engage(a.versao, faltam_valor, entram, por_id, existente, titulo, desc)
    print(f"Pronto: {a.versao} em {len(entram)} tickets; ticket de versão {pid}")
    print(engage.link(pid))
    if a.outros:
        outros(a, mat, True, ambientes)


if __name__ == "__main__":
    main()
