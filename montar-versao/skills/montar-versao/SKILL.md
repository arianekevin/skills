---
name: montar-versao
model: opus
description: Prepara e monta versão do nectarcrm (insider toda segunda e quarta; app só na segunda) — começa sempre vendo se a próxima versão já está no Engage (então tagueia com esse número) ou não (então prepara); o preparo da próxima versão de bugfix (bump do pom na alpha, versão no campo Versão do Engage e nos tickets com commit na alpha, e ticket de versão para o Hugo), a versão principal (tag na alpha, vYY.T.NNN) ou hotfix (vYY.T.NNN.H), que parte da versão ou hotfix mais recente e leva só os commits escolhidos, não a alpha inteira. Dá push na tag (e na branch do hotfix; na principal, também no bump na alpha). Use quando pedirem "monta a versão pra insider", "prepara a próxima bugfix", "prepara a próxima versão", "abre a versão da semana", "monta a versão", "fecha a versão", "gera a tag", "monta um hotfix", "hotfix com o WEB-1234", "leva esse fix pra produção sem a alpha".
---

# Preparar e montar versão, e hotfix (nectarcrm)

Tudo entra na alpha primeiro. A versão principal é o commit de bump do pom em cima da
ponta da alpha, com a tag.
O hotfix é uma branch `hotfix/<versão>` que nasce da tag mais recente e recebe por
cherry-pick só os commits pedidos — que já precisam estar na alpha.

O trabalho mecânico é do script `scripts/montar.sh`, ao lado deste arquivo. Rode de
dentro do clone (ou `REPO=<clone>`). Não refaça à mão. Os padrões são do nectarcrm e
mudam por variável: `ALPHA` (origin/alpha), `POM` (br.com.colmeia.crm/pom.xml),
`ARTIFACT` (nectar-crm).

Leia **`PADROES.md`** (ao lado deste arquivo) antes de agir. Aqui pesa a escrita fora do
repositório: invocar esta skill é o pedido para dar push **na tag** (e na branch do
hotfix) que ela montar, e no commit de bump da principal na alpha — em mais nada.

```
montar.sh montar    [--plano]                          # decide: preparar ou principal
montar.sh preparar  [--plano]                          # próxima principal: bump + Engage
montar.sh principal [--plano]                          # sempre da ponta da origin/alpha
montar.sh hotfix    [--plano] [--app | --base vYY.T.NNN] [--numero vYY.T.NNN.H] <commit>...
montar.sh servico   [--plano] <tag-do-crm>             # no clone do serviço
```

## Qual modo: sempre comece por `montar`

"Monta a versão", "prepara a versão", "fecha a versão": a pessoa chama tudo de montar.
Quem decide o modo é o estado, não a frase. Para versão principal (não hotfix), comece
sempre por `montar.sh montar --plano`:

1. Acha a última principal `vYY.T.NNN` na alpha (as tags de hotfix ficam fora dela).
2. Procura no campo Versão do WEB, no Engage, um valor `vYY.T.NNN` mais novo que essa tag (os
   `vue…` não contam).
   - **Existe** → a versão já foi preparada: `principal`, com **esse** número.
   - **Não existe** → `preparar` a próxima.
   - Mais de um valor novo → erro; resolva com quem acionou.

Mostre a decisão e o plano. `preparar` e `principal` continuam chamáveis direto: o preparo
roda mais de uma vez (A CONFIRMAR, `OUTROS=…`), e essas rodadas voltam a `preparar`. Não
passe por `montar` de novo, porque o valor já existe e ele iria taguear.

## Dias de subida: segunda e quarta

A versão vai para o insider toda segunda e toda quarta. O dia sai da data em que se pede:

| Pedido em | Subida | Sobe |
|---|---|---|
| sexta, sábado, domingo, segunda | segunda | insider + app |
| terça, quarta | quarta | só insider |
| quinta | segunda seguinte | insider + app |

- Na segunda, o app recebe a tag mais recente com o hotfix mais novo, ou seja, o que está
  no insider (a de quarta, ou a da segunda anterior).
- Na subida de quarta, o ticket de versão sai **sem a seção App** e a master **não** é
  promovida: o app continua onde estava.
- O dia da subida é o do título do ticket de versão ("Versão - DD/MM") quando ele já
  existe, para o preparo e a montagem concordarem. Sem ticket, vale a data de hoje.

## Numeração

- Principal: `vYY.T.NNN` — YY ano, T trimestre do **dia da subida** (1–4), NNN sequência
  de 3 dígitos no trimestre, recomeça em 001. É o que as tags v26.1–v26.4 seguem. Pedido em
  quinta, 31/12, sobe na segunda, 04/01: `v27.1.001`.
- Versão já preparada no Engage: o número é o dela, não o da data. Preparada em 28/12
  como `v26.4.015` e tagueada em 05/01, ela sai `v26.4.015`.
- Hotfix: `vYY.T.NNN.H` — H sequência sobre aquela principal, própria de cada repo; hotfix
  de vários repos no mesmo dia leva a mesma tag em todos (ver Serviço que sobe junto).
