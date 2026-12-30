---
name: revisar-pr-bitbucket
description: "Avalia PRs do Bitbucket para barrar o absurdo antes do merge: se corrigem o ticket (YouTrack ou Engage), se quebram algo dentro ou fora do escopo (inclusive travar banco) e se abrem brecha de segurança — e aplica o resultado no Bitbucket: PR com ajuste recebe comentário + request changes, PR ok é aprovado (sem merge). Use quando o dev invocar /revisar-pr-bitbucket, mandar um link ou filtro do tracker (YouTrack ou Engage), um link da lista de PRs do Bitbucket, uma lista de tickets, um número ou link de PR do Bitbucket ou uma branch, e pedir para 'avaliar os PRs', 'olhar os PRs desses tickets', 'revisar a versão', 'ver se pode mergear'. NÃO avalia estilo nem 'melhor forma de fazer'."
---

# Revisar PR no Bitbucket

Objetivo: não deixar passar coisa absurda. Três perguntas por PR, nada além:

1. **Resolve?** O problema do ticket (e das ampliações nos comentários) foi corrigido em todos os caminhos que levam a ele?
2. **Quebra algo?** Dentro ou fora do escopo: outros callers, telas antigas, integrações, jobs, contrato de API, dado legado — e **banco**: listagem sem paginação, carregar a conta inteira em memória, N+1 em importação, filtro sem índice, lock/migration em tabela grande.
3. **Abre brecha?** Bypass de permissão, IDOR, tenant cruzado, SQL/HQL injection, dado exposto, validação só no front, endpoint público.

Fora do escopo: nome, estilo, refatoração, "dava para fazer melhor". Só entra se causar um dos três acima.

### O que é achado
Achado é o que segura o merge: mergeado como está, o cliente do ticket continua com o erro, um fluxo em uso hoje quebra, dado se perde ou se corrompe, o banco trava, ou abre brecha. Com cenário que alguém vai encontrar em uso normal, não um caso de borda hipotético.

**PR que diz corrigir o problema do ticket e não corrige segura o merge, mesmo sendo inofensivo.** Se o erro do ticket continua acontecendo depois do merge, o veredito é ❌. Não liberam: "o diff não quebra nada", "só troca o nível ou o texto da mensagem", "o erro não aparece desde tal data, parece passageiro". Se o PR já tem comentário de revisão anterior, de qualquer autor, dizendo que ele não corrige o ticket, e não houve commit depois, esse achado continua de pé: não aprove por cima dele.

**PR de investigação é a primeira etapa da solução, não achado.** Quando a causa ainda não é conhecida, o primeiro PR costuma só acrescentar log ou diagnóstico para descobri-la; como tudo passa por PR, a solução vem em duas etapas. Esse PR passa se o que ele registra serve para achar a causa do erro do ticket (o dado que falta aparece no ponto onde o erro acontece) e se não quebra nada nem expõe dado sensível no log. Ele não fecha o ticket: registre a categoria `investigacao` (ver "Registro do veredito"). Log que não chega perto do erro do ticket, ou PR que se apresenta como correção e só mexe em log, é ❌ como acima.

O teste: se o dev responder "não vou mexer nisso", você seguraria o merge? Se não, não é achado — não vira ❌ nem ⚠️, não vira comentário, não entra no relatório. Não é achado:
- caso de borda improvável, robustez que "seria bom ter", exatidão de comportamento auxiliar (desfazer, log, histórico) que continua funcionando;
- pedido de processo: anexar script ou SQL, registrar data, documentar, provar que rodou, escrever teste;
- preferência de como resolver, quando o jeito do dev resolve;
- o que já era assim antes do PR e o ticket não pede para mudar (confira na base: `git log` do arquivo, `git show <merge-base>:<arquivo>`). Exceção: código antigo que o PR passa a chamar de um lugar novo é do PR naquele uso (ex.: consulta sem filtro de tenant, abaixo).

Na dúvida entre achado e preciosismo, é preciosismo.

### Padrões comuns

Leia **`PADROES.md`** (ao lado deste arquivo) antes de agir. Dois têm peso aqui:

**Procedência.** Achado só com `arquivo:linha` e cenário concreto, lidos no código. Dúvida vira "(a confirmar: o que faltou olhar)".

**Escrita fora do repositório.** Invocar esta skill sobre um PR é o pedido para comentar, pedir mudança ou aprovar **aquele** PR. Não se estende a outro PR, nem a ticket do tracker, nem a merge — merge e decline nunca.

### Contexto do projeto

Se existir `~/.claude/revisar-pr-bitbucket/contexto/<slug-do-repo>.md`, leia antes de revisar: diz onde os bugs se escondem naquele sistema e que regras de domínio **não** são achado. Se ele listar armadilhas de ambiente (o que passa no teste e falha fora do localhost ou no banco real), rode no diff a busca de cada uma e aplique o que ela manda. Formato e motivo em `references/contexto-de-projeto.md`. Sem arquivo, siga só o método abaixo.

## Pré-requisitos

