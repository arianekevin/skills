#!/usr/bin/env bash
# montar.sh — monta versão principal ou hotfix do nectarcrm e dá push na tag.
#
#   montar.sh preparar  [--plano]
#   montar.sh principal [--plano]
#   montar.sh hotfix    [--plano] [--base <tag>] <commit>...
#   montar.sh servico   [--plano] <tag-do-crm>
#   montar.sh promover  [--plano] <tag-principal>
#
# Preparar: calcula a próxima principal, faz o bump do pom na alpha (push, sem tag) e chama
# preparar.py: valor no campo Versão do Engage, tickets aptos do backend e ticket de versão.
# Principal: commit "chore: bump versao" no pom sobre a ponta da origin/alpha, com a tag;
# sobe a tag e o bump na alpha juntos. Se o preparo já fez o bump, só põe a tag na ponta.
# Depois, preparar.py --montagem acerta tickets e ticket de versão.
# Hotfix: parte da versão mais recente (principal ou hotfix; com --base vYY.T.NNN, a mais
# recente daquela principal), cria hotfix/<nova> num worktree em .claude/worktrees/,
# aplica só os commits pedidos (cherry-pick -x, na ordem em que entraram na alpha) e põe
# a tag. O hotfix não mexe no pom. --plano mostra o que faria e não cria nada.
# Serviço (rodado no clone do serviço que sobe junto com o CRM): põe a tag do CRM na
# ponta da origin/alpha do serviço, sem bump. O número é sempre o do CRM, mesmo pulando.
# Promover (roda sozinho no fim da principal e do serviço; SEM_PROMOVER=1 pula): insider vai
# para a tag nova e master para a principal anterior (nunca hotfix), só por fast-forward.
#
# Saída: 0 ok · 2 uso/validação · 3 conflito no cherry-pick (nada fica criado) ·
#        4 falha de API do Engage/Bitbucket · 5 projeto ou ticket a confirmar (nada gravado no Engage) ·
#        6 master ou insider não é fast-forward (a branch divergente fica como está).
set -euo pipefail

REPO=${REPO:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}
ALPHA=${ALPHA:-origin/alpha}
ALPHA_CRM=${ALPHA_CRM:-origin/alpha}
POM=${POM:-br.com.colmeia.crm/pom.xml}
ARTIFACT=${ARTIFACT:-nectar-crm}
RE_VERSAO='^v[0-9]{2}\.[1-4]\.[0-9]{3}(\.[0-9]+)?$'
RE_PRINCIPAL='^v[0-9]{2}\.[1-4]\.[0-9]{3}$'

erro() { echo "ERRO: $*" >&2; exit 2; }

cd "$REPO"
git fetch -q origin
# Tag local divergente do origin não derruba a montagem: avisa e segue com a local.
if ! saida=$(git fetch origin --tags 2>&1); then
  echo "AVISO: tags locais diferentes do origin (ficou a local):" >&2
  grep 'rejected' <<<"$saida" | sed 's/^/  /' >&2 || echo "$saida" >&2
fi
git rev-parse -q --verify "$ALPHA^{commit}" >/dev/null || erro "$ALPHA não existe"

RE_SOLTA='^v[0-9]{2}\.[1-4]\.[0-9]{1,3}(\.[0-9]+)?$'
normalizar() { awk -F. -v OFS=. '{ if (NF >= 3 && $3 ~ /^[0-9]+$/) $3 = sprintf("%03d", $3); print }'; }
MAPA_TAGS=$(git tag -l 'v*' | { grep -E "$RE_SOLTA" || true; } | while read -r t; do printf '%s %s\n' "$(normalizar <<<"$t")" "$t"; done)
tag_real() { local r; r=$(awk -v n="$1" '$1 == n && $2 == n {print $2; exit}' <<<"$MAPA_TAGS"); [ -n "$r" ] || r=$(awk -v n="$1" '$1 == n {print $2; exit}' <<<"$MAPA_TAGS"); echo "${r:-$1}"; }
versoes() { awk '{print $1}' <<<"$MAPA_TAGS" | sort -uV; }
existe_tag() { git rev-parse -q --verify "refs/tags/$(tag_real "$1")" >/dev/null; }