- O script calcula; nunca escolha número à mão.
- Serviço que sobe junto (sparknectarbi etc.): a tag é **sempre a do CRM**, mesmo que a
  sequência do serviço pule números. Nunca calcule número próprio para o serviço. A exceção é o
  serviço com `tag=` no `projetos.conf` (nectar-ai): o script dá o próximo número dele.

## Preparar a próxima versão de bugfix

A versão sobe na segunda ou na quarta (ver Dias de subida). O preparo deixa tudo pronto antes. Invocar
este modo é o pedido para o push do bump na alpha e para escrever no Engage: valor novo no
campo Versão, o campo Versão dos tickets e o ticket de versão.

1. `montar.sh preparar --plano` e mostre o que ele imprime:
   - número da próxima principal;
   - bump do pom;
   - mapa do que entra e do que fica fora, agrupado por motivo (ver Mapa);
   - tickets que entram, com o motivo de cada um: commit e em qual projeto;
   - serviços que entram;
   - descrição do ticket de versão.
2. **Resolva o que vier `A CONFIRMAR` perguntando a quem acionou a skill** (escolha para
   marcar). Na dúvida, pergunte, não decida:
   - Projeto com ticket que entra (ou commit da versão) e que não está em `~/.claude/montar-versao/projetos.conf`:
     pergunte se ele sobe na versão de bugfix de segunda. Registre a resposta no arquivo
     (`<slug> entra <rótulo>` ou `<slug> fora`) e rode o plano de novo.
   - Ticket que já tem versão de outra linha no campo: trocar apaga a dela. `vue…` não
     conta como outra linha: troca sozinho. Aprovado não entra na pergunta: fica na versão que já
     tem (ver Quem nunca troca de versão). Se for trocar, use `TROCAR="IN-1 IN-2" montar.sh preparar`. Se ficar na outra
     linha, use `MANTER="IN-1 IN-2" montar.sh preparar`: o ticket sai desta versão e o
     campo não muda. Os dois podem ir juntos, cada ticket em um.
   - Ticket que não deve subir nesta versão (ex.: de projeto que fica fora): `SEM_TICKET="DEL-2594 ..." montar.sh preparar` tira da versão, sem gravar Versão nem pedir o valor no projeto dele; o mapa mostra `fora a pedido`.
3. `montar.sh preparar` faz, nesta ordem:
   - commit `chore: bump versao para <versão>` no pom, sobre a ponta da alpha, e push
     (só fast-forward);
   - cria o valor `<versão>` no campo Versão do WEB, do PID e de cada projeto com ticket que
     entra (projetos podem dividir as opções; valor que já existe segue). Criar valor exige
     admin do projeto: sem admin, o script sai com 5 dizendo em quais projetos falta e não
     grava nenhum ticket. Peça a um admin do projeto que crie o valor e rode de novo;
   - põe a versão nos tickets que entram (ticket que já está nela não é tocado);
   - cria no PID o ticket "Versão - DD/MM" (DD/MM = o dia da subida, ver Dias de subida; na quarta, sem a seção App), tipo tarefa,
     Responsável Hugo Freitas, Projeto "Release e CI/CD", prioridade crítica e o campo
     Versão.

   Rodar de novo é seguro. Bump feito não se refaz, e ticket que já está na versão fica
   como está. O ticket de versão é atualizado, não duplicado.