- Credencial do Bitbucket no ambiente, uma das duas: `BITBUCKET_ACCESS_TOKEN` (access token do repositório; age como um usuário-bot com o nome do token e, se definido, é o que vale) ou `BITBUCKET_EMAIL` + `BITBUCKET_API_TOKEN` (API token do Atlassian; age como o dono). Se o shell da sessão não os carregou, `source ~/.zshrc` (ou o arquivo onde o dev os pôs) no mesmo comando.
- A porta do tracker da esteira (`esteira_comum`, em `$ESTEIRA_COMUM` ou `~/esteira/comum`) para ler tickets: ela decide pelo prefixo se o ticket está no YouTrack ou no Engage e carrega as credenciais sozinha. Sem ela, `youtrack.py` para com a mensagem de onde procurou; revise pelo título, branch e descrição do PR e diga que o ticket não foi lido.
- Clone local do repo do PR, para ler o diff. Os scripts descobrem `workspace/slug` pelo `git remote` do diretório atual; fora dele, `--repo workspace/slug`.

Sem token do Bitbucket: peça para o dev criar em https://id.atlassian.com/manage-profile/security/api-tokens → "Create API token with scopes" → app Bitbucket → `read:pullrequest:bitbucket` + `write:pullrequest:bitbucket` (nada de admin, delete ou write:repository), validade curta, e pôr as duas variáveis no arquivo de perfil do shell pelo editor — nunca colar o token no chat. Não procure credencial em keychain ou arquivos.

## Passo 1 — Montar a lista

Entrada: link/filtro do YouTrack ou do Engage, link da lista de PRs do Bitbucket, ids de ticket, número/link de PR ou branch.

```bash
S=<diretório desta skill>/scripts
OUT=<scratchpad>/revisar-pr-bitbucket
python3 $S/youtrack.py --ids <ID> ... --out $OUT/issues   # ou --url '<link do tracker>' / --query
cd <clone do repo> && git fetch origin --prune -q
python3 $S/bitbucket.py list --dest <branch> [--author <nome>]   # PRs abertos (entrada = lista do Bitbucket)
python3 $S/bitbucket.py find <branch> ...      # PR aberto de cada branch
python3 $S/bitbucket.py info <pr> ...          # estado, origem -> destino, autor, REVISAR/PULAR
python3 $S/bitbucket.py describe <pr>          # descrição do PR
python3 $S/bitbucket.py comments <pr>          # comentários do PR (o dev pode já ter respondido ali)
```

Link da lista de PRs do Bitbucket: leia destino (`at=`) e autor do link e use `list`. O ticket de cada PR sai do nome da branch, do título ou da descrição.

**Lista só tem PR aberto, fora de draft e sem revisão ativa.** Quando a entrada é uma lista (filtro/link do tracker, lista de PRs do Bitbucket, vários tickets ou branches), a lista pode estar errada — filtro velho, link copiado da aba de mergeados. `list`, `find` e `info` marcam cada PR como `REVISAR` ou `PULAR: <motivo>` (MERGED, DECLINED, `draft`, `changes_requested (X)`, `approved (Y)`); só os `REVISAR` seguem. Revisão anterior ao último commit do PR, ou a um comentário de quem não é o revisor, não conta como ativa: o PR volta como `REVISAR: commit novo depois de <revisão>` (ou `comentário novo`) e é re-revisado (ver "Re-revisão" no Passo 2). Não monte a lista com chamada própria à API: com `q`, o parâmetro `state` solto é ignorado e PR mergeado volta como aberto. PR pulado não é revisado, comentado nem remarcado — e `comment`/`request-changes`/`approve` recusam esse PR mesmo que ele escape. Vai para o fim do relatório como "pulado (mergeado / draft / request changes de X / aprovado por Y)"; se a maioria da lista cair fora, diga que a lista parece errada. PR pedido sozinho pelo número, link ou branch é revisado mesmo fechado ou já revisado — o pedido é explícito: avise o estado dele e use `--isolado` na escrita.

Para cada ticket, ache o código:
- Branch do PR → `git diff $(git merge-base origin/<destino> origin/<branch>) origin/<branch>`, com o destino real do PR.
- O projeto WEB do Engage agora é NEC, com a mesma numeração: `WEB-123` e `NEC-123` são o mesmo ticket. Branch, PR e commit antigos continuam `WEB-`; procure pelas duas siglas.
- Sem branch: o commit citado no ticket (`git log --all --grep=<ID>`; em ticket NEC, também `--grep=WEB-<número>`), neste e nos outros repos do projeto. Commit já dentro da branch de destino = **sem PR**: revise com `git show` e avise.
- Branches empilhadas (`git merge-base --is-ancestor origin/A origin/B`): revise cada uma pelo incremento (`git diff origin/A origin/B`) e registre a ordem de merge.
- PR de branch agregadora (`qa`, `release`…): tire os tickets das mensagens de commit, baixe com `youtrack.py --ids` e revise commit a commit, conferindo o estado final na branch. Um comentário só no PR, com uma linha por ticket.
- PR sem ticket: a pergunta 1 vira "faz o que a descrição do PR promete?".

Diga em uma linha quantos tickets, quantos com PR, quantos pulados (fechados, em draft ou com revisão ativa), quais sem PR ou empilhados.

