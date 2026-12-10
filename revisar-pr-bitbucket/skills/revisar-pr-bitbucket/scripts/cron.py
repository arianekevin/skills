#!/usr/bin/env python3
"""Rodada automática da revisão de PRs, para rodar no cron sem ninguém acompanhando.

Uso (crontab, em horário comercial; `flock` impede duas rodadas ao mesmo tempo):
  */30 8-19 * * 1-5 . ~/revisor/env && flock -n /tmp/revisor.lock python3 <skill>/scripts/cron.py >> ~/revisor/cron.log 2>&1
  */2  8-19 * * 1-5 . ~/revisor/env && flock -n /tmp/revisor.lock python3 <skill>/scripts/cron.py --urgente >> ~/revisor/cron.log 2>&1

`--so PR` restringe a rodada a um PR.

`--rever PR[,PR...]` refaz a revisão desses PRs mesmo que já tenham aprovação (à mão, quando a régua
mudou). A aprovação de outro usuário não dá para retirar: se a revisão achar problema, o request
changes que sai no fim pesa mais que ela.

`--calibrar [gabarito.jsonl]` mede a régua: revisa de novo PRs já decididos, cada um no commit em que foi
julgado, sem escrever nada (BITBUCKET_SO_LEITURA), e compara com o veredito certo. Para rodar à mão quando
trocar o modelo (REVISOR_MODELO) ou mexer na SKILL.md. Gabarito padrão: $REVISOR_DIR/gabarito.jsonl, uma
linha por PR: {"pr": 123, "commit": "<hash>", "veredito": "aprovado | ajuste", "categorias": [...], "nota": "..."}
("base" opcional; sem ele, o merge-base com o destino, ou o pai do commit se ele já está no destino).
Resultado em $REVISOR_DIR/calibracao/<data>-<plugin>-<modelo>.jsonl e o resumo na saída.

`--varrer [--aplicar]` é a passada diária nos PRs abertos cujo ticket já fechou: todos os tickets do PR
resolvidos no YouTrack (campo `resolved`, vale para Finalizado, Cancelado, Aprovado, Done...) há mais de
$REVISOR_VARRER_HORAS horas (padrão 24), e nenhum commit no PR depois disso. Esse PR é recusado, com o motivo na
própria recusa. Sem --aplicar só lista o que recusaria. Não chama o Claude. PR sem ticket fica.

`--urgente` é a via rápida: olha só os PRs que têm a conta do agente ($REVISOR_REVISOR) entre os
revisores. O dev pede urgência adicionando essa conta como revisor do PR. Sem PR a revisar, sai
sem fetch, sem chamar o Claude e sem escrever no log.

O que faz:
  1. `git fetch` no clone e `bitbucket.py list --dest <destino>`. Sem PR marcado REVISAR, sai sem
     chamar o Claude. PR a revisar que conflita com o destino atual não é revisado (o código que vai
     entrar ainda não existe): com o corretor na esteira, vai à fila dele, que traz o destino para a
     branch e resolve o conflito (o que exige decisão volta ao dev pelo revisor); sem corretor, recebe
     request changes pedindo a atualização da branch.
  2. Chama `claude -p` com a skill sobre os PRs a revisar (no máximo $REVISOR_MAX por rodada).
  3. Lista de novo. PR que entrou na rodada e continua REVISAR no mesmo commit ficou sem veredito
     (inconclusivo, erro ao aplicar, rodada cortada): conta uma tentativa.
  3b. Com o validador na esteira (REVISOR_VALIDADOR=1, em triagem): PR que passa não é aprovado no
     Bitbucket. Vai para a fila do validador ($REVISOR_DIR/trabalho/validacao-fila/<pr>/) e a rodada o
     chama na hora ($REVISOR_VALIDAR --pr <pr>), sem esperar: provado, ele aprova, faz o merge e posta o
     comentário final na voz do revisor. O corretor faz o mesmo quando a correção dele é aprovada.
  3c. PR que o validador devolveu ($REVISOR_DIR/trabalho/validacao/<pr>/: a prova não fechou) é
     reavaliado na rodada seguinte, sem a aprovação do próprio revisor, com a evidência no pedido. Quem fala com o dev
     é o revisor: achado vai ao corretor (ou direto ao dev, se a validação já falhou depois do corretor);
     revisão mantida mesmo com a evidência vira aprovação com nota de merge manual.
  3d. Achado vai direto ao dev, sem o corretor, quando o corretor não tem o que fazer: todas as categorias da
     revisão são nao_corrige_o_ticket ou decisao_de_produto, ou a última volta dele no PR terminou sem mudança, não
     houve commit depois e a revisão não viu decisão nova nos comentários. Conflito com o destino segue com o corretor.
  3e. Limite de uso da conta ("You've hit your limit · resets ..."): a sessão volta na hora sem ter revisado nada.
     A rodada para quieta: nada no Bitbucket nem no YouTrack, nenhum veredito, nenhuma tentativa contada. Com
     $LIMITE_PAUSA, grava ali até quando (reset + 5 min); enquanto valer, as rodadas e o corretor saem sem fazer nada.
  4. Na tentativa $REVISOR_TENTATIVAS o PR sai das rodadas e um aviso é emitido. Qualquer novidade
     no PR depois da última tentativa zera a contagem: commit, comentário, mudança de estado
     (saiu do draft, marca removida, título ou descrição editados).

Ambiente (além das credenciais que a skill pede):
  REVISOR_CLONE       clone do repo dos PRs (obrigatório)
  REVISOR_DEST        branch de destino (padrão: alpha)
  REVISOR_DIR         onde ficam estado, avisos e logs das rodadas (padrão: ~/revisor)
  REVISOR_MAX         PRs por rodada (padrão: 10)
  REVISOR_TENTATIVAS  tentativas sem veredito no mesmo commit antes de desistir (padrão: 3)
  REVISOR_TIMEOUT     minutos até cortar a rodada (padrão: 50)
  REVISOR_CLAUDE      comando do Claude Code (padrão: claude)
  REVISOR_MODELO      modelo do Claude na revisão (vira --model; sem ele, o padrão do Claude Code). Vai
                      para o registro do veredito junto da versão do plugin, para medir a régua
  REVISOR_REVISOR     nome da conta do agente no Bitbucket, como aparece em "Reviewers"
                      (obrigatório com --urgente)
  LIMITE_PAUSA        arquivo JSON ({"ate", "motivo", "quando"}) que marca a pausa por limite de uso da conta. Sem ele,
                      o limite só para a rodada em curso e as próximas tentam de novo. O validador, que roda solto,
                      pode ler o mesmo arquivo
  LIMITE_CMD          comando que registra o limite no lugar do arquivo (`$LIMITE_CMD pausar <texto>`, no ambiente
                      da sessão): para quem alterna entre contas e pausa só a que estourou
  REVISOR_AVISAR      comando que recebe o aviso como último argumento (ex.: um script que manda
                      para o chat). Sem ele, o aviso fica só em $REVISOR_DIR/avisos.log.
  CORRETOR_CLAUDE     se definido, a rodada é de triagem: PR aprovado é aprovado, e PR com achado
                      não recebe comentário — os achados vão para a fila do corretor
                      ($REVISOR_DIR/trabalho/correcao/<pr>/), que `corrigir.py` consome. PR na fila
                      fica fora das rodadas até a correção terminar ou o PR mudar. O corretor não
                      tem cron: esta rodada o dispara assim que termina, se houver PR na fila e
                      nenhum corretor rodando (saída dele em $REVISOR_DIR/corretor.log).
"""
import datetime, fcntl, json, os, pathlib, re, shlex, shutil, subprocess, sys