4. **Outros ajustes.** Depois que nada está `A CONFIRMAR`, cubra o que sobe sem ticket na
   versão: só o que entrou sem tracking, os commits sem ticket próprio (do CRM e
   dos serviços que entram). Commit que mexe em ticket (WEB, IN, LAT, DEL, PRD...; ver Citado
   ou mexido) é testado pelo dele, mesmo fora desta versão. O que só menciona outro ticket no
   texto continua no material. Commit que já saiu em hotfix fica fora do material. Para cada área, o QA recebe o que pode ter sido
   impactado. Não é o detalhe do commit. Exemplo: um LAT mexeu no filtro da listagem de
   contatos, então o item é "Listagens de contatos".
   Os tickets de "Outros ajustes" saem no WEB com Responsável Claude Bot (pessoa do projeto
   `Claude_Bot`; muda com `PREPARAR_RESPONSAVEL_OUTROS`), não com quem rodou.
   1. Material: `REPO=<clone> python3 scripts/preparar.py --versao <versão>
      --outros-material [--manter ...] [--trocar ...] > material.json`. São os commits da
      versão, com assunto e arquivos, sem os que mexem em algum ticket.
   2. Mapeie os pontos a testar. Cada ponto entra numa seção só, a do CRM mais afetada
      (Contatos, Oportunidades, Tarefas, Configurações...). Vários commits podem virar um
      ponto.

      Cada ponto é uma ação curta que o QA executa, com o perfil quando ele importa:
      "Listar contatos", "Abrir modal de tarefa", "Visualizar oportunidade com usuário
      básico". Leia o corpo do commit para achar a ação.
      - Não escreva passo a passo.
      - Não escreva área genérica ("Tabelas: permissões").
      - Não escreva o que mudou ("passa a validar...").
   3. Monte os tickets:
      - seção com mais de 8 pontos fica num ticket só dela;
      - as menores se juntam, até 8 pontos por ticket;
      - junte seções próximas: Oportunidades com Qualificação, Tarefas com Compromissos.
      Organize os tickets de forma fluida.
   4. Escreva o agrupamento num JSON que dure até a build, em
      `~/.claude/montar-versao/outros-<versão>.json` (a montagem parte dele):
      ```json
      {"tickets": [{"secoes": [{"nome": "Oportunidades", "itens": [
          {"testar": "Mudar etapa pelo stepper e pela barra lateral", "commits": ["4a022a5909"]}]},
        {"nome": "Qualificação", "itens": [...]}]}]}
      ```
      Item que depende de algo fora do código (ex.: "exige MailCenter v26.3.009 ou mais novo") leva
      `"gente": "<o motivo>"`. Sem isso o ticket vai para teste sozinho, sem ninguém conferir.
   5. Rode `OUTROS=<json> montar.sh preparar --plano` e mostre os tickets. Depois rode o
      mesmo comando sem `--plano`.

   O script recusa:
   - commit do material sem item;
   - sha que não é da versão;
   - seção repetida;
   - ticket que junta seções e passa de 8 itens (`OUTROS_LIMITE`).

   Cada ticket nasce no WEB, tipo bug, prioridade baixa, com Ambiente
   de Teste Alpha e o campo Versão. O título é "Outros ajustes - <seções>". Rodar de novo atualiza o ticket de mesmo
   título. Se o agrupamento mudou, o ticket com título que não existe mais sai como
   `SOBROU`: leve isso a quem acionou.

   **Estado: "Apto para teste" só com a build no ar.** Os tickets levam tudo que está no ramo, mas
   cada um só vai para "Apto para teste" se o ambiente de teste já tem **todos** os commits dos itens
   dele. Faltando um, ele fica em "Commit feito" e o plano diz qual (repo, sha, assunto). Se um
   ticket em "Apto para teste" ganha item fora da build, volta. Em qualquer outro estado (Em teste,
   Aprovado, Reprovado...) o script não mexe.

   **Quem só espera a build não precisa de aviso.** O script grava no fim da descrição a linha
   `Commits: <repo> <sha> ...`, e o organizador da esteira (a cada 5 min) passa o ticket de "Commit
   feito" para "Apto para teste" quando todos estão no ar. Não edite essa linha à mão, não avise a
   Ariane e não deixe nada esperando a build. Ele tem o mesmo mapa de builds de `scripts/ambiente.py`:
   mudou aqui, mude lá (`AMBIENTE_DE_TESTE`, em `~/organizador/organizador.py` na máquina da esteira).

   **Quem precisa de gente: avise a Ariane.** É o ticket com item `"gente"` ou com commit de repo que
   o organizador não confere (sem build de teste: nectar-auth, mailcenter, leads-polling; ou com
   `build=` próprio no `projetos.conf`). Ele sai com `Liberação manual: <motivo>` na descrição, e o
   organizador não mexe nele. O script comenta uma vez por motivo, mencionando `@ariane.casas`
   (`PREPARAR_AVISAR` troca), e termina com o bloco `Avisar Ariane`. Depois da gravação, mande a ela
   uma PushNotification com os tickets, o motivo e o que falta na build. Ela confere e passa o ticket
   para "Apto para teste" no Engage; rodar de novo com o mesmo motivo não o tira de lá.

**Sobra da versão anterior.** Ticket em aberto com a versão principal anterior no campo
(`vYY.T.NNN` ou `vueYY.T.NNN`) só recebe a nova se tem commit no ramo de teste ainda fora da
última tag de versão, hotfix incluído, num projeto que sobe na versão. Sem isso ele fica na anterior, com o campo
intocado, em qualquer estado: código que já saiu na tag, só PR aberto, commit só em projeto `fora`,
só o link de um projeto sem clone no texto, ou nenhum código. O mapa mostra cada um em `Fica fora`.

**Código que já saiu em hotfix não conta como novo.** Vale para qualquer ticket, em qualquer estado,
com ou sem versão no campo, no CRM e nos serviços que recebem a tag dele. O script olha os hotfixes da
última principal do projeto em diante, dentro ou fora do ramo de teste, e compara commit a commit:
- o mesmo commit está na tag;
- um commit da tag diz `cherry picked from commit <sha>`;
- um commit da tag tem o mesmo assunto e a mesma data de autoria (cherry-pick sem `-x`, ou com conflito resolvido).

Se todos os commits do ticket já saíram, ele não entra e o campo não muda: o mapa mostra "código já
saiu em hotfix, sem commit novo", com a tag. Um commit do ticket fora dos hotfixes basta para entrar.
Merge conta como publicado quando tudo que ele trouxe já saiu. Commit refeito à mão no hotfix, com
outra data e sem o trailer, não é reconhecido e segue contando como novo.

Estados de validação: Commit feito, Apto para teste, Em teste, Reprovado e Aguardando resposta.
Ticket nesses estados com código publicado em tag mais antiga **não** muda de versão: só aparece
no mapa.