## Passo 2 — Revisar

Nunca faça checkout, commit ou push: só `git show`, `git diff`, `git grep`, `git show origin/<branch>:<arquivo>`.

Poucos PRs pequenos (até ~4): revise direto. Mais que isso, ou um PR grande: subagentes em paralelo, 3–5 tickets (ou um recorte do PR) por agente, agrupados por tema — permissão, validação de API, webhook/integração, job/migration —, empilhadas no mesmo agente. Cada agente recebe o bloco "Como revisar", o arquivo de contexto do projeto (se houver), os ids/branches/commits, o caminho dos JSON dos tickets e o foco do grupo ("gate de permissão: ache outras portas para a mesma ação").

### Às cegas primeiro, a descrição depois
Quem lê a explicação do autor antes do código tende a confirmar a tese dele em vez de testá-la. Por isso, em duas etapas:
1. **Julgue sem a descrição do PR.** Fontes: o ticket, o diff, o código e os comentários de pessoas no PR. As três perguntas, o veredito e as notas saem daqui. Não leia a descrição antes de ter esse juízo (ela vem no `describe`; deixe para a etapa 2).
2. **Depois, leia a descrição como alegação do autor a conferir.** Se ela explica uma escolha que faz sentido e o PR de fato corrige o problema do ticket, segue. Se ela afirma o que o código não faz ("corrige X" e o diff não toca no caminho de X), isso é achado. A descrição não derruba um achado de pé da etapa 1; quem derruba é o código, ou a palavra do dev num comentário (ver "Re-revisão").

### Como revisar (vale para você e para os agentes)
- Leia o ticket inteiro (descrição, comentários de QA — "ampliação" — e o "como testar" do dev) e os comentários do PR. A descrição do PR fica para depois do juízo (seção acima).
- O fix bate com o erro real? Confira a causa declarada contra a stack, a mensagem e o schema (constraint, tipo de id, unique). Trocar `error` por `warn`, ou um catch que engole a exceção, esconde o sintoma, não corrige.
- O bug deixou dado quebrado no banco? Então o fix precisa corrigir o que já está gravado (script, migration, ou o dev dizer no PR ou no ticket que o reparo foi feito direto no banco), não só o que vier depois do deploy — senão o cliente do ticket continua com o erro. E quem lê esse dado (desfazer, histórico, relatório) precisa continuar funcionando depois da correção.
- Refaça o caminho de quem vai testar o ticket. Do "como reproduzir" (tela ou endpoint), liste as entradas que levam ao sintoma — a mesma tela costuma ter mais de uma (página cheia, painel lateral, edição rápida, modal; cada uma pode chamar outra rota) — e as variantes de dado que o ticket ou a ação implicam (formato com e sem máscara, campo vazio, criar, editar e desativar, registro removido). Confira cada uma contra o diff. A que o PR não cobre e cai no mesmo sintoma é `parcial`.
- Siga o caminho de chamada do que mudou: quem mais chama? Há outra porta (outra versão da API, tela antiga, ação em massa, importação, integração, webhook, job) que chega na mesma gravação e continua com o bug ou passa a falhar?
- PR que acrescenta ou muda checagem de permissão ou atribuição: a checagem certa sobre o usuário errado não protege nada, e a mesma ação costuma ter outra porta com regra própria. Antes de dar a permissão por certa, traga as duas provas:
  - (a) para cada chamador previsto da rota (sessão da tela, token de API, chamada interna de outro serviço, OAuth…), o ponto que define o usuário, com `arquivo:linha`, e qual usuário chega ao código;
  - (b) a mesma ação na porta irmã (a outra versão da API, a tela), com a regra de lá e `arquivo:linha`, dizendo se é igual ou diferente e por quê. Aqui a porta irmã é o critério da própria regra, não "fora do escopo": diferente sem razão no ticket é achado `seguranca`.
  Faltando uma das duas, é ⚠️ `seguranca` com o que faltou olhar em "(a confirmar: …)".