import bitbucket
import passos

HERE = pathlib.Path(__file__).resolve().parent
CLONE = os.environ.get("REVISOR_CLONE")
DEST = os.environ.get("REVISOR_DEST", "alpha")
DIR = pathlib.Path(os.environ.get("REVISOR_DIR", "~/revisor")).expanduser()
MAX = int(os.environ.get("REVISOR_MAX", "10"))
TENTATIVAS = int(os.environ.get("REVISOR_TENTATIVAS", "3"))
TIMEOUT = int(os.environ.get("REVISOR_TIMEOUT", "50")) * 60
CLAUDE = shlex.split(os.environ.get("REVISOR_CLAUDE", "claude"))
MODEL = os.environ.get("REVISOR_MODELO")
if MODEL:
    CLAUDE += ["--model", MODEL]
STATE = DIR / "estado.json"
URGENT = "--urgente" in sys.argv[1:]
ONLY = sys.argv[sys.argv.index("--so") + 1] if "--so" in sys.argv[1:-1] else None
REDO = sys.argv[sys.argv.index("--rever") + 1].split(",") if "--rever" in sys.argv[1:-1] else []
REVIEWER = os.environ.get("REVISOR_REVISOR")
TRIAGE = bool(os.environ.get("CORRETOR_CLAUDE"))
WORK = DIR / "trabalho" / "correcao"
FLAGS = DIR / "trabalho" / "validacao"
# com o validador na esteira, PR que passa na triagem não é aprovado no Bitbucket: vai para esta fila,
# e quem aprova e faz o merge é o validador, depois de provar
HANDOFF = TRIAGE and os.environ.get("REVISOR_VALIDADOR") == "1"
VQUEUE = DIR / "trabalho" / "validacao-fila"
PROVEN = DIR / "trabalho" / "validacao-provada"  # PR aprovado à mão que o validador já provou: falta o veredito do revisor
AGENT_BRANCH = os.environ.get("REVISOR_BRANCH_AGENTE", "agente/")  # branch dos PRs do agente de bugfix
VERDICTS = DIR / "trabalho" / "vereditos"  # o que a rodada registra; o cron junta em vereditos.jsonl, com a hora
CATEGORIES = {"investigacao", "nao_corrige_o_ticket", "parcial", "efeito_colateral", "quebra_teste", "seguranca", "desempenho_banco",
              "conflito", "decisao_de_produto", "outro"}

PROMPT = ("/revisar-pr-bitbucket Rodada automática, sem ninguém acompanhando: não pergunte nada. "
          "Revise como lista (valem REVISAR/PULAR; nunca use --isolado) os PRs {prs} e aplique o "
          "resultado no Bitbucket. Escreva o relatório final em português.")
PROMPT_TRIAGE = ("/revisar-pr-bitbucket Rodada automática, sem ninguém acompanhando: não pergunte nada. "
                 "Modo triagem. Revise como lista (valem REVISAR/PULAR; nunca use --isolado) os PRs {prs}. "
                 "{passed} para os que tiverem achado, não escreva no Bitbucket: grave "
                 "{work}/<número do PR>/achados.md. Baixe os tickets em {work}/issues. "
                 "Escreva o relatório final em português.")


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def log(msg):
    print(now(), msg, flush=True)


def warn(msg):
    log(f"AVISO {msg}")
    with open(DIR / "avisos.log", "a") as f:
        f.write(f"{now()} {msg}\n")
    cmd = os.environ.get("REVISOR_AVISAR")
    if cmd:
        r = subprocess.run([*shlex.split(cmd), msg], capture_output=True, text=True)
        if r.returncode != 0:
            log(f"REVISOR_AVISAR falhou ({r.returncode}): {r.stderr.strip()[:200]}")


def changed_since(base, pr, since):
    """Houve atividade no PR depois de `since` (fim da última tentativa)? As escritas da própria
    rodada acontecem antes de `since`, então o que vem depois é de outra pessoa ou de outra sessão."""
    st, d = bitbucket.call("GET", f"{base}/{pr}/activity", params={"pagelen": 1})
    if st != 200 or not d.get("values"):
        return False
    if "comment" in d["values"][0] and ((d["values"][0]["comment"].get("user") or {}).get("display_name") in bitbucket.SILENT):
        return False  # o retorno do validador não é novidade para a revisão
    last = next(v for k, v in d["values"][0].items() if isinstance(v, dict) and ("date" in v or "created_on" in v))
    return datetime.datetime.fromisoformat(last.get("date") or last["created_on"]) > datetime.datetime.fromisoformat(since)