# Período = trimestre da data de hoje (é o que as tags v26.1..v26.4 seguem).
dias_ate_a_subida() {
  case $(date +%u) in 1|3) echo 0 ;; 2|7) echo 1 ;; 6) echo 2 ;; 5) echo 3 ;; 4) echo 4 ;; esac
}
dia_da_subida() { local n; n=$(dias_ate_a_subida); date -v+"${n}"d +%F 2>/dev/null || date -d "+$n days" +%F; }
formatar_data() { date -j -f %Y-%m-%d "$1" "+$2" 2>/dev/null || date -d "$1" "+$2"; }
subida_e_quarta() {
  if [ -z "${SEM_ENGAGE:-}" ]; then
    [ "$(REPO="$REPO" python3 "$AQUI/preparar.py" --versao "$1" --subida | cut -f1)" = quarta ]
  else
    [ "$(formatar_data "$(dia_da_subida)" %u)" = 3 ]
  fi
}
periodo() { local d; d=$(dia_da_subida); echo "v$(formatar_data "$d" %y).$(( ($(formatar_data "$d" %-m) - 1) / 3 + 1 ))"; }

modo=${1:-}; shift || true
plano=0; base_pedida=""; numero_pedido=""; linha_app=0; args=()
while [ $# -gt 0 ]; do
  case $1 in
    --plano) plano=1 ;;
    --base) base_pedida=${2:?--base precisa de uma tag}; shift ;;
    --numero) numero_pedido=${2:?--numero precisa de uma tag}; shift ;;
    --app) linha_app=1 ;;
    *) args+=("$1") ;;
  esac
  shift
done

AQUI=$(cd "$(dirname "$0")" && pwd)
CONF=${PREPARAR_CONF:-$HOME/.claude/montar-versao/projetos.conf}

opcao_do_conf() {
  [ -f "$CONF" ] || return 0
  awk -v s="$1" -v k="$2=" '{ sub(/#.*/, "") }
    tolower($1) == s { for (i = 3; i <= NF; i++) if (index($i, k) == 1) print substr($i, length(k) + 1) }' "$CONF"
}
slug_do_repo() { basename "$(git remote get-url origin)" .git | tr '[:upper:]' '[:lower:]'; }

ultima_tag_propria() {
  git tag -l "$1*" | awk -v p="$1" '{ resto = substr($0, length(p) + 1) } resto ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/' | sort -V | tail -1
}