- Mudança de status HTTP ou de campo de resposta: quem consome (front, SDK, mobile, API pública)? Leia o arquivo que consome, inclusive em outro repositório, antes de dizer que "na tela não afeta".
- **PR só de tela** (nenhuma mudança fora de JS, HTML, CSS ou texto): nenhum teste automático vai provar o caminho, então a prova é sua. Liste cada função entre o ponto de entrada (init, clique, rota) e a chamada que o ticket precisa que aconteça, na ordem em que rodam. Para cada dado que vem do servidor nesse caminho, diga o que acontece com nulo, campo ausente e lista vazia (`.includes`, `.length`, acesso a propriedade). Uma exceção antes da chamada, engolida por um `.catch`, é o mesmo bug do ticket. Sem essa lista, a nota de `ticket` não passa de 6.
- Correção ou ganho de desempenho que depende de índice, migration ou configuração de banco: leia a migration (portão de tamanho, "criar à mão", `CONCURRENTLY`). Se o índice ou a migration não roda sozinho no deploy, registre em `depende_de` (`{"repo": "ambiente", "ref": "<índice ou migration>", "o_que": "conferir que existe no ambiente de teste e em produção"}`).
- Catch que só loga + nova validação = dado perdido em silêncio (lead, importação, webhook).
- Nova consulta: tem paginação/limite? Roda por linha? Filtra tenant? Concatena valor da request? Segura transação aberta enquanto chama serviço externo?
- Consulta sobre dado que pertence a uma conta (configuração, histórico, cadastro) que o PR cria **ou passa a chamar de um lugar novo**, mesmo que ela seja anterior ao PR: mostre no `porque` de `seguranca` o filtro de tenant dela, com `arquivo:linha`. Se ela pega "o primeiro" (limite 1, ordenada por id) sem filtrar a conta, num banco com várias contas devolve a linha de outra: é achado `seguranca` e o veredito é ajuste.
- Campo novo mapeado no ORM entra no UPDATE de linha inteira dos fluxos antigos? (Um fluxo que regrava a entidade inteira desfaz o que outro gravou por SQL.)
- "Quebra" é contra o que o cliente usa hoje (produção, regra de produto), não contra um estado intermediário da branch de destino criado por outro PR ainda não liberado. Antes de chamar de regressão, confira se aquilo já funcionava (`git log` do arquivo).
- Teste que o PR altera: se ele afirmava exatamente o comportamento que o ticket manda mudar (o bug estava fixado no teste), trocar essa asserção pela do ticket é parte da correção, não `quebra_teste`. É achado o teste apagado, afrouxado ou ignorado, ou a asserção trocada sobre outro comportamento.

Achados mais graves (❌ e brecha de segurança): confira você no código antes de reportar, mesmo quando vieram de um agente.

### Re-revisão (`REVISAR: commit novo` / `comentário novo depois de <revisão>`)
O PR já foi revisado e depois recebeu commit, comentário de quem não é o revisor, ou os dois. Parta da revisão anterior (`comments`), não do zero:
- **Commit novo:** confira no código atual se cada achado anterior foi resolvido e revise o que os commits trouxeram com o mesmo método. Rebase ou merge do destino na branch muda o commit sem mudar o PR: compare o diff do PR antes de tratar como correção.
- **Comentário novo:** é o dev respondendo, muitas vezes contestando um achado. Leia o argumento e confira no código. Se ele tem razão, o achado cai. Se ele afirma algo que o código não mostra (produto respondeu, o dado foi corrigido direto no banco, a infra ajustou), vale a palavra dele: o achado cai, sem pedir prova. Se o achado se mantém, responda em cima do argumento dele — o que ele disse, por que não fecha, com `arquivo:linha` —, sem colar o achado de novo.

A re-revisão não sobe a régua: achado novo só no que o commit novo trouxe, e só se passar no teste de "O que é achado". Resposta do dev não abre pedido novo — nada de cobrar detalhe, evidência ou complemento do que ele respondeu.

O comentário da re-revisão traz só o que mudou; o que já está escrito no PR não é repetido:
- achado resolvido ou derrubado: não aparece;
- achado novo: formato normal do Passo 4;
- resposta a contestação: como acima;
- nada mudou nos achados (rebase, commit que não toca neles): uma linha — "Revisado de novo em `<hash curto>`: os achados acima continuam; aguardando correção."

Veredito pelo estado atual do PR, aplicado como em qualquer outro: sem achado de pé, aprova (substitui o request changes anterior do mesmo usuário); com achado de pé, comenta e marca request changes. Re-revisão que mantém achado **sempre** deixa comentário, nem que seja a linha acima: é ele que registra que o commit ou o comentário novo já foi visto — sem ele o PR volta como `REVISAR` na próxima listagem.

### Antes de fechar ❌ ou ⚠️: procure a explicação que falta
O que parece faltar pode já estar respondido ou estar em outro PR. Só para PR com ❌/⚠️ (não em todo PR):
1. Leia os comentários do PR (`comments`), se ainda não leu.
2. Rode `python3 $S/bitbucket.py related <pr> --grep <exceção ou termo-chave>`: devolve só os PRs abertos para o mesmo destino que tocam os mesmos arquivos ou citam o termo.
3. Achou candidato: leia o diff dele e teste o cenário do achado com os dois PRs somados.
   - **Fecha:** o achado vira dependência — "Sobe junto com #X; merge do #X primeiro." —, e o veredito cai (❌→⚠️, ou ✅ com a nota de dependência).
   - **Fecha em parte ou não fecha:** mantém o achado e diz o que falta mesmo com os dois.
   - **Não deu para confirmar no código:** só aí "confirmar se #X cobre isto". É a exceção.

## Passo 3 — Entregar no chat

Ordem: ❌ primeiro, depois ⚠️ agrupados (brecha que sobra, quebra, parcial), depois os ✅. Uma a três linhas por ticket. No fim: PRs pulados (mergeado, recusado, ou revisão ativa e quem marcou), tickets sem PR ou com commit direto, empilhadas (ordem de merge), conflitos esperados e dependências entre PRs (uma linha cada). Problema anterior ao PR, fora do escopo, só entra se for brecha de segurança ou quebra grave, como ℹ️ uma linha que não muda o veredito; o resto não é reportado.