def in_validation(base, pr, commit):
    """O PR passou na revisão e está com o validador, no mesmo commit e sem atividade nova desde então?
    Marca velha (o PR mudou) é arquivada: o PR volta para a revisão."""
    mark = VQUEUE / pr / "marca.json"
    if not mark.exists():
        return False
    m = json.loads(mark.read_text())
    if m["commit"][:12] == commit[:12] and not changed_since(base, pr, m["desde"]):
        return True
    dest = VQUEUE / "feitos" / f"{datetime.datetime.now():%Y%m%d-%H%M}-{pr}-mudou"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(VQUEUE / pr), str(dest))
    return False


def in_correction(base, pr, commit):
    """O PR está na fila do corretor, no mesmo commit e sem atividade nova desde a triagem?
    Marca velha (o PR mudou) é arquivada: a triagem recomeça."""
    mark = WORK / pr / "marca.json"
    if not mark.exists():
        return False
    m = json.loads(mark.read_text())
    if m["commit"] == commit and not changed_since(base, pr, m["desde"]):
        return True
    dest = WORK / "feitos" / f"{datetime.datetime.now():%Y%m%d-%H%M}-{pr}-mudou"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(WORK / pr), str(dest))
    return False


def proven(base, before):
    """PRs aprovados à mão que o validador provou, no commit em que estão: entram na rodada para o veredito
    do revisor (a aprovação de quem aprovou fica; se a revisão achar problema, o request changes pesa mais)."""
    found = []
    for d in sorted(PROVEN.iterdir()) if PROVEN.is_dir() else []:
        if not (d.name.isdigit() and (d / "marca.json").exists()):
            continue
        st, info = bitbucket.call("GET", f"{base}/{d.name}", params={"fields": "state,source.commit.hash"})
        if st != 200 or info["state"] != "OPEN" or json.loads((d / "marca.json").read_text())["commit"][:12] != info["source"]["commit"]["hash"][:12]:
            shutil.rmtree(d, ignore_errors=True)
            continue
        before.setdefault(d.name, info["source"]["commit"]["hash"][:12])
        found.append(d.name)
    return found


def validator(pr):
    """Chama o validador neste PR, solto da rodada: a prova leva 15-25 min por PR e, esperando, a rodada segurava o
    lock do revisor e os PRs novos ficavam parados. Um validador por vez (lock da prova); os outros esperam na fila
    dele. O PR em validação fica fora da revisão (in_validation) e o que ele devolver entra na rodada seguinte.
    Sem o comando configurado, o PR fica na fila e o cron do validador o encontra."""
    cmd = os.environ.get("REVISOR_VALIDAR")
    if not cmd:
        return log(f"#{pr}: na fila do validador (REVISOR_VALIDAR ausente: fica para o cron dele)")
    if passos.pausada():
        return log(f"#{pr}: validador não chamado (limite de uso da conta); fica na fila")
    log(f"#{pr}: validador chamado")
    done = (f"echo \"$(date '+%Y-%m-%d %H:%M') #{pr}: validador terminou: $(grep '#{pr}:' \"$HOME/testador/cron.log\" | tail -1 | cut -c18-200)\""
            f" >> {shlex.quote(str(DIR / 'cron.log'))}")
    subprocess.Popen([*shlex.split(os.environ.get("REVISOR_VALIDAR_TRAVA", "flock /tmp/testador-prova.lock")), "bash", "-c",
                      f"{cmd} --pr {shlex.quote(pr)} --chamado >> \"$HOME/testador/cron.log\" 2>&1; {done}"],
                     cwd=CLONE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                     env={k: v for k, v in os.environ.items() if k != "CORRETOR_BITBUCKET_TOKEN"})


def wake():
    """Gatilho do corretor: com PR na fila e nenhum corretor rodando, sobe um, solto desta rodada.
    Se já há um rodando, ele mesmo esvazia a fila."""
    if not (TRIAGE and WORK.is_dir() and any((d / "marca.json").exists() for d in WORK.iterdir() if d.name.isdigit())):
        return
    with open(DIR / "corretor.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
    with open(DIR / "corretor.log", "a") as out:
        subprocess.Popen([sys.executable, str(HERE / "corrigir.py")], cwd=CLONE, stdin=subprocess.DEVNULL,
                         stdout=out, stderr=subprocess.STDOUT, start_new_session=True)


def unflag(pr, why):
    dest = FLAGS / "feitos" / f"{datetime.datetime.now():%Y%m%d-%H%M}-{pr}-{why}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(FLAGS / pr), str(dest))


def flagged(base, before):
    """O PR da rodada (--so), se o validador deixou evidência para o commit em que ele está: entra em
    `before`, sem a aprovação do próprio revisor (a de outra pessoa não dá para retirar; entra assim mesmo)."""
    found = []
    for d in sorted(FLAGS.iterdir()) if FLAGS.is_dir() else []:
        if ONLY and d.name != ONLY:
            continue
        if not (d.name.isdigit() and (d / "marca.json").exists() and (d / "evidencia.md").exists()):
            continue
        st, info = bitbucket.call("GET", f"{base}/{d.name}", params={"fields": "state,source.commit.hash"})
        commit = info["source"]["commit"]["hash"][:12] if st == 200 else ""
        if st != 200 or info["state"] != "OPEN" or json.loads((d / "marca.json").read_text())["commit"][:12] != commit:
            unflag(d.name, "mudou")
            continue
        if d.name not in before:
            bitbucket.call("DELETE", f"{base}/{d.name}/approve")
            bitbucket.forget(f"{base}/{d.name}")
            before[d.name] = commit
        found.append(d.name)
    return found


def conflicts(commit):
    """Arquivos em que o PR conflita com o destino atual (lista vazia: entra limpo)."""
    r = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", f"origin/{DEST}", commit],
                       cwd=CLONE, capture_output=True, text=True)
    return r.stdout.splitlines()[1:] if r.returncode == 1 else []


