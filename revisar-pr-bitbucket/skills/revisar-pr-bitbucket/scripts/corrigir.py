#!/usr/bin/env python3
"""Esteira de correção: leva ao corretor os PRs que a triagem do revisor deixou com achado.

Não tem cron: a rodada de triagem (`cron.py`) dispara este script assim que termina, se deixou PR
na fila. Sem argumento ele esvazia a fila, um PR por vez, e sai. Um lock próprio
($REVISOR_DIR/corretor.lock) garante um corretor só de cada vez, sem disputar com as rodadas de revisão.

À mão:
  corrigir.py --pr 123            só este PR (precisa estar na fila)
  corrigir.py --reabrir 123       PR que já recebeu request changes: monta a fila a partir dos
                                  comentários do PR e roda
  corrigir.py ... --so-resolvido  publica só se o veredito for aprovado; senão o PR fica exatamente
                                  como estava (sem push, comentário nem marca)
  corrigir.py ... --ensaio        faz as voltas e mostra o que publicaria; não dá push nem escreve
                                  no Bitbucket, e deixa a cópia da branch para conferir
                                  (o PR sai da fila ao fim do ensaio)

O que faz, por PR na fila ($REVISOR_DIR/trabalho/correcao/<pr>/ com achados.md e marca.json,
deixados pela triagem — `cron.py` com $CORRETOR_CLAUDE definido):
  1. Cria uma cópia da branch (git worktree) em $CORRETOR_DIR/pr-<pr>. Se a branch está atrás do
     destino, traz o destino para ela (merge na cópia): sem conflito, o merge já sai commitado; com
     conflito, resolver é trabalho do corretor, conferido pelo revisor. Isso só sobe junto com outra
     mudança ou com o conflito resolvido, e sobe como rebase: a branch é refeita em cima do destino num
     commit só, com o autor do PR, e vai com push --force-with-lease (um merge do destino na branch volta
     a conflitar no rebase do validador e do merge).
  2. Até $CORRETOR_VOLTAS voltas: o corretor (skill corrigir-pr) mexe na cópia e responde achado
     por achado; o revisor, em modo portão, confere a mudança e a resposta e dá o veredito.
  3. Publica conforme o veredito. Quem comenta é sempre o revisor, num comentário só; o corretor só dá push:
     aprovado  commit + push + comentário do que foi corrigido + aprovação (sem mudança: só aprova)
               o comentário lista também o que ficou de fora sem bloquear
     parcial   commit + push + comentário (o corrigido e o que ficou para o dev) + request changes
     sem acordo ao fim das voltas: descarta a mudança; comentário com os achados + request changes
  Sem o destino trazido, o commit vai em cima da branch, sem force-push. Se a branch andou no meio, nada
  é publicado e o PR volta para a triagem. PR que veio só pelo conflito com o destino (a triagem não o revisou) e
  foi resolvido: só o push, sem marca nem comentário; com o commit novo ele volta para a revisão.

Ambiente (além do que cron.py já usa):
  CORRETOR_CLAUDE     comando do Claude Code do corretor, com as permissões dele (obrigatório)
  CORRETOR_MODELO     modelo do Claude do corretor (vira --model; sem ele, o padrão do Claude Code).
                      O portão usa o REVISOR_MODELO, como a rodada do revisor
  CORRETOR_DIR        onde ficam as cópias das branches (padrão: ~/corretor)
  BUGFIX_DIR          pasta do agente de bugfix (padrão: ~/bugfix). Em PR da branch dele, o diagnóstico
                      e as tentativas ($BUGFIX_DIR/trabalho/<ticket>/) vão ao corretor como contexto do autor
  CORRETOR_VOLTAS     voltas corretor/revisor por PR (padrão: 5)
  CORRETOR_MAX        PRs por execução (padrão: 10)
  CORRETOR_TIMEOUT    minutos até cortar cada sessão (padrão: 40)
  CORRETOR_VERIFICAR  comando de verificação que o corretor deve rodar na cópia (ex.: um script
                      que compila e roda os testes); entra no pedido
  CORRETOR_SUITE      comando que roda a suíte completa de testes na cópia e imprime, um por linha,
                      os testes que falharam; saída diferente de 0 = a suíte não rodou (não compilou).
                      Com ele, depois que o revisor aceita a mudança, a suíte roda onde o PR vai parar:
                      o destino atual com a branch e a mudança por cima, comparado com o destino sozinho
                      (com o destino já trazido para a branch, a comparação é na própria cópia).
                      Teste que passa sem o PR e falha com ele volta para o corretor como achado
                      (ele arruma o teste, se o teste fixava o comportamento que o ticket muda, ou
                      conserta a mudança), e sem resolver nada é publicado. Teste que já falhava no
                      destino não conta.
  LIMITE_PAUSA        arquivo da pausa por limite de uso da conta (ver cron.py). Com o limite estourado, a sessão
                      volta na hora: o corretor para, sem publicar, sem contar volta e com o PR na fila; sai também
                      sem fazer nada enquanto a pausa valer
  CORRETOR_GIT_NAME, CORRETOR_GIT_EMAIL   autor do commit (obrigatórios para publicar)
  CORRETOR_BITBUCKET_TOKEN  access token do repositório só do corretor (Repositories: write; Pull
                      requests: write). Com ele o corretor tem identidade própria no Bitbucket: o push
                      sai com o nome desse token; o comentário e a aprovação ou o request changes
                      saem com a credencial do revisor. O token não chega
                      a nenhuma sessão do Claude. Sem ele, o push usa o remoto do clone e tudo o que é
                      escrito no PR sai com a credencial do revisor.
"""
import argparse, datetime, fcntl, json, os, pathlib, re, shlex, shutil, subprocess, sys, time