Veredito:
- ❌ não resolve, ou brecha/quebra séria
- ⚠️ resolve, mas com ressalva que segura o merge: parcial (o erro do ticket continua por outro caminho), porta paralela aberta, quebra que alguém vai encontrar em uso normal, decisão de produto sobre comportamento que o PR introduz
- ✅ ok. O que não segura o merge não conta e não é comentado; dúvida de produto sobre comportamento que o PR só preserva também não conta
- **INCONCLUSIVO**: a revisão não fechou — diff inacessível, agente que falhou, trecho crítico não lido. Diga até onde chegou, o que falta e como obter. PR inconclusivo não é aprovado nem recebe request changes.

## Passo 4 — Comentários

Escreva `$OUT/comentarios.md`, uma seção por PR com ❌/⚠️, cabeçalho `## <ticket ou título curto> (#<pr>)`. PR ✅ não recebe comentário, salvo a nota de produto abaixo.

Cada achado:
```
❌|⚠️ **<problema em uma frase>.** <evidência: arquivo:linha e cenário concreto>. <sugestão de correção que não quebra a própria correção nem outro fluxo>.
```
Curto. Sem elogio, sem resumo do PR, sem estilo, sem observação que não segura o merge. Contradição no "como testar" → ℹ️ uma linha.

Decisão de produto depende de quem trouxe o comportamento em dúvida (`git log` do arquivo):
- **O PR introduz:** ⚠️ "Para produto confirmar: …", e o PR recebe request changes, salvo se a decisão já está registrada (abaixo).
- **O PR só preserva o que já existia e a pergunta está no ticket:** não bloqueia. ℹ️ uma linha, "Para produto confirmar (não bloqueia): …", e o PR segue ✅ — comentado e aprovado.

**Decisão registrada.** Quem decide é produto: o dono do produto, ou quem o ticket ou o ADR apontar como tendo decidido, inclusive "o usuário" da sessão que escreveu o PR. Conta como registrada a decisão com data, que diz o que foi escolhido, escrita no ticket, num comentário ou na descrição do PR, no corpo de um commit ou num ADR da branch (ex.: "Decisão do usuário em 2026-12-22 (NEC-31157): …"). Com ela, o comportamento decidido não é achado. Se outro texto do PR disser "a confirmar", vale o registro da decisão: ℹ️ uma linha apontando a contradição, sem bloquear. Continua ⚠️ quando ninguém decidiu: a pergunta segue sem resposta, ou o único apoio é a recomendação de um arquiteto ou agente ("recomendação", "sugestão", "proposta"), sem dizer que alguém escolheu. E também quando o PR vai além do que foi decidido: aí o achado é a parte que excede, não a decisão.

## Passo 5 — Aplicar no Bitbucket

Padrão, sem perguntar:
- **Precisa de ajuste** (❌ ou ⚠️) → posta o comentário e marca **Request changes**.
- **Não precisa** (✅) → marca **Aprovado**; com nota de produto, posta o comentário e aprova. Só aprova: nunca merge, nunca decline.

Se o dev disser "não comenta", "só avalia" ou "não aplica", pare no Passo 4: mostre o que comentaria, sem tocar no Bitbucket. Achado que ele derrubar na conversa sai do arquivo, e o PR é reclassificado antes de aplicar.

```bash
python3 $S/bitbucket.py comment $OUT/comentarios.md       # PRs com ajuste e ✅ com nota de produto
python3 $S/bitbucket.py request-changes <prs com ajuste>
python3 $S/bitbucket.py approve <prs ✅>
```
Releia o arquivo antes de postar (o dev pode ter editado). Confira a saída de cada chamada; ERRO em algum PR é dito com o número do PR que ficou sem ação.

Na esteira, com `REVISOR_TICKET_PROJETOS` e `REVISOR_TICKET_REWORK` no ambiente do script (nunca na sessão), o `request-changes` também leva ao ticket desses projetos citado na branch ou no título, pela porta e como bot, um comentário com o link e o último comentário do PR, apaga o aviso anterior do mesmo PR e põe o estado de retrabalho (salvo ticket resolvido). Recusa da porta (sem token do bot, sem papel, projeto espelhado, ticket fora do tracker) sai como `ticket X: PULADO <motivo>`, vai para `$REVISOR_DIR/pulados-engage.jsonl` e não segura o PR: a marca no Bitbucket já foi aplicada.

Entrega final: tabela ticket | PR (link) | veredito | ação aplicada (comentado + request changes / aprovado / nada / pulado: fechado ou revisão ativa).

### Registro do veredito
Só quando o pedido indicar um arquivo de registro. Uma linha JSON por PR revisado (pulado não entra), no fim da revisão, valha o modo que for:
```json
{"pr": 123, "commit": "<hash curto revisado>", "tickets": ["NEC-1234"], "veredito": "aprovado | ajuste | inconclusivo", "categorias": ["..."],
 "depende_de": [], "portas_abertas": [], "notas": {"seguranca": {"n": 10, "porque": "..."}, "risco": {"n": 7, "porque": "..."}, "ticket": {"n": 9, "porque": "..."}}}
```
`depende_de` (opcional): partes da correção do ticket que estão fora deste PR, em outro repositório ou em outro PR, sem as quais quem testar o ticket ainda vê o problema. Uma entrada por parte: `{"repo": "<repositório>", "ref": "<commit, branch ou PR, se o ticket ou o PR disser>", "o_que": "<uma linha>"}`. Só entra o que impede o teste do ticket: coisa opcional, limpeza de dado inofensivo ou melhoria futura não entra (cabe no texto do veredito), porque quem consome o registro pode segurar o ticket por dependência. Lista vazia ou ausente quando o PR fecha sozinho. Não é achado: o PR segue no veredito que tiver; quem consome o registro decide o que fazer com o ticket.