def hold(pr, files, commit, quiet=False):
    """PR em conflito com o destino, sem chamar o Claude. Devolve se segurou. Com o corretor na esteira,
    o conflito vai à fila dele como achado; sem ele, comentário + request changes.
    `quiet`: só o request changes (rodada acionada pelo validador, que é quem comenta)."""
    if not files:
        return False
    if TRIAGE:
        (WORK / pr).mkdir(parents=True, exist_ok=True)
        (WORK / pr / "achados.md").write_text(
            f"## PR (#{pr})\n❌ **O PR conflita com a `{DEST}` atual.** O conflito está em:\n" + "\n".join(f"- `{f}`" for f in files)
            + f"\n\nA `{DEST}` já foi trazida para a sua cópia e o merge parou no conflito. Resolva mantendo o que o PR faz "
            f"e o que entrou na `{DEST}`. Se as duas mudanças disputam a mesma regra e não dá para manter as duas, é DECISÃO.\n")
        (WORK / pr / "marca.json").write_text(json.dumps({"commit": commit, "conflito": True,
                                                          "desde": datetime.datetime.now(datetime.timezone.utc).isoformat()}))
        log(f"#{pr}: conflita com a {DEST} ({len(files)} arquivo(s)); para o corretor resolver")
        return True
    text = DIR / "rodadas" / f"conflito-{pr}.md"
    text.write_text(f"## PR (#{pr})\n⚠️ **O PR conflita com a `{DEST}` atual; não revisei.** O conflito está em:\n"
                    + "\n".join(f"- `{f}`" for f in files)
                    + f"\n\nAtualize a branch em cima da `{DEST}` e resolva o conflito. A revisão vale para o código que vai "
                    "entrar, e com conflito ele ainda não existe. Com o commit novo, o PR volta para a revisão.\n")
    for cmd, arg in (("comment", str(text)), ("request-changes", pr))[quiet:]:
        r = subprocess.run([sys.executable, str(HERE / "bitbucket.py"), cmd, arg], cwd=CLONE, capture_output=True, text=True)
        if r.returncode != 0 or not r.stdout.strip().endswith("ok"):
            log(f"#{pr}: conflita com a {DEST}, mas {cmd} falhou ({(r.stdout + r.stderr).strip()[:160]}); segue para a revisão")
            return False
    log(f"#{pr}: conflita com a {DEST} ({len(files)} arquivo(s)); request changes pedindo a atualização da branch")
    return True


DIRECT = "<!-- direto ao dev -->"  # primeira linha do achados.md: a revisão mandou o achado ao dev, sem o corretor
NO_FIX = {"nao_corrige_o_ticket", "decisao_de_produto"}  # o corretor não tem o que fazer: falta causa ou decisão


def last_noop(pr):
    """Commit em que a última volta do corretor neste PR terminou sem mudar nada (parcial sem correção), ou None."""
    feitos = WORK / "feitos"
    runs = sorted(d for d in feitos.glob(f"*-{pr}") if re.fullmatch(rf"\d{{8}}-\d{{4}}-{pr}", d.name)) if feitos.is_dir() else []
    if not runs:
        return None
    try:
        v = json.loads((runs[-1] / "veredito.json").read_text())
        if v.get("estado") == "aprovado" or v.get("corrigido"):
            return None
        return json.loads((runs[-1] / "marca.json").read_text()).get("commit")
    except (OSError, ValueError):
        return None


def round_categories(rodada, pr):
    """Categorias que a revisão desta rodada registrou para o PR."""
    cats = []
    try:
        with open(DIR / "vereditos.jsonl") as fh:
            for line in fh:
                try:
                    v = json.loads(line)
                except ValueError:
                    continue
                if v.get("rodada") == rodada and str(v.get("pr")) == pr:
                    cats = v.get("categorias") or []
    except OSError:
        pass
    return cats


def to_review():
    """PRs que `bitbucket.py list` marca REVISAR: {pr: commit atual da branch de origem}."""
    r = subprocess.run([sys.executable, str(HERE / "bitbucket.py"), "list", "--dest", DEST,
                        *(["--reviewer", REVIEWER] if URGENT else [])],
                       cwd=CLONE, capture_output=True, text=True)
    if r.returncode != 0:
        warn(f"listagem falhou: {(r.stderr or r.stdout).strip()[:300]}")
        sys.exit(1)
    prs, agent, tickets = {}, {}, {}
    for line in r.stdout.splitlines():
        parts = line.split(" | ", 4)
        if len(parts) == 5 and parts[3].startswith("REVISAR"):
            branch = parts[1].split(" -> ")[0]
            h = subprocess.run(["git", "rev-parse", "--short=12", f"origin/{branch}"],
                               cwd=CLONE, capture_output=True, text=True)
            # PR do agente de bugfix vai para o fim da fila: o de dev passa na frente
            (agent if branch.startswith(AGENT_BRANCH) else prs)[parts[0]] = h.stdout.strip() if h.returncode == 0 else "?"
            tickets[parts[0]] = TICKET.findall(line)
    queue = {**prs, **agent}
    # ordem da rodada: PrazoSLA do ticket, do mais próximo para o mais distante, para não estourar SLA (Ari, 17/11);
    # sem prazo (ou sem ticket) vai depois, na ordem acima (dev antes do agente, quem espera há mais tempo primeiro)
    due = {pr: min((d for d in map(sla_due, tickets.get(pr) or []) if d), default=None) for pr in queue}
    order = sorted(queue, key=lambda pr: (due[pr] is None, due[pr] or 0))
    return {pr: queue[pr] for pr in order}


def plugin_version():
    try:
        return json.loads((HERE.parents[2] / ".claude-plugin" / "plugin.json").read_text())["version"]
    except (OSError, ValueError, KeyError):
        return "?"


def scores(v):
    """Notas por eixo do registro: só os eixos conhecidos, nota inteira de 0 a 10."""
    out = {}
    for axis, s in (v.get("notas") or {}).items() if isinstance(v.get("notas"), dict) else ():
        try:
            n = int(s["n"] if isinstance(s, dict) else s)
        except (KeyError, TypeError, ValueError):
            continue
        if axis in ("seguranca", "risco", "ticket") and 0 <= n <= 10:
            out[axis] = {"n": n, "porque": str(s.get("porque", ""))[:300] if isinstance(s, dict) else ""}
    return out


def depends(v):
    """Partes da correção fora do PR (outro repositório ou PR), como a revisão declarou; o que vier torto é descartado."""
    out = []
    for d in v.get("depende_de") or []:
        if isinstance(d, dict) and d.get("repo"):
            out.append({k: str(d.get(k) or "")[:200] for k in ("repo", "ref", "o_que")})
    return out[:5]