montar_tag_propria() {
  local versao=$1 prefixo=$2 ramo=$3 atual alvo ultima faixa n nova tickets resumo juntar conflitos rc=0 wt sha ok=0
  [ -n "$ramo" ] || erro "$CONF: tag= pede producao=<branch> na linha do serviço"
  atual=$(git rev-parse -q --verify "refs/remotes/origin/$ramo^{commit}") || erro "origin/$ramo não existe"
  alvo=$(git rev-parse "$ALPHA^{commit}")
  ultima=$(ultima_tag_propria "$prefixo")
  [ -n "$ultima" ] || erro "nenhuma tag $prefixo* para continuar a numeração"
  git merge-base --is-ancestor "refs/tags/$ultima" "$atual" \
    || erro "$ultima, a última publicada, não está na origin/$ramo; publicar dela tiraria código do ar"
  faixa=("$atual" "$alvo" "^refs/tags/$ultima")
  echo "Serviço:          $(slug_do_repo) (tag própria; produção em origin/$ramo)"
  if [ "$(git rev-list --count --no-merges "${faixa[@]}")" = 0 ]; then
    echo "Nada desde $ultima; sem tag nova"
    return 0
  fi
  n=${ultima##*.}
  nova=$(printf '%s.%0*d' "${ultima%.*}" "${#n}" $((10#$n + 1)))
  tickets=$(git log --format=%B "${faixa[@]}" | { grep -oE '\b[A-Z]{2,5}-[0-9]+\b' || true; } \
    | { grep -vE '^(UTF|SHA|ISO)-' || true; } | sort -uV | paste -sd, - | sed 's/,/, /g')
  resumo="$versao${tickets:+: $tickets}"
  echo "Tag:              $nova ($resumo)"
  echo "Desde $ultima:    $(git rev-list --count --no-merges "${faixa[@]}") commits"
  if git merge-base --is-ancestor "$alvo" "$atual"; then
    juntar=nada
    echo "origin/$ramo:     já tem a ${ALPHA#origin/}"
  elif git merge-base --is-ancestor "$atual" "$alvo"; then
    juntar=ff
    echo "origin/$ramo:     fast-forward até a ${ALPHA#origin/} ($(git log -1 --format='%h %s' "$alvo"))"
  else
    juntar=merge
    echo "origin/$ramo:     andou $(git rev-list --count "$alvo..$atual") commit(s) fora da ${ALPHA#origin/}; merge da ${ALPHA#origin/} nela"
    conflitos=$(git merge-tree --write-tree --name-only --no-messages "$atual" "$alvo" 2>&1) || rc=$?
    if [ $rc = 1 ]; then
      echo "CONFLITO no merge da ${ALPHA#origin/} na $ramo. Arquivos:" >&2
      sed '1d;/^$/d;s/^/  /' <<<"$conflitos" >&2
      echo "Nada criado." >&2
      exit 3
    fi
    [ $rc = 0 ] || erro "git merge-tree: $conflitos"
  fi
  [ $plano = 1 ] && { echo "(plano: nada criado)"; return 0; }

  wt="$REPO/.claude/worktrees/servico-$nova"
  [ -e "$wt" ] && erro "worktree já existe: $wt"
  git worktree add -q --detach "$wt" "$atual"
  case $juntar in
    ff) git -C "$wt" merge -q --ff-only "$alvo" ;;
    merge) git -C "$wt" merge -q --no-ff --no-verify -m "Merge branch '${ALPHA#origin/}' ($resumo)" "$alvo" ;;
  esac \
    && [ -f "$wt/VERSION" ] \
    && printf '%s\n' "$nova" > "$wt/VERSION" \
    && { git -C "$wt" diff --quiet -- VERSION \
         || git -C "$wt" commit -q --no-verify -m "chore(version): bump pra $nova ($resumo)" -- VERSION; } \
    && git -C "$wt" tag -a "$nova" -m "$nova: $resumo" && ok=1
  sha=$(git -C "$wt" rev-parse HEAD)
  [ $ok = 1 ] || { git -C "$wt" merge --abort 2>/dev/null || true; git -C "$wt" reset -q --hard; }
  git worktree remove "$wt"
  [ $ok = 1 ] || erro "não consegui montar a $nova (merge, arquivo VERSION ou tag); nada subiu"

  if ! git push -q --atomic origin "$sha:refs/heads/$ramo" "refs/tags/$nova"; then
    git tag -d "$nova" >/dev/null
    erro "push recusado (a $ramo andou?); nada subiu. Rode de novo"
  fi
  git fetch -q origin
  echo "Pronto: tag $nova e $ramo no origin, em $(git log -1 --format='%h %s' "$sha")"
}

ultima_principal_na_alpha() {
  local t
  for t in $(versoes | grep -E "$RE_PRINCIPAL" | sort -rV); do
    git merge-base --is-ancestor "refs/tags/$(tag_real "$t")" "$ALPHA" && { echo "$t"; return; }
  done
}

versao_preparada() {
  [ -z "${SEM_ENGAGE:-}" ] || return 0
  local ultima; ultima=$(ultima_principal_na_alpha)
  REPO="$REPO" python3 "$AQUI/preparar.py" --versao "${ultima:-v00.1.000}" --preparada
}

proxima_principal() {
  local p ultima n preparada
  preparada=$(versao_preparada) || exit $?
  if [ -n "$preparada" ]; then echo "$preparada"; return; fi
  p=$(periodo)
  ultima=$(versoes | grep -E "$RE_PRINCIPAL" | grep -F "$p." | tail -1 || true)
  if [ -n "$ultima" ]; then n=$((10#${ultima##*.} + 1)); else n=1; fi
  printf '%s.%03d' "$p" "$n"
}

# Versão do artefato no pom de um commit.
versao_no_pom() {
  git show "$1:$POM" | perl -0ne "print \$1 if m{<artifactId>$ARTIFACT</artifactId>\s*<version>([^<]+)}"
}

# Master na principal anterior, insider na nova. Sem hotfix: sempre a tag principal.
# Só fast-forward; branch que não existe no origin é pulada; divergência não força (saída 6).
promover() {
  local nova=$1 anterior b alvo atual refs=() divergiu=0 ramos="master insider"
  if subida_e_quarta "$nova"; then
    ramos="insider"
    echo; echo "master: subida de quarta (só insider), fica como está"
  fi
  anterior=$(versoes | grep -E "$RE_PRINCIPAL" | grep -vx "$nova" \
    | while read -r t; do [ "$(printf '%s\n%s\n' "$t" "$nova" | sort -V | head -1)" = "$t" ] && echo "$t"; done | tail -1)
  echo
  for b in $ramos; do
    case $b in master) alvo=$anterior ;; insider) alvo=$nova ;; esac
    if ! atual=$(git rev-parse -q --verify "refs/remotes/origin/$b^{commit}"); then
      echo "$b: não existe no origin, pulada"; continue
    fi
    [ -n "$alvo" ] || { echo "$b: sem principal anterior a $nova, fica como está"; continue; }
    local sha; sha=$(git rev-parse "refs/tags/$(tag_real "$alvo")^{commit}")
    if [ "$atual" = "$sha" ]; then
      echo "$b: já em $alvo"
    elif git merge-base --is-ancestor "$atual" "$sha"; then
      echo "$b: $(git describe --tags --exact-match "$atual" 2>/dev/null || git rev-parse --short "$atual") → $alvo"
      refs+=("$sha:refs/heads/$b")
    else
      echo "DIVERGE: $b ($(git log -1 --format='%h %s' "$atual")) não é ancestral de $alvo; fica como está" >&2
      git log --format='  %h %cs %an: %s' "$sha..$atual" | head -10 >&2
      divergiu=1
    fi
  done
  [ $plano = 1 ] && return 0
  if [ ${#refs[@]} -gt 0 ]; then
    git push -q origin "${refs[@]}" || { echo "ERRO: push de master/insider recusado" >&2; exit 6; }
    git fetch -q origin
  fi
  [ $divergiu = 0 ] || exit 6
}

case $modo in
montar)
  [ ${#args[@]} -eq 0 ] || erro "montar decide sozinho entre preparar e principal; não recebe argumentos"
  [ -z "${SEM_ENGAGE:-}" ] || erro "montar precisa do Engage para decidir; use preparar ou principal"
  ultima=$(ultima_principal_na_alpha)
  preparada=$(versao_preparada) || exit $?
  echo "Última principal na ${ALPHA#origin/}: ${ultima:-nenhuma}"
  pl=(); [ $plano = 1 ] && pl=(--plano)
  if [ -n "$preparada" ]; then
    echo "No Engage: $preparada já preparada → montar a tag"
    echo
    exec bash "$0" principal ${pl[@]+"${pl[@]}"}
  fi
  echo "No Engage: nenhuma versão depois de ${ultima:-nenhuma} → preparar a próxima"
  echo
  exec bash "$0" preparar ${pl[@]+"${pl[@]}"}
  ;;

promover)
  [ ${#args[@]} -eq 1 ] || erro "informe a tag principal (ex.: v26.4.010)"
  grep -qE "$RE_PRINCIPAL" <<<"${args[0]}" || erro "${args[0]} não é principal (hotfix não vai para master/insider)"
  existe_tag "${args[0]}" || erro "tag ${args[0]} não existe"
  promover "${args[0]}"
  ;;

master)
  [ ${#args[@]} -eq 1 ] || erro "informe a tag principal em que o app está (ex.: v26.4.013)"
  grep -qE "$RE_PRINCIPAL" <<<"${args[0]}" || erro "${args[0]} não é principal (a master não vai para hotfix)"
  existe_tag "${args[0]}" || erro "tag ${args[0]} não existe"
  atual=$(git rev-parse -q --verify "refs/remotes/origin/master^{commit}") || erro "origin/master não existe"
  sha=$(git rev-parse "refs/tags/$(tag_real "${args[0]}")^{commit}")
  if [ "$atual" = "$sha" ]; then echo "master: já em ${args[0]}"; exit 0; fi
  git merge-base --is-ancestor "$atual" "$sha" || { echo "DIVERGE: master não é ancestral de ${args[0]}; fica como está" >&2; git log --format='  %h %cs %an: %s' "$sha..$atual" | head -10 >&2; exit 6; }
  echo "master: $(git describe --tags --abbrev=0 "$atual" 2>/dev/null || git rev-parse --short "$atual") → ${args[0]} (fast-forward)"
  [ $plano = 1 ] && exit 0
  git push -q origin "$sha:refs/heads/master" || { echo "ERRO: push da master recusado" >&2; exit 6; }
  ;;

preparar)
  [ ${#args[@]} -eq 0 ] || erro "o preparo sai sempre da ponta da $ALPHA"
  nova=$(proxima_principal)
  existe_tag "$nova" && erro "tag $nova já existe"
  versao_pom=${nova#v}
  alvo=$(git rev-parse "$ALPHA^{commit}")
  echo "Próxima versão:   $nova"
  if [ "$(versao_no_pom "$alvo")" = "$versao_pom" ]; then
    echo "Pom na $ALPHA:    já em $versao_pom (bump feito)"
  else
    echo "Bump do pom:      $(versao_no_pom "$alvo") → $versao_pom sobre $(git log -1 --format='%h %s' "$alvo")"
    if [ $plano = 0 ]; then
      wt="$REPO/.claude/worktrees/preparar-$nova"
      [ -e "$wt" ] && erro "worktree já existe: $wt"
      git worktree add -q --detach "$wt" "$alvo"
      perl -0pi -e "s{(<artifactId>$ARTIFACT</artifactId>\s*<version>)[^<]+}{\${1}$versao_pom}" "$wt/$POM"
      if git -C "$wt" diff --quiet -- "$POM"; then
        git worktree remove --force "$wt"; erro "não achei a versão do $ARTIFACT no $POM"
      fi
      git -C "$wt" commit -q -m "chore: bump versao para $versao_pom" -- "$POM"
      bump=$(git -C "$wt" rev-parse HEAD)
      git worktree remove "$wt"
      # Só fast-forward: se a alpha andou, o push é recusado e nada sobe.
      git push -q origin "$bump:refs/heads/${ALPHA#origin/}" \
        || erro "push recusado (a ${ALPHA#origin/} andou?); nada subiu. Rode de novo"
      git fetch -q origin
      echo "Bump na ${ALPHA#origin/}:   $(git log -1 --format='%h %s' "$bump")"
    fi
  fi
  echo
  pl=(); [ $plano = 1 ] && pl=(--plano)
  REPO="$REPO" python3 "$AQUI/preparar.py" --versao "$nova" ${pl[@]+"${pl[@]}"} ${TROCAR:+--trocar $TROCAR} ${MANTER:+--manter $MANTER} ${OUTROS:+--outros $OUTROS}
  ;;

principal)
  [ ${#args[@]} -eq 0 ] || erro "a principal sai sempre da ponta da $ALPHA (o bump vai em cima dela)"
  alvo=$(git rev-parse "$ALPHA^{commit}")

  nova=$(proxima_principal)
  existe_tag "$nova" && erro "tag $nova já existe"

  anterior=$(versoes | grep -E "$RE_PRINCIPAL" | tail -1 || true)
  echo "Versão principal: $nova"
  echo "Sobre:            $(git log -1 --format='%h %cs %s' "$alvo")"
  if [ -n "$anterior" ]; then
    git merge-base --is-ancestor "refs/tags/$(tag_real "$anterior")" "$alvo" \
      || erro "$ALPHA não contém a versão anterior $anterior"
    echo "Desde $anterior:   $(git rev-list --count "refs/tags/$(tag_real "$anterior")..$alvo") commits"
  fi
  versao_pom=${nova#v}
  ja_tem_bump=0
  [ "$(versao_no_pom "$alvo")" = "$versao_pom" ] && ja_tem_bump=1
  if [ $ja_tem_bump = 1 ]; then
    echo "Pom:              já em $versao_pom (preparo fez o bump); a tag vai na ponta"
  fi
  candidatos=""
  if [ -z "${SEM_ENGAGE:-}" ]; then
    candidatos=$(REPO="$REPO" python3 "$AQUI/preparar.py" --versao "$nova" --candidatos) || exit $?
  fi
  if [ -n "$candidatos" ]; then
    echo "Serviços com commit desde a última versão (cada um recebe a tag $nova):"
    while IFS=$'\t' read -r s n ramo clone avisos; do
      propria=$(opcao_do_conf "$s" tag)
      echo "  $s: $n commit(s) em $ramo${propria:+ e origin/$(opcao_do_conf "$s" producao)  (recebe a próxima $propria..., não a do CRM)}$([ "$avisos" = "-" ] || echo "  AVISO: $avisos")"
    done <<<"$candidatos"
    if [ $plano = 0 ] && [ -z "${SERVICOS+x}" ]; then
      echo "A CONFIRMAR: quais serviços entram? Pergunte a quem acionou (escolha múltipla) e rode de novo com" >&2
      echo "  SERVICOS=\"slug1 slug2\"  (ou SERVICOS=nenhum). Nada foi criado." >&2
      exit 5
    fi
  fi
  escolhidos=""
  [ "${SERVICOS:-}" = "nenhum" ] || escolhidos=${SERVICOS:-}
  sem=""
  while IFS=$'\t' read -r s _; do
    [ -n "$s" ] || continue
    case " $escolhidos " in *" $s "*) ;; *) sem="$sem $s" ;; esac
  done <<<"$candidatos"
  [ -z "$sem" ] || [ -z "${SERVICOS+x}" ] || export SEM_SERVICO="${SEM_SERVICO:-}$sem"
  if [ $plano = 1 ]; then
    while IFS=$'\t' read -r s n ramo clone avisos; do
      [ -n "$s" ] && [ -n "$(opcao_do_conf "$s" tag)" ] || continue
      if [ -n "${SERVICOS+x}" ]; then case " $escolhidos " in *" $s "*) ;; *) continue ;; esac; fi
      echo; echo "== serviço $s =="
      REPO="$clone" ALPHA="$ramo" bash "$AQUI/montar.sh" servico --plano "$nova" </dev/null || echo "ERRO: serviço $s não monta assim (saída $?)" >&2
      echo
    done <<<"$candidatos"
    if subida_e_quarta "$nova"; then
      echo "Depois: insider → $nova (fast-forward); master fica (subida de quarta, só insider)"
    elif [ -n "$anterior" ]; then
      echo "Depois: insider → $nova, master → $anterior (fast-forward)"
    fi
    [ -n "${SEM_ENGAGE:-}" ] || { echo; REPO="$REPO" python3 "$AQUI/preparar.py" --versao "$nova" --montagem --plano ${TROCAR:+--trocar $TROCAR} ${MANTER:+--manter $MANTER} ${OUTROS:+--outros $OUTROS}; }
    echo "(plano: nada criado)"; exit 0
  fi

  if [ $ja_tem_bump = 1 ]; then
    git tag "$nova" "$alvo"
  else
    wt="$REPO/.claude/worktrees/versao-$nova"
    [ -e "$wt" ] && erro "worktree já existe: $wt"
    git worktree add -q --detach "$wt" "$alvo"
    perl -0pi -e "s{(<artifactId>$ARTIFACT</artifactId>\s*<version>)[^<]+}{\${1}$versao_pom}" "$wt/$POM"
    if git -C "$wt" diff --quiet -- "$POM"; then
      git worktree remove --force "$wt"; erro "não achei a versão do $ARTIFACT no $POM"
    fi
    git -C "$wt" commit -q -m "chore: bump versao para $versao_pom" -- "$POM"
    git -C "$wt" tag "$nova"
    git worktree remove "$wt"
  fi

  # Tag e bump na alpha juntos: --atomic sobe os dois ou nenhum (alpha andou → recusa).
  if ! git push -q --atomic origin "refs/tags/$nova" "refs/tags/$nova^{commit}:refs/heads/${ALPHA#origin/}"; then
    git tag -d "$nova" >/dev/null
    erro "push recusado (a ${ALPHA#origin/} andou?); nada subiu. Rode de novo"
  fi
  echo "Pronto: tag $nova e ${ALPHA#origin/} no origin, em $(git log -1 --format='%h %s' "refs/tags/$nova")"
  [ -n "${SEM_PROMOVER:-}" ] || promover "$nova"
  for s in $escolhidos; do
    linha=$(awk -F'\t' -v s="$s" '$1==s' <<<"$candidatos")
    [ -n "$linha" ] || { echo "ERRO: $s não é candidato (sem commit ou fora da lista)" >&2; continue; }
    echo; echo "== serviço $s =="
    IFS=$'\t' read -r _ _ ramo clone _ <<<"$linha"
    REPO="$clone" ALPHA="$ramo" bash "$AQUI/montar.sh" servico "$nova" || echo "ERRO: serviço $s falhou (exit $?)" >&2
  done
  # Engage: tickets que ficaram aptos na semana e a linha App do ticket de versão.
  [ -n "${SEM_ENGAGE:-}" ] || { echo; REPO="$REPO" python3 "$AQUI/preparar.py" --versao "$nova" --montagem ${TROCAR:+--trocar $TROCAR} ${MANTER:+--manter $MANTER} ${OUTROS:+--outros $OUTROS}; }
  ;;

hotfix)
  [ ${#args[@]} -gt 0 ] || erro "informe os commits do hotfix"
  [ -z "$(opcao_do_conf "$(slug_do_repo)" tag)" ] || erro "$(slug_do_repo) tem tag própria; hotfix dele não sai por aqui"

  if [ $linha_app = 1 ]; then
    [ -z "$base_pedida" ] || erro "--app e --base não vão juntos"
    base_pedida=$(git tag --points-at origin/master | grep -E "$RE_PRINCIPAL" | sort -V | tail -1)
    [ -n "$base_pedida" ] || erro "origin/master não está numa tag principal; passe --base"
    echo "Linha do app (origin/master): $base_pedida"
    echo "CONFIRA: o app roda mesmo em $base_pedida? Se subiu outra principal fora da segunda, rode antes: montar.sh master <principal>"
  fi
  if [ -n "$base_pedida" ]; then
    principal=$(echo "$base_pedida" | grep -oE '^v[0-9]{2}\.[1-4]\.[0-9]{3}') || erro "--base inválida: $base_pedida"
    existe_tag "$principal" || erro "versão $principal não existe"
  else
    principal=$(versoes | grep -E "$RE_PRINCIPAL" | tail -1)
  fi
  base=$(versoes | grep -E "^${principal//./\\.}(\.[0-9]+)?$" | tail -1)
  ultimo_h=$(echo "$base" | awk -F. 'NF==4 {print $4} NF==3 {print 0}')
  nova="$principal.$((ultimo_h + 1))"
  if [ -n "$numero_pedido" ]; then
    grep -qE "^${principal//./\\.}\.[0-9]+$" <<<"$numero_pedido" || erro "--numero $numero_pedido não é hotfix de $principal"
    [ "${numero_pedido##*.}" -gt "$ultimo_h" ] || erro "--numero $numero_pedido não passa do último hotfix ($base)"
    nova=$numero_pedido
  fi
  branch="hotfix/$nova"
  existe_tag "$nova" && erro "tag $nova já existe"
  git show-ref -q --verify "refs/heads/$branch" && erro "branch local $branch já existe"
  git ls-remote --exit-code -q origin "refs/heads/$branch" >/dev/null && erro "branch $branch já existe no origin"

  # Valida e resolve cada commit.
  pedidos=()
  for c in "${args[@]}"; do
    sha=$(git rev-parse -q --verify "$c^{commit}") || erro "commit não encontrado: $c"
    git merge-base --is-ancestor "$sha" "$ALPHA" || erro "$c não está na $ALPHA (hotfix só leva o que já entrou)"
    [ "$(git rev-list --parents -n1 "$sha" | wc -w)" -eq 2 ] || erro "$c é merge; passe os commits dele"
    pedidos+=("$sha")
  done

  # Ordem da alpha; separa o que a base já tem (ancestral dela ou mesmo patch).
  aplicar=(); ja_tem=()
  ordem=$(git rev-list --reverse --topo-order "refs/tags/$(tag_real "$base")..$ALPHA")
  for sha in $ordem; do
    printf '%s\n' "${pedidos[@]}" | grep -qx "$sha" || continue
    if git cherry "refs/tags/$(tag_real "$base")" "$sha" "$sha^" | grep -q '^-'; then
      ja_tem+=("$sha")
    else
      aplicar+=("$sha")
    fi
  done
  for sha in "${pedidos[@]}"; do
    grep -qx "$sha" <<<"$ordem" || ja_tem+=("$sha")
  done

  echo "Base:   $base ($(git log -1 --format='%h %cs' "refs/tags/$(tag_real "$base")"))"
  echo "Nova:   $nova  (branch $branch)"
  echo "Aplica (${#aplicar[@]}):"
  for sha in ${aplicar[@]+"${aplicar[@]}"}; do echo "  $(git log -1 --format='%h %s' "$sha")"; done
  if [ ${#ja_tem[@]} -gt 0 ]; then
    echo "Já na base, pulados (${#ja_tem[@]}):"
    for sha in "${ja_tem[@]}"; do echo "  $(git log -1 --format='%h %s' "$sha")"; done
  fi
  [ ${#aplicar[@]} -gt 0 ] || erro "nada a aplicar: a base já tem todos os commits"
  [ $plano = 1 ] && { echo "(plano: nada criado)"; exit 0; }

  wt="$REPO/.claude/worktrees/$branch"
  [ -e "$wt" ] && erro "worktree já existe: $wt"
  git worktree add -q -b "$branch" "$wt" "refs/tags/$(tag_real "$base")"

  desfaz() { git -C "$wt" cherry-pick --abort 2>/dev/null || true
             git worktree remove --force "$wt"; git branch -q -D "$branch"; }
  for sha in ${aplicar[@]+"${aplicar[@]}"}; do
    if ! git -C "$wt" cherry-pick -x "$sha" >/dev/null 2>&1; then
      arquivos=$(git -C "$wt" diff --name-only --diff-filter=U)
      echo "CONFLITO em $(git log -1 --format='%h %s' "$sha")" >&2
      echo "Arquivos:" >&2; sed 's/^/  /' <<<"$arquivos" >&2
      echo "Commits da alpha que mexem nesses arquivos e a base não tem (candidatos a dependência):" >&2
      # shellcheck disable=SC2086
      git log --format='  %h %cs %s' "refs/tags/$(tag_real "$base")..$sha^" -- $arquivos >&2 || true
      desfaz
      echo "Nada criado." >&2
      exit 3
    fi
  done

  git -C "$wt" tag "$nova"

  git push -q origin "refs/heads/$branch" "refs/tags/$nova"
  echo "Pronto: branch $branch e tag $nova no origin (worktree $wt)"
  if [ -z "${SEM_ENGAGE:-}" ]; then
    mais_recente=$(versoes | grep -E "$RE_PRINCIPAL" | tail -1)
    ambiente=insider
    { [ $linha_app = 1 ] || [ "$principal" != "$mais_recente" ]; } && ambiente=app
    imagem="Imagem do crm"
    [ "$(basename "$REPO")" = "$(basename "${CRM:-$(dirname "$REPO")/nectarcrm}")" ] || imagem="Imagem do serviço $(basename "$REPO")"
    tickets=$(for c in "${args[@]}"; do git log -1 --format=%B "$c"; done | grep -oE '\b[A-Z]+-[0-9]+\b' | sort -u | tr '\n' ' ')
    echo
    python3 "$AQUI/ticket_hotfix.py" "$ambiente" "$imagem" "$nova" $tickets \
      || echo "AVISO: ticket do hotfix não criado; rode python3 $AQUI/ticket_hotfix.py $ambiente '$imagem' $nova $tickets" >&2
  fi
  ;;

servico)
  [ ${#args[@]} -eq 1 ] || erro "informe a tag do CRM (ex.: v26.4.007)"
  nova=${args[0]}
  grep -qE "$RE_VERSAO" <<<"$nova" || erro "tag inválida: $nova"
  grep -qE "$RE_PRINCIPAL" <<<"$nova" || erro "$nova é hotfix; serviço só acompanha a versão principal"
  prefixo=$(opcao_do_conf "$(slug_do_repo)" tag)
  if [ -n "$prefixo" ]; then
    montar_tag_propria "$nova" "$prefixo" "$(opcao_do_conf "$(slug_do_repo)" producao)"
    exit 0
  fi
  existe_tag "$nova" && erro "tag $nova já existe"
  if [ "$ALPHA" = origin/development ] && [ "$(dias_ate_a_subida)" != 0 ] && [ -z "${FORCAR:-}" ]; then
    erro "tag v26* no $(basename "$REPO") dispara produção: só no dia da subida (segunda ou quarta). FORCAR=1 para furar"
  fi
  alvo=$(git rev-parse "$ALPHA^{commit}")

  # Base: a última versão (principal ou hotfix) que o ramo já contém. Tag de versão posta fora do
  # ramo (ex.: numa feature na master) não trava: vira aviso, e quem acionou decide.
  anterior=""
  for t in $(versoes | sort -rV); do
    git merge-base --is-ancestor "refs/tags/$(tag_real "$t")" "$alvo" && { anterior=$t; break; }
  done
  ultima=$(versoes | grep -E "$RE_PRINCIPAL" | tail -1 || true)
  echo "Serviço:          $(basename "$REPO")"
  echo "Tag (do CRM):     $nova"
  echo "Sobre:            $(git log -1 --format='%h %cs %s' "$alvo")"
  if [ -n "$anterior" ]; then
    [ "$(printf '%s\n%s\n' "$anterior" "$nova" | sort -V | tail -1)" = "$nova" ] \
      || erro "$nova é anterior à última do serviço ($anterior)"
    echo "Desde $anterior:   $(git rev-list --count "refs/tags/$(tag_real "$anterior")..$alvo") commits"
  fi
  if [ -n "$ultima" ] && [ "$ultima" != "$anterior" ] && ! git merge-base --is-ancestor "refs/tags/$(tag_real "$ultima")" "$alvo"; then
    echo "AVISO: $ultima está fora de $ALPHA ($(git log -1 --format='%h %an: %s' "refs/tags/$(tag_real "$ultima")"))"
  fi
  [ $plano = 1 ] && { echo "(plano: nada criado)"; exit 0; }

  git tag "$nova" "$alvo"
  git push -q origin "refs/tags/$nova"
  echo "Pronto: tag $nova no origin, em $(git log -1 --format='%h %s' "refs/tags/$nova")"
  [ -n "${SEM_PROMOVER:-}" ] || promover "$nova"
  ;;

*)
  sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
  echo
  echo "  montar.sh montar [--plano]   versão já no Engage depois da última tag da alpha → principal; senão → preparar"
  echo "  montar.sh hotfix --app ...   base = principal em que a origin/master está (a linha do app)"
  exit 2
  ;;
esac