`portas_abertas` (opcional): furo de segurança (acesso, permissão, tenant, dado de outra conta) que a busca nas portas irmãs achou fora do caminho do ticket — o mesmo defeito que o PR corrigiu, numa porta que o ticket não cita (a outra versão da API, a outra integração). Uma entrada por porta: `{"onde": "<caminho desde a raiz do repositório:linha>", "metodo": "<nome do método ou função que tem a falha>", "o_que": "<o que falta conferir, uma linha>"}`, só com `onde` conferido no código. Não é achado e não muda veredito, nota nem comentário: quem consome o registro leva a porta até alguém que decide se vira ticket. Porta irmã no caminho do ticket continua sendo `parcial`.

A porta é o arquivo mais o método; a linha só ajuda a achar. `metodo` leva só o nome, sem classe nem parâmetros; falta só quando o trecho não está em método nenhum (configuração, SQL solto). Se o pedido indicar a lista de portas já registradas, procure o arquivo nela antes de registrar:
- **Mesma falha no mesmo arquivo e método:** não registre, ainda que a linha tenha mudado, a porta já tenha sido dispensada ou um PR aberto já a corrija. Registro sem `método` é antigo: a linha pode ter andado, então compare pela descrição e pelo método em que aquele trecho está hoje.
- **O mesmo defeito em outro método ou em outro arquivo** (outra versão da API, outra ação): é outra porta. Registre.
- **Outra falha num método que já tem porta**, na lista ou nesta revisão, ou na mesma linha de um registro sem método: registre com `"distinta_por": "<o que a separa, duas ou três palavras>"` (ex.: `escopo do token`). Sem esse campo ela conta como a mesma porta, e some se a outra tiver sido dispensada.
- **Na dúvida** se é a mesma falha, leia o método. Se continuar sem saber, registre com `distinta_por`: repetida incomoda, falha calada ninguém vê.

`tickets`: os ids dos tickets que o PR trata (lista vazia se não houver). `categorias`: uma por tipo de achado de pé (❌/⚠️), sem repetir; lista vazia se aprovado ou inconclusivo, salvo `investigacao`. Só destes valores:
- `investigacao`: PR de investigação aprovado (só log ou diagnóstico, primeira etapa; não fecha o ticket). Vai com veredito `aprovado`
- `nao_corrige_o_ticket`: o erro do ticket continua (não toca o ponto que falha, se apresenta como correção e só mexe em log ou mensagem, correção desfeita)
- `parcial`: corrige um caminho do ticket e deixa outro citado nele
- `efeito_colateral`: a correção quebra ou muda outro comportamento (dado perdido ou sobrescrito, fluxo vizinho, regressão)
- `quebra_teste`: teste que passava falha com o PR
- `seguranca`: brecha, permissão, tenant cruzado, dado de outra conta
- `desempenho_banco`: lock, consulta pesada, conexão ou timeout
- `conflito`: conflito com o destino
- `decisao_de_produto`: o PR introduz comportamento que produto precisa confirmar
- `outro`: achado que não cabe acima

`notas`: de 0 a 10 em cada eixo, com o porquê em uma linha. Registram o juízo que você já fez; não o mudam, e não vão para o comentário.
- `seguranca`: pergunta 3 (brecha). 10 = nada a apontar.
- `risco`: pergunta 2 (quebra, inclusive banco). 10 = nada a apontar.
- `ticket`: pergunta 1 (resolve) — o quanto o diff corrige o problema do ticket em todos os caminhos. PR de investigação: o quanto o log serve para achar a causa.

Régua: 10 = nada a apontar; 7–9 = ressalva que não segura o merge; 5–6 = ⚠️ daquele eixo; abaixo de 5 = ❌ daquele eixo. Nota abaixo de 7 tem achado correspondente; achado de pé tem nota abaixo de 7 no seu eixo. Inconclusivo: `notas` vazio.

Ressalva que você não conferiu não é 7–9. "A conferir no ambiente", "o teste não roda contra o banco", "não vi se X chama isto" é dúvida sobre o eixo, não ressalva menor: confira no código. Se a dúvida cai, a nota sobe; se fica de pé e o cenário é de uso normal, é ⚠️ do eixo (nota 5–6) com "(a confirmar: o que faltou olhar)". Dependência de outro repositório não é dúvida: vai em `depende_de` e não baixa a nota.