**Quem nunca troca de versão.** Só ticket em aberto se move, e só das duas principais anteriores.
Mesmo com commit novo, e mesmo com `TROCAR`, ficam na versão que já têm no campo:
- Aprovado, Finalizado, Cancelado, Duplicado e Done, em qualquer linha (`vue…` inclusive);
- ticket com versão de mais de duas principais atrás: na v26.4.020, da v26.4.017 para trás. Hotfix
  e `vue…` contam como a principal deles, e a conta segue as tags do CRM na virada do trimestre.

A regra é sobre mover: Aprovado **sem** versão no campo, com trabalho no código, entra na nova.

**Citado ou mexido.** Só entra na versão, e só ganha o campo Versão, o ticket em que houve trabalho.
Conta como trabalho a chave:
- no assunto do commit;
- no título ou na branch do PR ou do merge;
- no começo de uma linha do corpo, como item de entrega: `- DEL-3080: texto`, com ou sem marcador,
  uma ou mais chaves antes dos dois-pontos (`DEL-2075, DEL-2076: texto`);
- no escopo de um commit listado no corpo de um squash: `- fix(DEL-2653): texto`;
- sozinha num parágrafo do corpo (`DEL-2257 DEL-2258`).

Menção no meio do texto ("a regra veio do WEB-31302") não conta, nem linha quebrada que por acaso
começa pela chave. Ticket só citado fica fora, com o campo intocado, e o mapa mostra "só citado", o
repo e o commit. Confira essa linha: entrega escrita só como "Resolve também o WEB-1" cai nela.

A sobra com commit novo troca a versão anterior pela nova sem A CONFIRMAR, mesmo a da linha
`vue…`. O plano mostra o commit e "sobra da … (estado)".

**Novo sem dono vai para o Claude Bot.** Ticket do WEB que entra na versão em estado Novo, sem
responsável, que não é Task e não tem as tags "Backlog" nem "Aguardando produto", recebe o
Claude Bot como responsável no mesmo passo da troca de versão. Sem isso o agente de bugfix
nunca o pega: a fila de novos dele só aceita ticket sem Versão. O Novo que fica na versão anterior
por não ter commit não passa por aqui: segue sem responsável. Quem já tem responsável não é
tocado, nem o Novo que não é sobra e entrou pelo commit: ele já tem código. O plano lista
os IDs ("Vão para o Claude Bot").
Ticket PID nunca troca de versão: cada versão tem o seu, criado para ela, mesmo aberto.

**Quais tickets entram.** Tudo que está no ramo de teste na hora, com o merge feito e ainda sem
tag, de todo projeto do Engage que tem o campo Versão, menos o PID (hoje WEB, CX e DEL; o script
descobre a lista no Engage, e `PREPARAR_PROJETOS="WEB CX"` a substitui). Vale qualquer estado não
encerrado, inclusive Reprovado e Commit feito, com commit no ramo de teste que a última versão do
projeto não tem. Encerrado (Finalizado, Cancelado, Duplicado ou Done) não entra.
**Ticket que só tem PR aberto não entra**, nem no preparo nem na montagem: não ganha a versão nem
responsável, não põe serviço na versão e sai no mapa como pendente, com o número do PR. Mergeou
antes da montagem, a montagem o põe na versão. Vale também para a sobra da principal anterior.
Quem já está com a versão nova no campo continua nela.

O script acha os tickets pelas chaves mexidas nos commits e nos PRs, e busca por
estado os que estão em validação. O ramo de teste
é `alpha`; sem alpha, `development` ou `homolog` (ex.: for-whats); projeto que entra no `projetos.conf` e só tem `master` ou `main` usa esse (ex.: mailcenter). Os projetos vêm:
- dos clones locais do workspace (irmãos do nectarcrm);
- dos links do Bitbucket citados nos próprios tickets, já que o token não lista o workspace.

Projeto sem clone só é lido pelos PRs e pela citação no texto do ticket, e a citação sozinha só
vale para "Apto para teste".

**Mapa.** O preparo e a montagem, inclusive com `--plano`, imprimem `Mapa da <versão>`: os IDs
do que entra e do que fica fora, uma linha por motivo. Mostre-o inteiro a quem acionou: é nele que
se vê o que está ou não subindo. Ficam fora:
- só PR aberto, com o número do PR, agrupado pelo projeto;
- código já saiu em hotfix, sem commit novo, agrupado pela tag;
- em aberto na versão anterior, sem commit novo: fica nela, agrupado pela versão do campo;
- código já publicado em tag anterior e validação ainda pendente, agrupado pela tag;
- outra versão no campo, sem código achado;
- só citado no corpo de um commit, com o repo e o commit;
- versão de mais de duas atrás, agrupado pela versão do campo;
- aprovado, com a versão que já tem;
- com código, mas encerrado;
- projeto sem o campo Versão (FI, FIEG, LAT), com o ID;
- ticket não encontrado no Engage (todo IN cai aqui: o Engage não tem o projeto);
- PID; projeto fora do `PREPARAR_PROJETOS`; só em projeto `fora`; mantido em outra linha; `SEM_TICKET`.

Quem já tem a versão no campo sem código novo (ex.: Outros ajustes, sobra já trocada) aparece
entre os que entram, com esse motivo. No fim saem, só em número por projeto, os que estão em
estado de validação sem versão nem código achado. Commit
antigo que cita a chave de antes da mudança de projeto não é ligado ao ticket nessa conta.