def open_doors(v):
    """Furos de segurança achados em porta irmã, fora do ticket: só os com arquivo:linha."""
    out = []
    for d in v.get("portas_abertas") or []:
        if isinstance(d, dict) and d.get("onde"):
            out.append({k: str(d.get(k) or "")[:300] for k in ("onde", "o_que")})
    return out[:5]


def commit_hash(ref):
    """O registro às vezes traz a branch no lugar do commit; a branch some depois do merge e a calibração perde o PR."""
    if not ref:
        return ref
    c = subprocess.run(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], cwd=CLONE, capture_output=True, text=True)
    return c.stdout.strip()[:10] if c.returncode == 0 else ref


def keep_verdicts(record, out):
    """Junta o registro da rodada em vereditos.jsonl (histórico para estatística), com a hora e a rodada.
    Linha inválida ou categoria fora da lista é guardada como 'outro', para não perder o PR."""
    if not record.exists():
        return
    with open(DIR / "vereditos.jsonl", "a") as fh:
        for line in record.read_text().splitlines():
            try:
                v = json.loads(line)
                pr = str(v["pr"]).lstrip("#")
            except (ValueError, KeyError, TypeError):
                continue
            cats = [c if c in CATEGORIES else "outro" for c in v.get("categorias") or []]
            fh.write(json.dumps({"quando": now(), "rodada": out.name, "pr": pr, "commit": commit_hash(v.get("commit")),
                                 "tickets": [str(t) for t in v.get("tickets") or [] if isinstance(t, str)][:10], "veredito": v.get("veredito"), "categorias": cats, "notas": scores(v),
                                 "depende_de": depends(v), "portas_abertas": open_doors(v),
                                 "plugin": plugin_version(), "modelo": MODEL or "padrão"}, ensure_ascii=False) + "\n")
    record.unlink()


CALIBRATE = ("Calibração da régua, sem ninguém acompanhando: não pergunte nada. Só avalia: não escreva no Bitbucket "
             "(pare no Passo 4; a escrita está bloqueada). Revise cada PR abaixo isoladamente, como ele estava no commit "
             "indicado, contra a base indicada no destino: o diff é `git diff <base> <commit>` e o código é o do commit "
             "(`git show <commit>:<arquivo>`). Ignore o estado atual do PR (mergeado, recusado, aprovado) e tudo o que veio "
             "depois da data do commit: comentários do PR e do ticket, revisões, QA. É isso que está sendo medido.\n{prs}\n"
             "Registre o veredito de cada PR em {record} (seção \"Registro do veredito\" da skill). "
             "Escreva o relatório final em português.")


TICKET = __import__("re").compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
SWEEP_HOURS = int(os.environ.get("REVISOR_VARRER_HORAS", "24"))


_SLA = {}


def sla_due(ticket):
    """PrazoSLA do ticket no YouTrack (ms desde a época), ou None (sem prazo, sem acesso, erro). Cache da rodada."""
    if ticket in _SLA:
        return _SLA[ticket]
    import urllib.request, urllib.parse
    url = (os.environ.get("YOUTRACK_URL", "").rstrip("/") + f"/api/issues/{ticket}?"
           + urllib.parse.urlencode({"fields": "customFields(name,value)"}))
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ.get('YOUTRACK_API_TOKEN', '')}",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
        v = next((c.get("value") for c in d.get("customFields", []) if c.get("name") == "PrazoSLA"), None)
        _SLA[ticket] = v if isinstance(v, int) else None
    except Exception:
        _SLA[ticket] = None
    return _SLA[ticket]


def resolved(ticket):
    """Quando o ticket foi resolvido (datetime) e em que estado, ou (None, estado). Erro de leitura: (None, None)."""
    import urllib.request, urllib.parse
    url = (os.environ.get("YOUTRACK_URL", "").rstrip("/") + f"/api/issues/{ticket}?"
           + urllib.parse.urlencode({"fields": "resolved,customFields(name,value(name))"}))
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ.get('YOUTRACK_API_TOKEN', '')}",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.load(r)
    except Exception:
        return None, None
    state = next((c["value"].get("name") for c in d.get("customFields", [])
                  if c.get("name") == "State" and isinstance(c.get("value"), dict)), "?")
    when = d.get("resolved")
    return (datetime.datetime.fromtimestamp(when / 1000, datetime.timezone.utc) if when else None), state


def sweep(apply):
    """PR aberto cujo ticket fechou há mais de SWEEP_HOURS e que não recebeu commit depois: recusa com o motivo."""
    subprocess.run(["git", "fetch", "origin", "--prune", "-q"], cwd=CLONE, capture_output=True)
    base = f"{bitbucket.resolve_repo(None)}/pullrequests"
    limit = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=SWEEP_HOURS)
    found = 0
    for p in bitbucket.open_prs(base, DEST):
        pr, branch = str(p["id"]), p["source"]["branch"]["name"]
        tickets = list(dict.fromkeys(TICKET.findall(f"{branch} {p['title']}")))
        if not tickets:
            continue
        info = {t: resolved(t) for t in tickets}
        if any(when is None or when > limit for when, _ in info.values()):
            continue  # algum ticket aberto, recente ou ilegível: fica
        closed = max(when for when, _ in info.values())
        last = subprocess.run(["git", "show", "-s", "--format=%cI", f"origin/{branch}"], cwd=CLONE, capture_output=True, text=True).stdout.strip()
        if not last or datetime.datetime.fromisoformat(last) > closed:
            continue  # commit depois do fechamento: alguém ainda mexe nele
        local = lambda d: d.astimezone().strftime("%d/%m")
        why = (", ".join(f"{t} foi fechado como {state} em {local(when)}" for t, (when, state) in info.items())
               + f"; o PR não recebeu commit desde {local(datetime.datetime.fromisoformat(last))}. Recusado por não ser mais "
               "relevante. A branch continua; se ainda houver algo a entrar, abra um PR novo.")
        found += 1
        if not apply:
            log(f"#{pr}: ENSAIO, recusaria — {why}")
            continue
        st, r = bitbucket.call("POST", f"{base}/{pr}/decline", body={"message": why})
        log(f"#{pr}: recusado — {why}" if st == 200 else f"#{pr}: recusa FALHOU (ERRO {st} {str(r)[:160]})")
    log(f"varredura: {found} PR(s) com ticket fechado há mais de {SWEEP_HOURS} h" + ("" if apply else " (ensaio)"))