Por isso, todo `porque` de nota 7–9 que traz ressalva ("fora do escopo", "assume", "não afeta", "falta validar", "deve") termina com a prova: `conferido em <arquivo:linha>` ou `não conferido`. Com `não conferido`, a nota é 6 ou menos e o achado vai junto. Duas ressalvas pedem uma busca antes da prova:
- **"Fora do escopo" ou "outra porta não afeta":** procure com `git grep` a mesma gravação ou chamada que o PR corrigiu nos caminhos irmãos (as outras integrações do mesmo tipo, a outra versão da API, a ação em massa) e liste o que achou no `porque`. Porta irmã com o mesmo defeito, no caminho do ticket, é `parcial`; fora do caminho do ticket, se o defeito é de segurança, vai em `portas_abertas` (salvo a que já está registrada).
- **"Assume que X é a causa":** confira X contra o sintoma do ticket (stack, log, dado). Se não fecha, a nota de `ticket` não passa de 6.
- **"Variante X coberta", "sempre chama", "o estado fica limpo", "some até navegar":** copie no `porque`, entre aspas, a linha literal que decide isso, não só o `arquivo:linha`. Numa chamada, é a condição que a guarda em cada variante (o `if` inteiro, com todos os `&&`). Num estado que "some" ou "fica limpo", é a escrita que limpa **e** a que persiste (storage, banco, cache), no caminho em que a variante passa. Leia a condição contra cada variante que você afirma. Se a linha não existe, ou tem uma condição que exclui a variante, a variante não está coberta: a nota daquele eixo fica em 6 ou menos, com o achado `parcial`, e o veredito é ajuste.

PR de permissão sem as duas provas do item "PR que acrescenta ou muda checagem de permissão" (Como revisar): `seguranca` 6 ou menos.

PR que guarda o estado anterior de um objeto (para histórico, auditoria, comparação ou evento): a cópia do "antes" só vale se nada escreveu no objeto antes dela. Para cada rota que chega ao código (tela, versão da API, importação, job), mostre no `porque` de `ticket`, na ordem em que rodam, cada linha entre a entrada da rota e a cópia do "antes" que escreve no mesmo objeto, com `arquivo:linha` — inclusive mapeador, conversor ou serviço anterior ao trecho do PR, que costuma carregar o objeto e já aplicar o que veio na requisição. Não basta a linha que decide nem a porta percorrida: é a ordem das escritas no caminho inteiro.
- Escrita no objeto antes da cópia: o "antes" sai igual ao "depois". É achado (`nao_corrige_o_ticket` se acontece em toda rota do ticket, `parcial` se em parte delas), `ticket` 6 ou menos e o veredito é ajuste.
- Rota que chega ao código e não foi percorrida até a cópia: ⚠️ com "(a confirmar: a rota, da entrada até a cópia)", `ticket` 6 ou menos e o veredito é ajuste.

O registro é estatística da esteira, não muda o veredito nem o comentário.

## Calibração

Só quando o pedido disser **calibração**. É a medida da régua: PRs já decididos revisados de novo, cada um no commit e na base indicados, para comparar com o veredito certo. Revise como sempre (às cegas primeiro), com três diferenças: o diff é o que o pedido indica, não o de `origin/<branch>`; o estado atual do PR e tudo o que veio depois da data do commit (comentários, revisões, QA, histórico do ticket) ficam de fora, porque dariam a resposta; e você para no Passo 4, só gravando o registro do veredito.

## Com corretor (modo triagem e modo portão)

Só quando o pedido disser **modo triagem** ou **modo portão**. Há um agente corretor (skill `corrigir-pr`) entre a revisão e o dev: o dev só recebe pedido de mudança depois que o corretor tentou corrigir ou contestou o achado. Quem conduz as voltas, publica a mudança e escreve no Bitbucket é quem chamou; você só revisa.

### Modo triagem
Revise como sempre (Passos 1 a 4). Muda o Passo 5:
- **✅** → aprova como sempre (com nota de produto: comenta e aprova). Se o pedido disser que quem aprova é o validador, não toque no Bitbucket: grave o `aprovado.md` indicado, com o que o PR corrige. PR de investigação: comece o texto com "Etapa de investigação: o ticket segue aberto." e diga o que o log vai mostrar.
- **❌ ou ⚠️** → **não toque no Bitbucket**: nem comentário, nem request changes. Escreva os achados do PR em `<pasta indicada>/<número do PR>/achados.md`, um arquivo por PR, no formato do Passo 4 (cabeçalho `## <ticket ou título curto> (#<pr>)`).
- **INCONCLUSIVO** → nada, como sempre.

O `achados.md` é tudo o que o corretor vai ler, então:
- traz **todos** os achados de pé, mesmo numa re-revisão (o corretor não lê os comentários do PR);
- cada achado diz o comportamento esperado e de onde ele vem (trecho do ticket, regra, a porta ao lado que já faz certo) — é o que deixa o corretor corrigir sem decidir nada;
- se o dev contestou um achado e você o manteve, inclua o argumento dele e por que não fecha.

**Decisão que chega por comentário.** Numa re-revisão por comentário novo, o dev (ou produto, pela voz dele) pode estar trazendo a decisão que um achado esperava, sem commit. A decisão já foi tomada por quem podia: o achado volta para o corretor com ela como comportamento esperado. Escreva no `achados.md` o que foi decidido, quem decidiu e cite o comentário (autor e data), para o corretor aplicar sem decidir nada. Não devolva ao dev um pedido para ele mesmo implementar o que acabou de decidir.