**Ambiente de teste.** Logo abaixo do mapa sai, por repo da versão, a revisão que está no ambiente
(a da última build de deploy com sucesso do ramo de teste no TeamCity), quantos commits do ramo
faltam, o que a última build fez e os tickets da versão com commit ainda fora. É informação: não muda
estado nem campo desses tickets. `NÃO CONFERIDO` diz o motivo: TeamCity não respondeu, ou repo sem
build de deploy para teste (nectar-auth, mailcenter, leads-polling). `SEM_CONFERIR_AMBIENTE="slug ..."`
pula a conferência desses repos, e `=1` a de todos: só com o ok de quem acionou.

**Ticket que mudou de projeto.** O commit pode citar a chave antiga (WEB-31099 virou
DEL-2594). O Engage acha o ticket pela chave antiga, e o plano mostra a chave atual com
"citado como WEB-31099". Ele entra como os outros (qualquer estado não encerrado),
e o valor da versão é criado também no projeto novo. Projeto novo sem o campo Versão, ou
o PID: fica fora e sai no mapa.

O nectarcrm sempre entra. Os outros projetos seguem o `projetos.conf`:
- `ramo=<branch>` na linha do projeto: a versão do serviço sai desse ramo, não do de teste.
  O nectar-auth usa `ramo=master` (a alpha dele leva a rota do NDesk, que não vai para
  produção); na montagem, `ALPHA=origin/master montar.sh servico`.
- `build=<buildType>`: a build do TeamCity que publica o ramo de teste. Os repos conhecidos já têm a
  deles no script (`BUILDS_DE_TESTE` em `scripts/ambiente.py`); `build=nenhuma` tira. Para o CRM, a
  linha é `nectarcrm entra crm build=<buildType>`.
- `producao=<branch> tag=<prefixo>`, sempre juntos: serviço com numeração própria. Não recebe a tag
  do CRM (ver nectar-ai).
- `entra`: o ticket entra na versão, e o projeto ganha a linha `Imagem do serviço <rótulo>:
  <versão>` no ticket de versão. Na montagem, o projeto recebe a tag do CRM
  (`montar.sh servico`).
- `fora`: projeto que não sobe na segunda. O ticket só dele fica fora.

O Vue (nectar-reloaded) é serviço como os outros: tag do CRM na ponta da alpha, sem
branch de versão e sem prefixo `h`. No Engage, ticket do Vue vai no mesmo valor `vYY.T.NNN`
do CRM; valor `vue…` não se cria mais. Ticket que entra na versão com `vue…` no campo
troca para o `vYY.T.NNN` sem A CONFIRMAR, mesmo Aprovado: Vue e CRM saem sempre no
mesmo número.

**Serviço entra pelo commit, não só pelo ticket.** Clone com commit no ramo de teste que a
última principal dele não tem entra na versão mesmo sem ticket: a versão leva tudo que
foi commitado. O plano lista em "Candidatos a tag" todo serviço com ramo de teste e quantos
commits cada um traz. Projeto `fora` não entra; projeto fora do `projetos.conf` com commit
cai em `A CONFIRMAR`; `SEM_SERVICO="slug ..."` tira um candidato desta versão.

**Serviços na App.** A seção App do ticket de versão leva o crm e os serviços marcados com
`app` no `projetos.conf` (ex.: `sparknectarbi entra BI3 app`), cada um na tag mais recente
(com hotfix) da principal anterior, igual ao que está no insider. A linha é do script e é refeita
a cada rodada. Serviço que não sobe na App (ndesk, whatsapp-extension) fica sem a marca.

**Descrição do ticket de versão.** No preparo, a Insider sai com o crm e os serviços na
versão nova. A App sai com a imagem do crm que está no insider hoje: a principal anterior
com o hotfix mais recente já criado. A linha App do crm é sempre do script: toda rodada
(preparo, montagem ou só o Engage) a refaz com o hotfix mais novo, mesmo já preenchida.
A linha Insider do crm e a de cada serviço levam o hotfix mais novo da versão, depois que ela
foi montada; a do nectar-ai, a tag `ai-v` criada para ela. Serviço que não recebeu a tag da versão sai da Insider.
O Vue sai como `Imagem do serviço Vue`, igual aos outros. A linha antiga `Vue: ...` some
da seção em que o script escreve a imagem do Vue. As outras linhas preenchidas à mão nunca
são sobrescritas.

**Base de um serviço com a última versão fora do ramo.** O Vue montava versões em branches
próprias (`h26.4.012.4`), fora da alpha. Quando a última principal do serviço não está no ramo
de teste, a contagem parte dela, e o plano mostra `(vX fora de origin/alpha)` como informação.
Isso não é AVISO e não desmarca o serviço.

## Versão principal

1. `montar.sh principal --plano` e mostre: número, ponta da alpha, quantos commits
   desde a anterior e o mapa do que entra e do que fica fora.