def calibrate(answers):
    """Revisa de novo, sem escrever, os PRs do gabarito e compara com o veredito certo."""
    key = {}
    for line in pathlib.Path(answers).expanduser().read_text().splitlines():
        if line.strip():
            v = json.loads(line)
            key[str(v.get("pr", "")).lstrip("#")] = v
    bad = [f"#{pr} sem {', '.join(k for k in ('commit', 'veredito') if not v.get(k))}"
           for pr, v in key.items() if not (pr and v.get("commit") and v.get("veredito"))]
    if bad:  # sem veredito, o esperado sai vazio e bate com o registro vazio: acerto falso
        sys.exit("calibração: gabarito incompleto (cada linha leva pr, commit, veredito e categorias): " + "; ".join(bad))
    subprocess.run(["git", "fetch", "origin", "--prune", "-q"], cwd=CLONE, capture_output=True)
    lines, missing = [], []
    for pr, v in key.items():
        c = subprocess.run(["git", "rev-parse", "--verify", "-q", v["commit"] + "^{commit}"], cwd=CLONE, capture_output=True, text=True)
        if c.returncode != 0:
            missing.append(pr)
            continue
        commit = c.stdout.strip()
        base = v.get("base") or subprocess.run(["git", "merge-base", commit, f"origin/{DEST}"], cwd=CLONE, capture_output=True, text=True).stdout.strip()
        if base == commit:  # já mergeado por rebase: o merge-base é o próprio commit e o diff sairia vazio
            base = subprocess.run(["git", "rev-parse", commit + "^"], cwd=CLONE, capture_output=True, text=True).stdout.strip()
        # data do autor: o rebase do merge troca a do commit para depois da revisão
        when = subprocess.run(["git", "show", "-s", "--format=%aI", commit], cwd=CLONE, capture_output=True, text=True).stdout.strip()
        lines.append(f"- #{pr}: commit {commit[:12]}, base {base[:12]}, data do commit {when}")
    if missing:
        log(f"calibração: commit fora do clone, ficam de fora: {', '.join('#' + pr for pr in missing)}")
    if not lines:
        sys.exit("calibração: nenhum PR do gabarito com commit no clone")
    stamp = f"{datetime.datetime.now():%Y%m%d-%H%M}"
    out_dir = DIR / "calibracao"
    out_dir.mkdir(parents=True, exist_ok=True)
    record = out_dir / f"{stamp}.registro.jsonl"
    log(f"calibração: {len(lines)} PR(s), plugin {plugin_version()}, modelo {MODEL or 'padrão'}")
    with open(out_dir / f"{stamp}.log", "w") as fh:
        subprocess.run([*CLAUDE, "-p", "/revisar-pr-bitbucket " + CALIBRATE.format(prs="\n".join(lines), record=record)],
                       cwd=CLONE, stdout=fh, stderr=subprocess.STDOUT, timeout=TIMEOUT,
                       env={**{k: v for k, v in os.environ.items() if k not in ("CORRETOR_BITBUCKET_TOKEN", "YOUTRACK_WRITE_TOKEN")},
                            "BITBUCKET_SO_LEITURA": "1"})
    got = {}
    if not record.exists():
        sys.exit(f"calibração: o revisor não gravou {record}; veja o motivo em {out_dir / (stamp + '.log')}")
    for line in record.read_text().splitlines():
        try:
            v = json.loads(line)
            got[str(v["pr"]).lstrip("#")] = v
        except (ValueError, KeyError, TypeError):
            continue
    result = out_dir / f"{stamp}-{plugin_version()}-{(MODEL or 'padrao').replace('/', '_')}.jsonl"
    hits = cats = 0
    with open(result, "w") as fh:
        for pr, want in key.items():
            if pr in missing:
                continue
            v = got.get(pr, {})
            ok = v.get("veredito") == want.get("veredito")
            same = set(v.get("categorias") or []) == set(want.get("categorias") or [])
            hits += ok
            cats += ok and same
            fh.write(json.dumps({"pr": pr, "esperado": want.get("veredito"), "categorias_esperadas": want.get("categorias") or [],
                                 "veredito": v.get("veredito"), "categorias": v.get("categorias") or [], "notas": scores(v),
                                 "acertou": ok, "categorias_iguais": same, "nota_do_gabarito": want.get("nota", "")},
                                ensure_ascii=False) + "\n")
            if not ok or not same:
                log(f"  #{pr}: esperado {want.get('veredito')} {want.get('categorias') or []}, veio {v.get('veredito') or 'sem registro'} {v.get('categorias') or []}")
    n = len(key) - len(missing)
    log(f"calibração: veredito certo em {hits} de {n}; veredito e categorias certos em {cats} de {n}. Detalhe em {result}")
    record.unlink(missing_ok=True)