import bitbucket
import clone
import grupo
import passos
import porta_tracker
import prioridade

HERE = pathlib.Path(__file__).resolve().parent
CLONE = os.environ.get("REVISOR_CLONE")
DIR = pathlib.Path(os.environ.get("REVISOR_DIR", "~/revisor")).expanduser()
WORK = DIR / "trabalho" / "correcao"
TREES = pathlib.Path(os.environ.get("CORRETOR_DIR", "~/corretor")).expanduser()
REVISOR = shlex.split(os.environ.get("REVISOR_CLAUDE", "claude")) + (["--model", os.environ["REVISOR_MODELO"]] if os.environ.get("REVISOR_MODELO") else [])
CORRETOR = shlex.split(os.environ.get("CORRETOR_CLAUDE", "")) + (["--model", os.environ["CORRETOR_MODELO"]] if os.environ.get("CORRETOR_MODELO") else [])
AGENT_BRANCH = os.environ.get("REVISOR_BRANCH_AGENTE", "agente/")
BUGFIX = pathlib.Path(os.environ.get("BUGFIX_DIR", "~/bugfix")).expanduser()
VOLTAS = int(os.environ.get("CORRETOR_VOLTAS", "5"))
MAX = int(os.environ.get("CORRETOR_MAX", "10"))
TIMEOUT = int(os.environ.get("CORRETOR_TIMEOUT", "40")) * 60
VERIFY = os.environ.get("CORRETOR_VERIFICAR")
FIXER_TOKEN = os.environ.get("CORRETOR_BITBUCKET_TOKEN")
SUITE = os.environ.get("CORRETOR_SUITE")
SECRET = re.compile(r"TOKEN|SECRET|PASSWORD|BITBUCKET_|YOUTRACK_|TEAMCITY_")

HEAD = "Rodada automática, sem ninguém acompanhando: não pergunte nada. "
ASK_FIX = ("/revisar-pr-bitbucket:corrigir-pr " + HEAD + "PR #{pr} ({branch} -> {dest}), volta {v} de {n}. O diretório atual é a sua "
           "cópia da branch.{merged} Achados: {work}/achados.md.{prev} Tickets (JSON): {issues}.{context}{author}{verify} Escreva "
           "{work}/resposta.md e, se mudar código, {work}/commit.txt. Responda em português.")
ASK_GATE = ("/revisar-pr-bitbucket " + HEAD + "Modo portão, PR #{pr} ({branch} -> {dest}), volta {v} de {n}{last}. "
            "O diretório atual é a cópia da branch com a mudança do corretor sem commit.{merged_gate} Pasta: {work} "
            "(achados.md e resposta.md). Tickets (JSON): {issues}.{context} Entregue {work}/veredito.json e regrave "
            "{work}/achados.md. Responda em português.")


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def log(msg):
    print(now(), msg, flush=True)


def git(*args, cwd=None):
    r = subprocess.run(["git", *args], cwd=cwd or CLONE, capture_output=True, text=True)
    return r.returncode, (r.stdout if r.returncode == 0 else r.stderr).strip()


def author(pr, branch):
    """O que o autor do PR já sabe, para o corretor não repetir caminho descartado. Só o corretor recebe:
    o revisor julga às cegas e lê a descrição depois, como alegação."""
    where = f"a descrição do PR (`bitbucket.py describe {pr}`)"
    if branch.startswith(AGENT_BRANCH):
        names = [branch[len(AGENT_BRANCH):]]
        names += [c for c in porta_tracker.chaves_equivalentes(names[0]) if c not in names]
        diag = next((d for n in names if (d := BUGFIX / "trabalho" / n).is_dir()), None)
        if diag:
            where += f" e o trabalho do agente de bugfix em {diag} (diagnostico.json, plano.md, tentativas/*/sessao.log)"
    return (f" O que o autor já sabe está em {where}: causa que ele achou, o que tentou e descartou. Use para não "
            "repetir caminho descartado; não é evidência — o que vale é o código.")


class BranchAndou(Exception):
    pass


def conferir(work, branch, head):
    clone.fetch(CLONE)
    if not work.is_dir() or git("rev-parse", "--short=12", f"origin/{branch}")[1] != head:
        raise BranchAndou()


MARCADOR = "^<<<<<<<( |$)"


def marcadores(tree, dest):
    check = subprocess.run(["git", "diff", "--check", "HEAD"], cwd=tree, capture_output=True, text=True).stdout
    found = {line.split(":")[0] for line in check.splitlines() if "conflict marker" in line}
    rc, out = git("grep", "-l", "-E", MARCADOR, cwd=tree)
    if rc == 0:
        found |= set(out.splitlines())
    rc, out = git("grep", "-l", "-E", MARCADOR, f"origin/{dest}", cwd=tree)
    already = {line.split(":", 1)[1] for line in out.splitlines()} if rc == 0 else set()
    return sorted(found - already)