2. `montar.sh principal` cria, num worktree temporário, o commit
   `chore: bump versao para <versão>` no pom sobre a ponta da alpha e a tag nele.
   Dá push na tag e no bump na alpha, juntos (ver Publicar). Se o preparo já fez o bump
   (o pom da ponta já está na versão), não há commit novo: a tag vai na ponta.
3. Em seguida, o script refaz a varredura do preparo no Engage com `--montagem`:
   - põe na versão os tickets que ganharam commit na alpha durante a semana;
   - refaz a linha App do ticket de versão com a versão que está no insider (a mais
     recente da principal anterior, com hotfix). Hotfix não mexe neste ticket: tem o PID dele (ver Hotfix).

   Se sair `A CONFIRMAR` (saída 5), a tag já subiu. Resolva como no preparo e rode só o Engage:
   `REPO=<clone> python3 scripts/preparar.py --versao <versão> --montagem`.
   `SEM_ENGAGE=1` pula esse passo.

   A semana pode ter trazido commits novos, e aí os Outros ajustes do preparo ficam
   desatualizados. Gere o material de novo com `--montagem` e refaça o agrupamento a partir
   do anterior. Depois rode o `--outros <json>` (ver Outros ajustes). O material da montagem vai até
   a tag.
4. Serviços: sempre, em toda principal. O `montar.sh principal` lista os serviços com commit
   desde a última versão (os "Candidatos a tag") e **para com saída 5 antes de criar qualquer
   coisa** até receber `SERVICOS="slug1 slug2"` (ou `SERVICOS=nenhum`). Leve a lista a quem
   acionou, como escolha múltipla (marcados por padrão os que têm commit e não têm AVISO),
   explicando cada AVISO em uma linha: tag desta versão que já existe. Rode de novo com os escolhidos: o script monta a principal e, em seguida, cria a tag
   do CRM em cada serviço escolhido (o nectar-ai recebe a dele, ver nectar-ai), dá push (a tag dispara a build) e promove o insider dele.
   Os que ficarem fora entram em `SEM_SERVICO` sozinhos, e a Insider do ticket de versão não os
   lista. `montar.sh principal --plano` mostra a lista sem exigir resposta. Nunca dê a
   montagem por fechada só com o ticket atualizado: serviço com commit sem tag não tem imagem.
   Falha ao montar um serviço aparece como ERRO e não derruba os outros.

## Serviço que sobe junto

Quando o pedido inclui um serviço (ex.: "gera a versão no crm e no sparknectarbi"):

1. Monte primeiro a principal do CRM: o `--plano` dela dá a tag.
2. No `--plano`, mostre a mesma tag para cada serviço:
   `REPO=<clone do serviço> montar.sh servico --plano <tag-do-crm>`.
3. Depois de montar o CRM, rode `montar.sh servico <tag-do-crm>` em cada serviço. A tag
   vai direto na ponta da alpha do serviço, **sem bump**: o bump é só do CRM.
4. Hotfix de serviço: `REPO=<clone do serviço> montar.sh hotfix ...` (o modo `servico`
   recusa hotfix). Sem bump de pom; a base é a tag da principal que o serviço já tem. O H
   segue a sequência do próprio repo. O do app vai na linha do app (`--app`), sem
   sufixo `-app`.
5. **Hotfix de mais de um repo no mesmo dia** (ex.: CRM e Vue): todos saem com a mesma tag,
   mesmo que um deles pule números. Rode `--plano` em cada repo, pegue o maior "Nova" e monte
   cada um com `--numero <essa tag>`. Ex.: CRM em `v26.4.013.3` e Vue em `v26.4.013.1` saem os
   dois `v26.4.013.4`. Hotfix de um repo só não olha os outros.

## nectar-ai (tag própria, master atualizada com a alpha)

A linha no `projetos.conf`: `nectar-ai entra nectar-ai producao=master tag=ai-v`. A `master` é
produção, a `alpha` é teste, e a tag `ai-vAAAA.T.SSS.NNN` **publica em produção** pelo TeamCity. A
tag do CRM não publica nada lá, então ele não a recebe.

- **Preparo.** Os tickets vêm de tudo que está na `alpha` ou na `master` e não está na última tag
  `ai-v`. Entram na versão e no mapa como os dos outros serviços. No ticket de versão, a linha
  `Imagem do serviço nectar-ai` sai `a definir`: o número só existe depois da tag.
- **Antes da tag, rode o `make eval`** no clone do nectar-ai (o CLAUDE.md dele exige) e leve o
  resultado a quem acionou. Só ponha o nectar-ai em `SERVICOS` depois do ok dela. Gasta cota de IA.
  Confira antes o `COPILOT_API_BASE` no `env-debug`: apontando para produção, o eval mede o que já
  está no ar, não o que vai subir (`scripts/eval/HANDOFF.md`). Diga contra qual ambiente rodou.
- **Montagem.** Aparece nos candidatos como os outros, e `montar.sh principal --plano` já mostra o
  plano dele. Escolhido em `SERVICOS`, o script, num worktree temporário:
  1. atualiza a `master` com a `alpha`: fast-forward se der; se a `master` andou, merge da `alpha`;
  2. faz o commit de bump do arquivo `VERSION` e a tag anotada com o próximo número, que cita a
     versão do CRM e os tickets;
  3. dá push da `master` e da tag juntas: sobem as duas ou nenhuma. Se a `master` andou no meio, o
     push é recusado; rode de novo.