**Pedido de ajuste por comentário.** Se o dev pede que o ajuste seja feito ("pode corrigir", "aplica a opção B"), vale quando está ligado a um achado ou a uma decisão pendente deste PR: trate como a decisão acima. Pedido que não tem achado nem pendência por trás (uma melhoria nova, outro escopo) não vai para o corretor e não vira achado: o comentário não é canal de pedido novo.

**Quando o achado não vai ao corretor.** O script de triagem manda direto ao dev, com comentário e request changes, o PR cujos achados são todos `nao_corrige_o_ticket` ou `decisao_de_produto`: sem causa confirmada ou sem decisão, o corretor não tem o que mudar. Achado que só pede para seguir a leitura do QA sobre um critério ambíguo, quando o código segue uma regra geral do sistema (configuração global, padrão de resposta da API), é `decisao_de_produto`: cite a regra geral no achado. Achado que traz a decisão já tomada (por comentário, acima, ou registrada no ticket, no PR, em commit ou em ADR, como no Passo 4) não é `decisao_de_produto`: registre a categoria da mudança que falta (`parcial`, `efeito_colateral`…). Se o pedido avisar que a última volta do corretor no PR terminou sem mudança, siga o que ele diz.

Na entrega final, a ação desses PRs é "enviado ao corretor" ou "direto ao dev".

### Modo portão
O diretório atual é uma cópia da branch do PR com a mudança do corretor **ainda sem commit** (`git status`, `git diff`; o diff do PR inteiro continua sendo contra o merge-base com o destino). Na pasta indicada estão o `achados.md` e a `resposta.md` do corretor. Não edite código e não toque no Bitbucket.

Confira achado por achado, pela resposta dele:
- **CORRIGIDO:** leia a mudança no código, não só a descrição. Resolve o achado em todos os caminhos? A mudança quebra algo ou abre brecha (método do Passo 2)?
- **Teste alterado pelo corretor:** só passa se o teste afirmava exatamente o comportamento que o ticket manda mudar e a asserção nova é a do ticket. Teste apagado, afrouxado ou ignorado, ou asserção trocada sobre outro comportamento, reprova: o que quebrou ali é efeito colateral da mudança.
- **DISCORDO:** confira a evidência no código. Procede: o achado cai. Não procede: responda em cima do argumento, com `arquivo:linha`.
- **Conflito com o destino resolvido pelo corretor** (o pedido diz quando o destino foi trazido e o merge parou em conflito): cada arquivo mantém o que o PR faz e o que entrou no destino? Lado descartado sem dizer por quê, ou marcador de conflito sobrando, reprova.
- **DECISÃO:** é mesmo uma escolha que ninguém fez? Se o ticket ou o código já respondem, diga onde; o achado volta para ele corrigir.

A mudança do corretor passa pela mesma régua de "O que é achado": não reprove por estilo, preferência ou preciosismo. Se ele diz que não conseguiu compilar ou testar, isso por si só não reprova; pese o risco da mudança.

Entregue na mesma pasta:

**`veredito.json`**
```json
{"estado": "aprovado | parcial | reprovado", "corrigido": ["uma linha por correção que você aceitou"], "nao_bloqueia": ["uma linha por pendência que não segura o merge"], "motivo": "uma frase"}
```
- **aprovado:** nenhum achado de pé, e o PR com a mudança local (se houver) passa nas três perguntas.
- **parcial:** a mudança local está boa e pode subir, e o que sobra depende de decisão de dev ou produto — o corretor não tem mais o que fazer.
- **reprovado:** há achado de pé ou problema na mudança, e o corretor ainda pode agir.

`nao_bloqueia` é o que vai avisado ao dev sem segurar o PR: pendência real que o corretor levantou ou que sobrou de um achado, não foi corrigida e não passa no teste de "O que é achado" (dado antigo que continua como estava, quando não é ele que mantém o erro do ticket; corrida que a mudança reduz mas não elimina, decisão que pode esperar). Uma linha cada, dizendo o que ficou e o que resolveria. Não é lugar de estilo nem de sugestão de melhoria; sem pendência assim, lista vazia. Também não é lugar do processo dos agentes: o que o corretor rodou ou deixou de rodar (lint, suíte, comando de verificação), quantas voltas houve, o que você conferiu. Isso não diz nada ao dev — a suíte completa é rodada à parte, por quem publica. Só entra o que é sobre o código ou o comportamento do sistema.

**`achados.md`**, regravado:
- aprovado: vazio (só o cabeçalho);
- parcial: só o que sobra, escrito para o dev — o que já foi corrigido não entra; para cada pendência, o que foi tentado, por que parou, que decisão falta e de quem;
- reprovado: os achados de pé e o que está errado na tentativa, para a próxima volta do corretor.

Na **última volta** (o pedido diz) não há próxima: se não for aprovado nem parcial, o `achados.md` é o texto final para o dev — o que se sabe, já discutido com o corretor, sem contar a história das voltas.