class LimiteDeUso(Exception):
    """A conta bateu o limite de uso: a sessão não fez nada, e a correção para sem publicar nem contar volta."""


def session(cmd, prompt, cwd, env, out):
    """Uma sessão do Claude sem supervisão; a saída vai para `out` e os passos para <out>.passos.jsonl. Devolve como
    terminou. Levanta LimiteDeUso se a conta está sem limite."""
    try:
        end = f"saiu com {passos.run(cmd, prompt, cwd, env, out, TIMEOUT)}"
    except subprocess.TimeoutExpired:
        return f"cortada aos {TIMEOUT // 60} min"
    cut = passos.limite(out)
    if cut:
        raise LimiteDeUso(cut)
    return end


def suite(tree, out):
    """Roda a suíte completa na cópia. Devolve o conjunto dos testes que falharam, ou None se não rodou."""
    if not pathlib.Path(out).parent.is_dir():
        raise BranchAndou()
    with open(out, "w") as err:
        try:
            r = grupo.run(SUITE, shell=True, cwd=tree, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=err, text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return None
    return {line.strip() for line in r.stdout.splitlines() if line.strip()} if r.returncode == 0 else None


def scratch(name, ref):
    """Cópia descartável do repo em `ref`, ou None."""
    path = TREES / name
    git("worktree", "remove", "--force", str(path))
    return path if git("worktree", "add", "--detach", str(path), ref)[0] == 0 else None


def bring(tree, dest):
    """Traz o destino para a cópia da branch, se ela está atrás: "limpo" (merge commitado), "conflito"
    (merge parado, para o corretor resolver) ou None (não estava atrás, ou não deu para tentar)."""
    name, email = os.environ.get("CORRETOR_GIT_NAME"), os.environ.get("CORRETOR_GIT_EMAIL")
    if not (name and email) or git("rev-list", "--count", f"HEAD..origin/{dest}", cwd=tree)[1] in ("", "0"):
        return None
    rc, _ = git("-c", f"user.name={name}", "-c", f"user.email={email}", "merge", "--no-edit", "-q",
                "-m", f"Merge da {dest} na branch do PR", f"origin/{dest}", cwd=tree)
    if rc == 0:
        return "limpo"
    if git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=tree)[0] == 0 and git("diff", "--name-only", "--diff-filter=U", cwd=tree)[1]:
        return "conflito"
    git("merge", "--abort", cwd=tree)
    return None