- **Conflito (saída 3):** nada é criado, e o script lista os arquivos. A decisão é da pessoa: o
  conflito se resolve na `alpha`, pela esteira do repo, e depois se roda de novo.
- Sem commit desde a última `ai-v`, não há tag nova.
- Última `ai-v` fora da `master` → recusado: publicar tiraria do ar o que ela levou.
- A `alpha` não recebe o bump nem o que só a `master` tinha. Hotfix do nectar-ai não sai por aqui.
- À parte: `REPO=<clone do nectar-ai> montar.sh servico [--plano] <tag-do-crm>`.
- O script acha a imagem da versão pela tag `ai-v` que cita a versão do CRM na mensagem. Tag feita
  à mão (`make release`) precisa citá-la, ou a linha não aparece no ticket de versão.

## Talk (tag na development, depois PR para a main)

O talk é serviço como os outros: tag do CRM (ex.: `v26.4.015`), sem bump. Diferenças:

- O ramo de teste é `development` (a `main` é produção). Fica em `projetos.conf` como `talk entra Talk`.
- A tag `v26*` dispara a build de produção do TeamCity (`Talk_TalkApi_DeployTalkApiToProduction`). Tag no talk
  é deploy em produção: só crie quando quem acionou a skill escolheu o talk em `SERVICOS`.
- O `montar.sh servico` recusa tag no talk fora do dia da subida (segunda e quarta); `FORCAR=1` fura. Hotfix não tem a trava.
- Tags fora do padrão (`v26.4.8`, `v26.3.01`) contam como `v26.4.008` e `v26.3.001` ao escolher a base e o número; as tags não são renomeadas.
- A tag vai na ponta da `development` (`REPO=<clone do talk> montar.sh servico <tag-do-crm>`).
- Depois da tag, abra o PR `development` → `main` pela API do Bitbucket (`POST /repositories/gitcolmeia/talk/pullrequests`,
  título `Merge development into main`, descrição com a versão e os tickets que entram, `close_source_branch: false`)
  e devolva o link. A `main` recusa push direto (pre-receive); quem mergeia é quem acionou a skill. Não faça o merge.
- Sem commit na `development` desde a última versão, o talk não é candidato.
- Hotfix do talk segue a seção Hotfix, no clone do talk: `REPO=<clone do talk> ALPHA=origin/development montar.sh hotfix [--plano] [--base <tag>] <commit>...`.
  Os commits têm de estar na `development`. O número é o do CRM (`vYY.T.NNN.H`) e a tag `v26*` dispara produção só com
  os commits escolhidos sobre a base. Sem pom e sem promover insider/master. O commit já está na `development`, então o
  PR `development` → `main` continua valendo para a `main` alcançar. Tag do talk fora do padrão `vYY.T.NNN` (como
  `v26.4.8`) não conta como base: confira o "Base" do `--plano` e use `--base` se ele errar.

## Hotfix

1. **Resolver o que vai.** O pedido costuma vir em ticket (WEB-, IN-, LAT-, DEL-), PR
   ou SHA. Ticket → `git log origin/alpha --format='%h %cs %s' -i --grep='<ticket>'`
   (pegue todos os commits do ticket, não só o último). PR → os commits dele na alpha.
   **Correções feitas no PR depois de aberto também vão** — de revisor, corretor
   automático ou outro autor —, e elas podem não citar o ticket na mensagem. Confira no
   Bitbucket os commits e o `merge_commit` de cada PR mergeado: squash junta tudo num
   commit só; rebase deixa um commit por correção, e todos entram.
   Commit que não está na alpha não entra: é preciso passar pela esteira antes.
2. **Ambiente e base.** Se o pedido não diz para qual ambiente, pergunte antes de
   montar (uma pergunta, com opções): insider, app ou os dois. Insider = linha da
   principal mais recente; app = linha da principal em que a master está (`--app`); os
   dois = um hotfix em cada linha, com os mesmos commits. "Pro insider e app" já diz: são
   os dois, sem perguntar. Principal mais recente: a versão mais recente de todas
   (principal ou hotfix dela). Com subida na quarta, o app não é a principal anterior:
   com a 016 no insider e a 015 da segunda antes dela, o app ainda está na 014. Por isso
   a linha do app vem da master, que só anda na subida de segunda. `--base vYY.T.NNN`
   escolhe outra linha à mão.
3. `montar.sh hotfix --plano ...` e mostre base, número novo, o que aplica e o que
   pula (já está na base, por SHA ou por patch igual).