def main():
    if not CLONE:
        sys.exit("REVISOR_CLONE ausente: aponte para o clone do repo dos PRs")
    if URGENT and not REVIEWER:
        sys.exit("REVISOR_REVISOR ausente: --urgente precisa do nome da conta do agente no Bitbucket")
    os.chdir(CLONE)
    if "--varrer" in sys.argv[1:]:
        return sweep("--aplicar" in sys.argv[1:])
    if "--calibrar" in sys.argv[1:]:
        i = sys.argv.index("--calibrar")
        return calibrate(sys.argv[i + 1] if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--") else DIR / "gabarito.jsonl")
    if passos.pausada():  # limite de uso da conta ainda valendo: nem o fetch
        return
    if URGENT and not to_review():  # a cada 2 min: sem pedido de urgência, sai antes do fetch
        return
    (DIR / "rodadas").mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}

    f = subprocess.run(["git", "fetch", "origin", "--prune", "-q"], cwd=CLONE, capture_output=True, text=True)
    if f.returncode != 0:
        warn(f"git fetch falhou: {f.stderr.strip()[:300]}")
        sys.exit(1)

    before = to_review()
    base = f"{bitbucket.resolve_repo(None)}/pullrequests"
    flags = [] if URGENT else flagged(base, before)
    vetted = [] if URGENT or not HANDOFF else proven(base, before)
    if ONLY:
        before = {pr: commit for pr, commit in before.items() if pr == ONLY}
    for pr in REDO:
        st, info = bitbucket.call("GET", f"{base}/{pr}", params={"fields": "state,source.commit.hash"})
        if pr not in before and st == 200 and info["state"] == "OPEN":
            before[pr] = info["source"]["commit"]["hash"][:12]
    if REDO:
        before = {pr: commit for pr, commit in before.items() if pr in REDO}
    forced = set(flags) | set(REDO) | set(vetted)  # entram na rodada mesmo sem estar no REVISAR
    # a contagem vale enquanto o PR está como na última tentativa: commit ou atividade nova zera;
    # PR que saiu da lista some do estado (na via rápida a lista é parcial: o que não está nela fica)
    state = {pr: s for pr, s in state.items()
             if ((URGENT or ONLY or REDO) and pr not in before)
             or (before.get(pr) == s["commit"] and not changed_since(base, pr, s["desde"]))}
    blocked = [pr for pr in before if state.get(pr, {}).get("tentativas", 0) >= TENTATIVAS]
    waiting = [pr for pr in before if TRIAGE and pr not in blocked and pr not in flags and pr not in vetted
               and (in_correction(base, pr, before[pr]) or HANDOFF and in_validation(base, pr, before[pr]))]
    for pr in [pr for pr in before if pr not in blocked and pr not in waiting]:
        if not URGENT and hold(pr, conflicts(before[pr]), before[pr]):
            del before[pr]
            if pr in flags:
                unflag(pr, "conflito")
    todo = [pr for pr in before if pr not in blocked and pr not in waiting][:MAX]
    if not todo:
        STATE.write_text(json.dumps(state, indent=1))
        if not URGENT:
            log(f"nada a revisar ({len(blocked)} fora das rodadas por falta de veredito"
                + (f", {len(waiting)} na fila do corretor)" if TRIAGE else ")"))
        wake()
        return

    log(f"rodada{' urgente' if URGENT else ''}: {', '.join('#' + pr for pr in todo)}"
        + (f" ({len(before) - len(blocked) - len(waiting) - len(todo)} ficam para a próxima)"
           if len(before) - len(blocked) - len(waiting) > len(todo) else ""))
    out = DIR / "rodadas" / f"{datetime.datetime.now():%Y%m%d-%H%M}.log"
    started = datetime.datetime.now().timestamp()
    passed = (f"Para os que passarem, também não escreva no Bitbucket: grave {VQUEUE}/<número do PR>/aprovado.md com o "
              "veredito ✅ e, em uma ou duas linhas, o que o PR corrige — quem aprova e faz o merge é o validador, depois de "
              "provar;" if HANDOFF else "Aprove os que passarem;")
    prompt = (PROMPT_TRIAGE if TRIAGE else PROMPT).format(prs=", ".join("#" + pr for pr in todo), work=WORK, passed=passed)
    record = VERDICTS / f"{out.stem}.jsonl"
    VERDICTS.mkdir(parents=True, exist_ok=True)
    prompt += f" Registre o veredito de cada PR revisado em {record} (seção \"Registro do veredito\" da skill)."
    back = [pr for pr in todo if pr in flags]
    manual = [pr for pr in todo if pr in vetted]
    if manual:
        prompt += (f" {', '.join('#' + pr for pr in manual)} foram aprovados à mão por alguém e o validador já provou rodando "
                   f"(o que ele provou está em {PROVEN}/<número do PR>/validacao.md). A aprovação dessa pessoa não é o seu "
                   "veredito: revise do zero e decida você, com a prova como mais uma evidência.")
    again = []
    if forced & set(todo):
        prompt += (f" Os PRs {', '.join('#' + pr for pr in todo if pr in forced)} entram nesta rodada mesmo que a listagem os marque "
                   "PULAR por aprovação: a aprovação está sendo refeita. Revise-os do zero, pela régua atual.")
    if back:
        prompt += (f" Atenção a {', '.join('#' + pr for pr in back)}: já tinha passado na sua revisão, mas o validador rodou a "
                   f"prova depois e ela não fechou. A evidência está em {FLAGS}/<número do PR>/evidencia.md: leia antes de julgar, "
                   "porque ela mostra o que a revisão não viu.")
        again = [pr for pr in back if json.loads((FLAGS / pr / "marca.json").read_text()).get("falhas", 1) >= 2]
        if again:
            prompt += (f" Em {', '.join('#' + pr for pr in again)} a validação já falhou mais de uma vez, inclusive depois do "
                       "corretor: se houver achado, não mande ao corretor — escreva o achado para o dev (no achados.md, como "
                       "sempre) dizendo que a correção automática já foi tentada.")
    noop = [pr for pr in todo if TRIAGE and pr not in again and last_noop(pr) == before[pr]]
    if noop:
        prompt += (f" Em {', '.join('#' + pr for pr in noop)} a última volta do corretor terminou sem mudar nada e não houve commit "
                   "depois. Só mande ao corretor se um comentário novo trouxe a decisão ou a resposta que um achado esperava "
                   "(\"Decisão que chega por comentário\"). Se não trouxe, o achado vai direto ao dev: escreva o achados.md como "
                   "comentário de re-revisão (só o que mudou; se nada mudou, a linha de re-revisão) e ponha "
                   f"`{DIRECT}` sozinho na primeira linha.")
    try:
        code = passos.run(CLAUDE, prompt, CLONE, {k: v for k, v in os.environ.items() if k not in ("CORRETOR_BITBUCKET_TOKEN", "YOUTRACK_WRITE_TOKEN")},
                          out, TIMEOUT)
        end = f"claude saiu com {code}"
    except subprocess.TimeoutExpired:
        end = f"cortada aos {TIMEOUT // 60} min"
    except FileNotFoundError:
        warn(f"comando do Claude não encontrado: {CLAUDE[0]}")
        sys.exit(1)

    cut = passos.limite(out)
    if cut:  # nada foi revisado: sem veredito, sem tentativa, sem estado gravado; o PR volta normalmente depois do reset
        return passos.pausar(cut, log)
    keep_verdicts(record, out)
    subprocess.run(["git", "fetch", "origin", "--prune", "-q"], cwd=CLONE, capture_output=True)
    after = to_review()
    since = datetime.datetime.now(datetime.timezone.utc).isoformat()
    done = sent = handed = 0
    validate = []
    for pr in todo:
        found = WORK / pr / "achados.md"
        fresh = TRIAGE and found.exists() and found.stat().st_mtime >= started  # a triagem achou problema
        verdict = VQUEUE / pr / "aprovado.md"
        to_validator = HANDOFF and not fresh and verdict.exists() and verdict.stat().st_mtime >= started  # passou
        if pr in manual and not to_validator:
            shutil.rmtree(PROVEN / pr, ignore_errors=True)  # sem o aval do revisor, a prova guardada não serve mais
        stray = False
        if fresh and pr not in after and pr not in forced:
            st, info = bitbucket.call("GET", f"{base}/{pr}", params={"fields": "state,source.commit.hash"})
            stray = st == 200 and info["state"] == "OPEN" and info["source"]["commit"]["hash"][:12] == str(before[pr])[:12]
            if stray:
                bitbucket.call("DELETE", f"{base}/{pr}/approve")
                bitbucket.forget(f"{base}/{pr}")
                log(f"#{pr}: a revisão aprovou e também achou problema no mesmo commit; tirei a aprovação e os achados seguem")
        # PR forçado pode nunca ter estado no REVISAR (a aprovação de outro usuário continua lá): o veredito vale assim mesmo
        if not stray and after.get(pr) != before[pr] and not ((fresh or to_validator) and pr in forced and pr not in after):  # saiu do REVISAR, ou recebeu commit durante a rodada
            done += pr not in after
            state.pop(pr, None)
            if pr in back and pr not in after:
                unflag(pr, "revisado")
            if fresh and pr not in after and pr not in forced:  # fechado (mergeado, recusado) no meio da rodada: os achados não vão a ninguém
                (WORK / "feitos").mkdir(parents=True, exist_ok=True)
                shutil.move(str(WORK / pr), str(WORK / "feitos" / f"{datetime.datetime.now():%Y%m%d-%H%M}-{pr}-fechado"))
            continue
        cats = round_categories(out.name, pr) if fresh else []
        why = ("validação falhou de novo depois do corretor" if pr in again
               else "a revisão mandou direto (corretor já tentou sem mudança e não há decisão nova)" if fresh and found.read_text().lstrip().startswith(DIRECT)
               else f"só achado que o corretor não resolve ({', '.join(cats)})" if fresh and cats and set(cats) <= NO_FIX
               else None)
        if fresh and why:  # o corretor não tem o que fazer: o achado vai direto ao dev
            found.write_text(found.read_text().replace(DIRECT, "", 1).lstrip())
            for cmd, arg in (("comment", str(found)), ("request-changes", pr)):
                r = subprocess.run([sys.executable, str(HERE / "bitbucket.py"), cmd, arg, "--isolado"], cwd=CLONE, capture_output=True, text=True)
                if not r.stdout.strip().endswith("ok"):
                    log(f"#{pr}: {cmd} FALHOU ({(r.stdout + r.stderr).strip()[:160]})")
            log(f"#{pr}: {why}; achado e request changes direto para o dev")
            (WORK / "feitos").mkdir(parents=True, exist_ok=True)
            shutil.move(str(WORK / pr), str(WORK / "feitos" / f"{datetime.datetime.now():%Y%m%d-%H%M}-{pr}-dev"))
            if pr in back:
                unflag(pr, "dev")
            state.pop(pr, None)
            continue
        if fresh:  # vai ao corretor
            shutil.rmtree(VQUEUE / pr, ignore_errors=True)  # aprovação de uma rodada anterior não vale mais
            (WORK / pr / "marca.json").write_text(json.dumps({"commit": before[pr], "desde": since}))
            sent += 1
            state.pop(pr, None)
            if pr in back:
                unflag(pr, "corretor")
            continue
        if to_validator and pr in back:  # passou de novo, mesmo com a evidência: aprova, e o merge fica com uma pessoa
            for cmd, arg in (("comment", str(FLAGS / pr / "nota.md")), ("approve", pr)):
                r = subprocess.run([sys.executable, str(HERE / "bitbucket.py"), cmd, arg, "--isolado"], cwd=CLONE, capture_output=True, text=True)
                if not r.stdout.strip().endswith("ok"):
                    log(f"#{pr}: {cmd} FALHOU ({(r.stdout + r.stderr).strip()[:160]})")
            log(f"#{pr}: revisão mantida mesmo com a evidência do validador; aprovado, com nota de merge manual")
            shutil.rmtree(VQUEUE / pr, ignore_errors=True)
            unflag(pr, "mantido")
            state.pop(pr, None)
            continue
        if to_validator:  # sem aprovação no Bitbucket: o validador prova, aprova e faz o merge
            (VQUEUE / pr / "marca.json").write_text(json.dumps({"commit": before[pr], "desde": since}))
            handed += 1
            validate.append(pr)
            state.pop(pr, None)
            continue
        n = state.get(pr, {}).get("tentativas", 0) + 1
        state[pr] = {"commit": before[pr], "tentativas": n, "desde": since}
        if n >= TENTATIVAS:
            warn(f"PR #{pr}: {n} rodadas sem veredito no commit {before[pr]}; fora das rodadas até commit, comentário "
                 f"ou mudança de estado. "
                 f"Última rodada: {out}")
    STATE.write_text(json.dumps(state, indent=1))
    log(f"fim ({end}): {done} de {len(todo)} saíram do REVISAR" + (f", {sent} para o corretor" if TRIAGE else "")
        + (f", {handed} para o validador" if HANDOFF else "")
        + f"; saída em {out}")
    wake()
    for pr in validate:
        validator(pr)


if __name__ == "__main__":
    main()