def linear(tree, dest, head, pr, name, email):
    """Refaz a cópia em cima do destino (o mesmo que foi trazido): um commit só, com o conteúdo final dela (o
    trabalho do PR, o conflito resolvido e a correção). Autor: o do último commit do PR; quem commita: o
    corretor. Devolve o hash novo, ou None se não deu."""
    # a alpha exata que foi trazida (segundo pai do merge), não a origin/<dest> de agora, que pode ter andado:
    # com outra base, o commit desfaria o que entrou nela depois
    merge = git("rev-list", "--merges", "--ancestry-path", f"{head}..HEAD", cwd=tree)[1].splitlines()
    if not merge:
        return None
    base = git("rev-parse", f"{merge[-1]}^2", cwd=tree)[1]
    try:
        st, d = bitbucket.call("GET", f"{bitbucket.resolve_repo(None)}/pullrequests/{pr}", params={"fields": "title"})
        title = (d.get("title") or "").strip() if st == 200 else ""
    except Exception:
        title = ""
    subject = title or git("log", "-1", "--no-merges", "--format=%s", head, cwd=tree)[1] or f"PR #{pr}"
    who = git("log", "-1", "--no-merges", "--format=%an%x00%ae%x00%aI", head, cwd=tree)[1].split("\0")
    if len(who) != 3:
        return None
    lines = [subject, "",
             f"Refeito em cima da {dest} pelo corretor (rebase num commit só, conflito resolvido) a partir de {head}."]
    env = {**os.environ, "GIT_AUTHOR_NAME": who[0], "GIT_AUTHOR_EMAIL": who[1], "GIT_AUTHOR_DATE": who[2],
           "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}
    r = subprocess.run(["git", "commit-tree", "HEAD^{tree}", "-p", base, "-F", "-"], cwd=tree, env=env,
                       input="\n".join(lines) + "\n", capture_output=True, text=True)
    if r.returncode != 0 or git("reset", "-q", "--soft", r.stdout.strip(), cwd=tree)[0] != 0:
        return None
    return r.stdout.strip()


def baseline(ref, logs):
    """Testes que já falham em `ref`. Guardado por commit: enquanto o destino não anda, não roda de novo."""
    cache = TREES / f"suite-{git('rev-parse', '--short=12', ref)[1]}.txt"
    if cache.exists():
        return set(cache.read_text().split())
    path = scratch(cache.stem, ref)
    try:
        found = suite(path, logs / f"{cache.stem}.log") if path else None
    finally:
        git("worktree", "remove", "--force", str(TREES / cache.stem))
    if found is not None:
        cache.write_text("\n".join(sorted(found)))
    return found


def broken(pr, tree, branch, dest, hist, merged=None):
    """Testes que o PR, com a mudança do corretor, quebra: (lista, onde foi medido). Lista vazia: nada quebrou.
    Mede onde o PR vai parar: o destino atual, com a branch e a mudança por cima, contra o destino sozinho.
    Com o destino já trazido para a cópia (`merged`), mede nela mesma. Se não deu para montar, mede na
    própria branch. None: não deu para comparar.
    Só conta o que falha em duas rodadas seguidas (teste instável não segura a correção)."""
    if merged:  # a cópia já é o destino com a branch por cima; sem add/reset, que desfariam um merge em conflito
        stage, where, ref = tree, f"em cima da {dest} atual (trazida para a branch)", f"origin/{dest}"
        return measure(stage, tree, ref, hist), where
    git("add", "-A", cwd=tree)
    patch = hist / "mudanca.patch"
    patch.write_text(git("diff", "--cached", "--binary", "HEAD", cwd=tree)[1] + "\n")
    git("reset", "-q", cwd=tree)  # a mudança continua sem commit e fora do índice, como o revisor espera ver
    stage, where, ref = scratch(f"pr-{pr}-{dest}", f"origin/{dest}"), f"em cima da {dest} atual", f"origin/{dest}"
    why = ("não criei a cópia" if not stage else "a branch conflita com ela" if git("merge", "--no-commit", "--no-ff", f"origin/{branch}", cwd=stage)[0]
           else "a mudança não aplicou em cima dela" if git("apply", "--index", str(patch), cwd=stage)[0] else "")
    if why:
        git("worktree", "remove", "--force", str(TREES / f"pr-{pr}-{dest}"))
        stage, where, ref = tree, f"na própria branch, sem a {dest} ({why})", f"origin/{branch}"
    return measure(stage, tree, ref, hist), where


def measure(stage, tree, ref, hist):
    """Testes que falham em `stage` e passam em `ref`, em duas rodadas seguidas. None: a base não rodou."""
    try:
        base = baseline(ref, hist)
        if base is None:
            return None
        after = suite(stage, hist / "suite-depois.log")
        if after is None:
            return ["a suíte não rodou com a mudança (não compila?)"]
        new = after - base
        if new:
            again = suite(stage, hist / "suite-depois-2.log")
            new &= again if again is not None else new
        return sorted(new)
    finally:
        if stage != tree:
            git("worktree", "remove", "--force", str(stage))


_pr_tickets = {}


def pr_tickets(pr):
    if pr not in _pr_tickets:
        try:
            st, d = bitbucket.call("GET", f"{bitbucket.resolve_repo(None)}/pullrequests/{pr}",
                                   params={"fields": "title,source.branch.name"})
            _pr_tickets[pr] = porta_tracker.tickets_em(d["source"]["branch"]["name"] + " " + (d.get("title") or "")) if st == 200 else []
        except Exception:
            _pr_tickets[pr] = []
    return _pr_tickets[pr]


def queue():
    """PRs na fila: pasta com achados.md e marca.json."""
    if not WORK.is_dir():
        return []
    prs = sorted((d.name for d in WORK.iterdir() if d.name.isdigit() and (d / "achados.md").exists()
                  and (d / "marca.json").exists()), key=int)
    return sorted(prs, key=lambda pr: prioridade.tickets_rank(pr_tickets(pr)))


def reopen(base, pr, d):
    """Monta a fila de um PR que já foi comentado: os comentários do PR viram o achados.md."""
    reviewers = {p["user"].get("uuid") for p in d.get("participants", []) if p.get("state")}
    # pelo nome também: o token do revisor trocado vira outro usuário-bot, com o mesmo nome
    names = {p["user"].get("display_name") for p in d.get("participants", []) if p.get("state")}
    parts = [f"## {d['title'][:80]} (#{pr})", "",
             "Comentários do PR, do mais antigo para o mais novo. Os do revisor são os achados; os outros são respostas do dev.", ""]
    found = False
    for c in sorted(bitbucket.paginate(f"{base}/{pr}/comments", {"pagelen": 100}), key=lambda c: c["created_on"]):
        if c.get("deleted") or not c["content"]["raw"].strip():
            continue
        mine = (c.get("user") or {}).get("uuid") in reviewers or (c.get("user") or {}).get("display_name") in names
        found = found or mine
        parts += [f"**{'Revisor' if mine else 'Dev (' + c['user']['display_name'] + ')'}, {c['created_on'][:10]}:**", "",
                  c["content"]["raw"].strip(), ""]
    if not found:
        sys.exit(f"PR #{pr}: nenhum comentário de quem tem marca de revisão ativa; nada a reabrir")
    work = WORK / pr
    work.mkdir(parents=True, exist_ok=True)
    (work / "achados.md").write_text("\n".join(parts))
    for old in ("resposta.md", "veredito.json", "commit.txt"):
        (work / old).unlink(missing_ok=True)


def tickets(d, issues):
    ids = porta_tracker.tickets_em(d["source"]["branch"]["name"] + " " + d["title"])
    missing = [i for i in ids if not (issues / f"{i}.json").exists()]
    if missing:
        subprocess.run([sys.executable, str(HERE / "youtrack.py"), "--ids", *missing, "--out", str(issues)],
                       cwd=CLONE, capture_output=True, text=True)


def write(cmd, *args, fixer=False):
    """Chama bitbucket.py para escrever no PR; devolve (deu certo?, saída).
    `fixer`: escreve com a identidade do corretor, quando ele tem token próprio."""
    env = os.environ.copy()
    if fixer and FIXER_TOKEN:
        env["BITBUCKET_ACCESS_TOKEN"] = FIXER_TOKEN
    r = subprocess.run([sys.executable, str(HERE / "bitbucket.py"), cmd, *args, "--isolado"],
                       cwd=CLONE, env=env, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0 and out.endswith("ok"), out


def body(work, pr):
    """Cabeçalho e corpo do achados.md (o cabeçalho precisa do número do PR para o comment)."""
    text = (work / "achados.md").read_text().strip() if (work / "achados.md").exists() else ""
    head, _, rest = text.partition("\n")
    if not head.startswith("## ") or f"#{pr}" not in head:
        head, rest = f"## PR (#{pr})", text
    return head, rest.strip()


def correct(base, pr, dry, only_resolved=False):
    work, tree, issues = WORK / pr, TREES / f"pr-{pr}", WORK / "issues"
    st, d = bitbucket.call("GET", f"{base}/{pr}")
    if st == bitbucket.NO_ANSWER:
        return log(f"#{pr}: {d}; fica na fila para a próxima rodada")
    if st != 200 or d["state"] != "OPEN":
        log(f"#{pr}: fora da fila ({d['state'] if st == 200 else f'ERRO {st}'})")
        return archive(work, pr)
    branch, dest = d["source"]["branch"]["name"], d["destination"]["branch"]["name"]
    clone.fetch(CLONE)
    head = git("rev-parse", "--short=12", f"origin/{branch}")[1]
    mark = json.loads((work / "marca.json").read_text())
    if mark["commit"] != head:
        log(f"#{pr}: a branch andou desde a triagem ({mark['commit']} -> {head}); volta para a triagem")
        return archive(work, pr)

    issues.mkdir(parents=True, exist_ok=True)
    tickets(d, issues)
    git("worktree", "remove", "--force", str(tree))
    git("worktree", "prune")
    TREES.mkdir(parents=True, exist_ok=True)
    rc, out = git("worktree", "add", "--detach", str(tree), f"origin/{branch}")
    if rc != 0:
        log(f"#{pr}: não consegui criar a cópia da branch: {out[:200]}")
        return
    merged = bring(tree, dest)
    log(f"#{pr}: correção{' (ensaio)' if dry else ''}, {branch} em {head}"
        + {"limpo": f", com a {dest} trazida (sem conflito)", "conflito": f", com a {dest} trazida (em conflito)"}.get(merged, ""))

    safe = {k: v for k, v in os.environ.items() if not SECRET.search(k) or k == "CLAUDE_CODE_OAUTH_TOKEN"}
    # o caminho vai no pedido: deixado por conta da skill, o contexto do projeto não era lido nestas sessões
    ctx = pathlib.Path("~/.claude/revisar-pr-bitbucket/contexto").expanduser() / f"{bitbucket.resolve_repo(None).split('/')[-1]}.md"
    fmt = dict(pr=pr, branch=branch, dest=dest, n=VOLTAS, work=work, issues=issues,
               context=f" Antes de tudo, leia o contexto do projeto: {ctx}." if ctx.exists() else "",
               author=author(pr, branch),
               verify=f" Para verificar, rode na cópia: {VERIFY}" if VERIFY else "",
               merged={"limpo": f" A {dest} atual já foi trazida para ela (merge sem conflito, commitado): o diff é só o que você mudar.",
                       "conflito": f" A {dest} atual foi trazida para ela e o merge parou em conflito (`git status` mostra os arquivos): "
                                   "resolver é parte do trabalho; não rode `git commit` nem `git merge --abort`."}.get(merged, ""),
               merged_gate={"limpo": f" A {dest} foi trazida antes (merge sem conflito, commitado): `git diff` é só a mudança do corretor.",
                            "conflito": f" A {dest} foi trazida antes e o merge parou em conflito: a resolução do corretor está na cópia "
                                        "sem commit (`git diff` mostra o diff combinado); confira que ela mantém o PR e a "
                                        f"{dest}."}.get(merged, ""))
    verdict, fresh = None, False  # fresh: o achados.md é texto do revisor, já discutido com o corretor
    for v in range(1, VOLTAS + 1):
        conferir(work, branch, head)
        stamp = f"{datetime.datetime.now():%Y%m%d-%H%M}"
        hist = work / "voltas" / str(v)
        hist.mkdir(parents=True, exist_ok=True)
        shutil.copy(work / "achados.md", hist / "achados-entrada.md")
        prev = f" Sua resposta anterior: {work}/resposta.md." if (work / "resposta.md").exists() else ""
        before = (work / "resposta.md").stat().st_mtime if prev else 0
        end = session(CORRETOR, ASK_FIX.format(v=v, prev=prev, **fmt), tree, safe, DIR / "rodadas" / f"{stamp}-corretor-{pr}-{v}.log")
        if not hist.is_dir():
            raise BranchAndou()
        if not (work / "resposta.md").exists() or (work / "resposta.md").stat().st_mtime <= before:
            log(f"#{pr}: volta {v}, corretor sem resposta ({end})")
            verdict = None
            break
        shutil.copy(work / "resposta.md", hist / "resposta.md")
        (hist / "mudanca.diff").write_text(git("diff", cwd=tree)[1] + "\n" + git("status", "--porcelain", cwd=tree)[1])

        (work / "veredito.json").unlink(missing_ok=True)
        end = session(REVISOR, ASK_GATE.format(v=v, last=" — é a última volta" if v == VOLTAS else "", **fmt),
                      tree, {k: v for k, v in os.environ.items() if k not in ("CORRETOR_BITBUCKET_TOKEN", "YOUTRACK_WRITE_TOKEN", "YOUTRACK_TOKEN_BOT", "REVISOR_TICKET_PROJETOS")},
                      DIR / "rodadas" / f"{stamp}-portao-{pr}-{v}.log")
        if not hist.is_dir():
            raise BranchAndou()
        try:
            verdict = json.loads((work / "veredito.json").read_text())
            verdict["estado"] = str(verdict.get("estado", "")).strip().lower()
        except (OSError, ValueError):
            verdict = None
            log(f"#{pr}: volta {v}, portão sem veredito ({end})")
            continue
        shutil.copy(work / "veredito.json", hist / "veredito.json")
        shutil.copy(work / "achados.md", hist / "achados-saida.md")
        fresh = True
        log(f"#{pr}: volta {v}, {verdict['estado']}: {str(verdict.get('motivo', ''))[:160]}")
        if verdict["estado"] not in ("aprovado", "parcial"):
            continue
        measured = bool(SUITE and git("status", "--porcelain", cwd=tree)[1])
        if measured:
            conferir(work, branch, head)
            left = marcadores(tree, dest)
            if left:
                log(f"#{pr}: volta {v}, marcador de conflito em {', '.join(left)[:160]}; sem suíte, volta para o dev")
                title, rest = body(work, pr)
                (work / "achados.md").write_text(
                    title + "\n\n❌ **Conflito sem resolver.** Ainda há marcadores de conflito (`<<<<<<<`) nestes arquivos, e "
                    "com eles o código não compila:\n" + "\n".join(f"- `{x}`" for x in left)
                    + f"\n\nEscolher o que fica de cada lado é decisão sua: traga a `{dest}` para a branch, resolva o conflito "
                    "e suba de novo.\n" + (f"\n{rest}\n" if rest else ""))
                verdict, fresh = None, True
                break
        broke, where = broken(pr, tree, branch, dest, hist, merged) if measured else ([], "")
        if broke is None:
            log(f"#{pr}: volta {v}, suíte sem comparação ({where}): a base não rodou")
        elif where:
            log(f"#{pr}: volta {v}, suíte completa {where}: {len(broke)} teste(s) quebrado(s)")
        if not broke:
            break
        log(f"#{pr}: volta {v}, quebrou: {', '.join(broke)[:200]}")
        (hist / "suite-quebrou.txt").write_text("\n".join(broke) + "\n")
        verdict = None
        if v == VOLTAS:  # sem volta para consertar: a mudança é descartada e vale o que o revisor achou no início
            shutil.copy(work / "voltas" / "1" / "achados-entrada.md", work / "achados.md")
            fresh = not json.loads((work / "marca.json").read_text()).get("reaberto")
            break
        (work / "achados.md").write_text(
            body(work, pr)[0] + f"\n\n❌ **O PR, com a sua mudança, quebra testes que hoje passam.** A suíte completa rodou "
            f"{where}; estes passam sem o PR e falham com ele:\n" + "\n".join(f"- `{x}`" for x in broke)
            + "\n\nPara cada um: se o teste afirmava exatamente o comportamento que o ticket manda mudar, arrume o teste "
            "(só essa asserção, para o comportamento do ticket) e diga isso na resposta. Se o teste cobre outra coisa, a "
            "mudança tem efeito colateral: conserte a mudança. Se não dá para dizer pelo ticket, desfaça a mudança daquele "
            "achado e responda DECISÃO.\n")

    publish(pr, branch, head, tree, work, verdict, dry, fresh, quiet=bool(mark.get("validador")),
            unreviewed=bool(mark.get("conflito")), merged=merged, dest=dest, only_resolved=only_resolved)
    if dry:  # ensaio não fica na fila: senão o próximo gatilho publicaria de verdade
        (work / "marca.json").rename(work / "marca-ensaio.json")
    else:
        git("worktree", "remove", "--force", str(tree))
        archive(work, pr)


def publish(pr, branch, head, tree, work, verdict, dry, fresh, quiet=False, unreviewed=False, merged=None, dest="", only_resolved=False):
    """`quiet`: o PR veio do validador, que espera o veredito e é quem comenta. Os textos ficam na pasta;
    no PR entram só o push e a marca (aprovação ou request changes).
    `unreviewed`: o PR veio só pelo conflito com o destino, sem revisão; resolvido, sobe só o push e ele volta
    para a revisão. `merged`: o destino foi trazido para a cópia ("limpo" ou "conflito")."""
    state = verdict["estado"] if verdict and verdict["estado"] in ("aprovado", "parcial") else "sem acordo"
    if only_resolved and state != "aprovado":
        return log(f"#{pr}: {state}, não resolveu — nada publicado, o PR fica como estava")
    conferir(work, branch, head)
    changed = bool(git("status", "--porcelain", cwd=tree)[1]) and state != "sem acordo"
    title, rest = body(work, pr)
    fixed = [str(x).strip() for x in (verdict or {}).get("corrigido", []) if str(x).strip()]
    notes = [str(x).strip() for x in (verdict or {}).get("nao_bloqueia", []) if str(x).strip()] if state != "sem acordo" else []
    commit = None
    if changed:
        name, email = os.environ.get("CORRETOR_GIT_NAME"), os.environ.get("CORRETOR_GIT_EMAIL")
        if not (name and email):
            log(f"#{pr}: CORRETOR_GIT_NAME/CORRETOR_GIT_EMAIL ausentes; nada publicado")
            return
        msg = work / "commit.txt"
        if not msg.exists() or not msg.read_text().strip():
            msg.write_text(f"Merge da {dest} na {branch}, com o conflito resolvido\n" if merged == "conflito"
                           else f"fix: correções da revisão do PR #{pr}\n")
        git("add", "-A", cwd=tree)
        if merged == "conflito" and "conflict marker" in subprocess.run(["git", "diff", "--cached", "--check", "HEAD"], cwd=tree,
                                                                          capture_output=True, text=True).stdout:
            log(f"#{pr}: a resolução do conflito ainda tem marcador de conflito; nada publicado")
            return
        rc, out = git("-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-F", str(msg), cwd=tree)
        if rc != 0:
            log(f"#{pr}: commit falhou, nada publicado: {out[:200]}")
            return
        if merged and not linear(tree, dest, head, pr, name, email):
            log(f"#{pr}: não consegui refazer a branch em cima da {dest}; nada publicado")
            return
        commit = git("rev-parse", "--short=12", "HEAD", cwd=tree)[1]

    # o que o corretor diz (o que mudou) e o que o revisor diz (o que ficou para o dev)
    mine, theirs = [], []
    if commit:
        mine.append(f"🔧 **Corrigido automaticamente no commit `{commit}`.**\n" + "\n".join(f"- {x}" for x in fixed))
    if state != "aprovado" and rest:
        theirs.append(rest)
    if notes:
        (mine if commit else theirs).append("ℹ️ **Ficou de fora, não bloqueia:**\n" + "\n".join(f"- {x}" for x in notes))
    if commit:
        mine.append(f"A branch foi refeita em cima da `{dest}` (rebase): antes de continuar, traga com `git pull --rebase`."
                    if merged else "Puxe a branch antes de continuar (`git pull --rebase`).")
    # uma voz só no PR: quem comenta é o revisor, que acionou o corretor e conferiu a mudança; o corretor só dá push.
    # O que foi corrigido fica também num arquivo à parte, para quem acionou a rodada (o validador) citar.
    if mine:
        (work / "comentario-corretor.md").write_text(f"{title}\n" + "\n\n".join(mine) + "\n")
    parts = [*mine, "**O que ficou para você:**\n\n" + "\n\n".join(theirs)] if mine and theirs else mine or theirs
    posts = [(False, f"{title}\n" + "\n\n".join(parts) + "\n", work / "comentario.md")] if parts else []
    # sem texto novo do revisor para um PR reaberto: o achados.md ainda é o histórico de comentários do
    # próprio PR, e o request changes já está lá. Não há nada novo a dizer.
    if state == "sem acordo" and not fresh and json.loads((work / "marca.json").read_text()).get("reaberto"):
        log(f"#{pr}: sem acordo e sem texto novo do revisor; o PR fica como estava")
        return
    final = "approve" if state == "aprovado" else "request-changes"
    plan = f"{state}: " + ", ".join(x for x in (f"push do commit {commit}" if commit else "", f"{len(posts)} comentário(s)" if posts else "",
                                              "aprovação" if final == "approve" else "request changes") if x)
    for _, text, path in posts:
        path.write_text(text)
    if dry:
        log(f"#{pr}: ENSAIO, publicaria — {plan}. Cópia em {tree}, arquivos em {work}")
        return

    if commit:
        conferir(work, branch, head)
        # branch refeita em cima do destino: força, mas só se ela ainda está onde o corretor leu
        lease = [f"--force-with-lease=refs/heads/{branch}:{git('rev-parse', head, cwd=tree)[1]}"] if merged else []
        if FIXER_TOKEN:  # o token vem do ambiente pelo helper, não entra na linha de comando
            helper = "!f() { echo username=x-token-auth; echo \"password=$CORRETOR_BITBUCKET_TOKEN\"; }; f"
            rc, out = git("-c", "credential.helper=", "-c", f"credential.helper={helper}", "push", *lease,
                          f"https://bitbucket.org/{bitbucket.resolve_repo(None)}.git", f"HEAD:refs/heads/{branch}", cwd=tree)
        else:
            rc, out = git("push", *lease, "origin", f"HEAD:refs/heads/{branch}", cwd=tree)
        if rc != 0:
            log(f"#{pr}: push falhou, nada publicado: {out[:200]}")
            return
        # o Bitbucket registra o push no PR com atraso; a marca do revisor tem que vir depois dele,
        # senão o PR volta como "commit novo depois de <revisão>" e é revisado de novo à toa
        for _ in range(30):
            st, d = bitbucket.call("GET", f"{bitbucket.resolve_repo(None)}/pullrequests/{pr}", params={"fields": "source.commit.hash"})
            if st == 200 and d["source"]["commit"]["hash"][:12] == commit:
                break
            time.sleep(2)
        time.sleep(3)
    done = [f"push do commit {commit}"] if commit else []
    if unreviewed and state == "aprovado":
        log(f"#{pr}: conflito resolvido — " + ", ".join(done + ["sem marca nem comentário; com o commit novo, volta para a revisão"]))
        return
    if state == "aprovado" and not quiet and os.environ.get("REVISOR_VALIDADOR") == "1":
        # com o validador na esteira: nada de comentário nem aprovação agora; o PR vai para a fila dele, e o que
        # foi corrigido entra no comentário do merge
        q = DIR / "trabalho" / "validacao-fila" / pr
        q.mkdir(parents=True, exist_ok=True)
        (q / "aprovado.md").write_text(f"{title}\n✅ {str((verdict or {}).get('motivo', '')).strip()}\n")
        if posts:
            (q / "comentario.md").write_text(posts[0][1])
        (q / "marca.json").write_text(json.dumps({"commit": commit or head,
                                                  "desde": datetime.datetime.now(datetime.timezone.utc).isoformat()}))
        log(f"#{pr}: aprovado — " + ", ".join(done + ["para o validador, sem aprovação no Bitbucket"]))
        cmd = os.environ.get("REVISOR_VALIDAR")
        if cmd and passos.pausada():
            log(f"#{pr}: validador não chamado (limite de uso da conta); fica na fila")
        elif cmd:  # o validador prova agora, solto: o corretor segue para o próximo da fila, como a rodada do revisor
            subprocess.Popen([*shlex.split(os.environ.get("REVISOR_VALIDAR_TRAVA", "flock /tmp/testador-prova.lock")), "bash", "-c", f"{cmd} --pr {shlex.quote(pr)} --chamado >> \"$HOME/testador/cron.log\" 2>&1"],
                             cwd=CLONE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                             env={k: v for k, v in os.environ.items() if k != "CORRETOR_BITBUCKET_TOKEN"})
            log(f"#{pr}: validador chamado")
        return
    for who, _, path in [] if quiet else posts:  # o comentário antes da marca: a marca do revisor fecha a conversa
        ok, out = write("comment", str(path), fixer=who)
        done.append("comentário do revisor" if ok else f"comentário FALHOU ({out[:120]})")
    ok, out = write(final, pr)
    done.append(("aprovação" if final == "approve" else "request changes") if ok else f"{final} FALHOU ({out[:120]})")
    log(f"#{pr}: {state} — " + ", ".join(done))


def archive(work, pr):
    if work.is_dir():
        dest = WORK / "feitos" / f"{datetime.datetime.now():%Y%m%d-%H%M}-{pr}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work), str(dest))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr")
    ap.add_argument("--reabrir")
    ap.add_argument("--ensaio", action="store_true")
    ap.add_argument("--so-resolvido", action="store_true")
    a = ap.parse_args()
    if not CLONE:
        sys.exit("REVISOR_CLONE ausente: aponte para o clone do repo dos PRs")
    if not CORRETOR:
        sys.exit("CORRETOR_CLAUDE ausente: o comando do Claude Code do corretor, com as permissões dele")
    if passos.pausada():  # limite de uso da conta ainda valendo
        return
    os.chdir(CLONE)
    base = f"{bitbucket.resolve_repo(None)}/pullrequests"
    (DIR / "rodadas").mkdir(parents=True, exist_ok=True)
    lock = open(DIR / "corretor.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # espera o corretor que estiver rodando
    todo = queue() if not (a.pr or a.reabrir) else [a.pr or a.reabrir]
    if not todo:
        return
    rc, out = clone.fetch(CLONE)
    if rc != 0:
        sys.exit(f"{now()} git fetch falhou: {out[:300]}")
    if a.reabrir:
        st, d = bitbucket.call("GET", f"{base}/{a.reabrir}")
        if st != 200 or d["state"] != "OPEN":
            sys.exit(f"PR #{a.reabrir}: {d['state'] if st == 200 else f'ERRO {st} {d}'}")
        reopen(base, a.reabrir, d)
        head = git("rev-parse", "--short=12", f"origin/{d['source']['branch']['name']}")[1]
        (WORK / a.reabrir / "marca.json").write_text(json.dumps(
            {"commit": head, "desde": datetime.datetime.now(datetime.timezone.utc).isoformat(), "reaberto": True}))
    elif a.pr and a.pr not in queue():
        sys.exit(f"PR #{a.pr} não está na fila de correção ({WORK})")
    seen = set()
    while todo and len(seen) < MAX:  # a fila pode crescer enquanto um PR é corrigido
        pr = todo[0]
        seen.add(pr)
        try:
            correct(base, pr, a.ensaio, a.so_resolvido)
        except LimiteDeUso as e:  # o PR fica na fila como estava; a cópia da branch sai
            git("worktree", "remove", "--force", str(TREES / f"pr-{pr}"))
            return passos.pausar(str(e), log)
        except BranchAndou:
            log(f"#{pr}: a branch andou durante a correção; nada publicado, volta para a triagem")
            git("worktree", "remove", "--force", str(TREES / f"pr-{pr}"))
            if (WORK / pr / "voltas").is_dir():
                archive(WORK / pr, pr)
        todo = [] if a.pr or a.reabrir else [p for p in queue() if p not in seen]


if __name__ == "__main__":
    main()