4. `montar.sh hotfix ...` cria, num worktree em `.claude/worktrees/hotfix/<versão>`,
   a branch, os cherry-picks (`-x`, na ordem da alpha) e a tag, e dá push na branch e
   na tag. O hotfix não mexe no pom. Nada muda no checkout principal.
   Em seguida, cria no Engage o ticket PID do hotfix ("Hotfix - DD/MM", tarefa, crítica, Hugo
   Freitas, Projeto "Release e CI/CD") com as imagens (App e Insider) e os tickets dos commits.
   O campo Versão leva a tag do hotfix só se esse valor já existe no PID; o script não cria
   valor de hotfix, e o ticket sai sem Versão (como os "Hotfix - DD/MM" que já existem). Hotfix de mais
   de um repo no mesmo dia (CRM e Vue) cai no mesmo ticket do dia. **Nunca altera o ticket de
   versão "Versão - DD/MM" nem outro ticket antigo, a não ser que a pessoa peça.** Todo
   pedido de hotfix tem o seu PID. `SEM_ENGAGE=1` pula esse passo. Para ver antes sem gravar:
   `python3 scripts/ticket_hotfix.py --plano <insider|app> "<imagem>" <tag> <tickets>...`.
5. **Conflito (saída 3):** o script desfaz tudo e lista os arquivos e os commits da
   alpha que mexem neles e a base não tem. Leve isso à pessoa: incluir a dependência
   ou desistir do commit é decisão dela. Não resolva conflito na mão sem ela escolher.
   Quando o conflito vem só de formatação (Prettier reformatou o arquivo inteiro), ofereça
   também reaplicar à mão só a mudança real sobre a base. Depois rode os testes da área e o
   build antes do push.
6. Depois, compile no worktree (`JAVA_HOME=$(/usr/libexec/java_home -v 23)
   ./mvnw -q -o compile` em `br.com.colmeia.crm`) e reporte o resultado.

## Publicar

O script dá push na tag (e, no hotfix, na branch `hotfix/<versão>`). Na principal, o
commit de bump vai **sempre junto** para a alpha, no mesmo push atômico da tag: sobem
os dois ou nenhum. Se a alpha andou nesse meio-tempo, o push é recusado e nada sobe;
rode de novo. "Sobe" no vocabulário do time é pôr num ambiente (beta etc.).

O push na alpha dispara a build; teste unitário vermelho barra o deploy dela. Se o
deploy não rodar, diga isso em vez de supor falha da skill. Nunca mergeie PR na alpha:
a skill só empurra o bump.

## Master e insider

**Antes de qualquer pedido de versão ou hotfix, confira a master.** A ponta da `origin/master`
tem de estar na principal em que o app roda hoje. Veja o que a master marca
(`git describe --tags --abbrev=0 origin/master`) e compare com o ticket de versão mais
recente e com o que a pessoa disse. Se o app subiu fora da segunda (ex.: hotfix pedido para
o app que levou o app para a principal seguinte), a master ficou para trás. Antes de montar,
rode `montar.sh master <principal>`: fast-forward só da master para essa principal, sem hotfix.
Na dúvida sobre onde o app está, pergunte. A base do `hotfix --app` sai da master, então
uma master atrasada monta o hotfix na linha errada.

No fim da principal e de cada `servico`, o script promove sozinho (`montar.sh promover
<tag>` faz o mesmo à parte; `SEM_PROMOVER=1` pula):
- **insider** vai para a tag nova;
- **master** vai para a principal anterior, sem hotfix (a mais recente `vYY.T.NNN` antes
  da nova que o projeto tem), **só na subida de segunda**. Na de quarta, ela fica: o app
  não muda, e a master marca a linha do app.

Só fast-forward, e branch que não existe no origin é pulada. Se não for fast-forward
(saída 6), a branch fica como está e o script lista os commits que sairiam: leve a
divergência à pessoa. Nunca force por conta própria, e antes de qualquer force salve o que
sairia numa branch de backup. Hotfix não promove.

## Erros comuns

- Tag ou branch já existe → alguém montou antes; `git fetch --tags` e releia.
- `HTTP 429` do Bitbucket ou do Engage → o script espera o `Retry-After` e tenta de novo (até 3 vezes). A lista de PRs abertos fica em cache 10 min em `$TMPDIR/montar-versao-bb`; `BB_CACHE_SEGUNDOS=0` desliga. Evite repetir `--plano` à toa: cada rodada varre os PRs de todos os projetos.
- `refname ... is ambiguous` → há branch com nome de tag; o script usa `refs/tags/`.
- Pedido de hotfix com commit que não está na alpha → recuse e explique.
- `HTTP 400 ... “vX” não existe em Versão.` → busca pela versão antes de o valor
  existir; o script já evita, então releia se mudou a consulta.
- Saída 5 → há projeto ou ticket a confirmar, ou o valor da versão falta num projeto e o
  token não é admin dele; nenhum ticket foi gravado no Engage.
- Credenciais do Engage: `ENGAGE_URL` e `ENGAGE_TOKEN_ARI` do ambiente, ou de
  `~/.config/youtrack/env.engage`. O comentário para a Ariane sai pelo `ENGAGE_TOKEN_BOT` (mesmos
  lugares). Sem ele, sai pelo token dela, e o Engage não notifica quem é dona do token: o script avisa,
  e a PushNotification é o único aviso.
- Credenciais do TeamCity (só leitura): `TEAMCITY_URL` e `TEAMCITY_TOKEN` do ambiente, ou
  `TEAMCITY_RUN_TOKEN` de `~/.config/ndesk-teamcity.env`.
