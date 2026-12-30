import contextlib, copy, datetime, io, json, os, re, subprocess, tempfile, unittest, urllib.error
from unittest import mock

from engage_falso import EngageFalso, erro_http

import preparar

HOJE = datetime.datetime(2026, 12, 21, 12, 0, tzinfo=datetime.timezone.utc)


def saida_de(funcao, *args, **kwargs):
    erro = io.StringIO()
    with contextlib.redirect_stderr(erro):
        try:
            funcao(*args, **kwargs)
        except SystemExit as e:
            return e.code, erro.getvalue()
    raise AssertionError("esperava SystemExit")


def ticket_web(chave, versao=None, estado="Apto para teste"):
    campos = [{"name": "State", "value": {"name": estado}}]
    if versao:
        campos.append({"name": "Versão", "value": {"name": versao}})
    return {"idReadable": chave, "summary": chave, "customFields": campos}


def no_engage(falso, chave, estado, versao=None, citado=None, descricao=""):
    campos = [{"id": "versao", "name": "Versão", "text": versao}] if versao else []
    falso.detalhes[citado or chave] = {"key": chave, "title": f"Ticket {chave}", "description": descricao,
                                       "type": "bug", "state": {"name": estado}, "fields": campos,
                                       "project": {"key": chave.split("-")[0]}}


def na_busca(falso, chave, estado, versao=None, descricao=""):
    no_engage(falso, chave, estado, versao, descricao=descricao)
    falso.buscas["aptos"].append({"key": chave, "title": f"Ticket {chave}", "state": {"name": estado},
                                  "fieldValues": [{"name": "Versão", "value": versao}] if versao else []})


class LeituraDoPreparo(unittest.TestCase):
    def test_versao_preparada_vem_da_lista_do_web(self):
        with EngageFalso():
            self.assertEqual(preparar.versoes_preparadas("v26.4.015"), ["v26.4.016"])
            self.assertEqual(preparar.versoes_preparadas("v26.4.016"), [])

    def test_projetos_sem_o_valor_olham_web_e_pid(self):
        with EngageFalso():
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017"), ["NEC", "PID"])
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.016"), [])

    def test_aptos_dentro_da_janela_com_descricao_e_comentarios(self):
        with EngageFalso() as falso:
            aptos = preparar.aptos_do_engage(HOJE)
            self.assertEqual([i["idReadable"] for i in aptos], ["NEC-31149", "NEC-31102", "NEC-19833", "NEC-22851"])
            web31102 = aptos[1]
            self.assertIn("bitbucket.org/gitcolmeia/sparknectarbi", " ".join(c["text"] for c in web31102["comments"]))
            self.assertTrue(web31102["description"])
            self.assertEqual(preparar.campo(web31102, "Versão"), "v26.4.016")
            self.assertEqual(falso.escritas(), [])

    def test_aptos_fora_da_janela_de_90_dias_ficam_fora(self):
        with EngageFalso():
            depois = HOJE + datetime.timedelta(days=95)
            self.assertEqual(preparar.aptos_do_engage(depois), [])

    def test_sobras_da_anterior_deixam_aprovado_e_encerrado(self):
        with EngageFalso():
            sobras = preparar.sobras_da_anterior("v26.4.016")
        self.assertEqual(sorted(sobras), ["NEC-23087", "NEC-31101", "NEC-31144"])
        self.assertEqual(sobras["NEC-31144"][1], "sobra da v26.4.016 (Novo)")

    def test_sobra_duplicada_conta_como_encerrada(self):
        with EngageFalso() as falso:
            next(i for i in falso.buscas["NEC"] if i["key"] == "NEC-31144")["state"] = {"name": "Duplicado"}
            sobras = preparar.sobras_da_anterior("v26.4.016")
        self.assertEqual(sorted(sobras), ["NEC-23087", "NEC-31101"])

    def test_ticket_de_versao_sem_valor_no_pid_nem_busca(self):
        with EngageFalso() as falso:
            self.assertEqual(preparar.ticket_de_versao("v26.4.017"), [])
            self.assertFalse([c for c in falso.chamadas if c[1].endswith("/issues")])

    def test_ticket_de_versao_existente_traz_a_descricao(self):
        with EngageFalso():
            existente = preparar.ticket_de_versao("v26.4.016")
        self.assertEqual(existente[0]["idReadable"], "PID-2395")
        self.assertEqual(existente[0]["summary"], "Versão - 16/12")
        self.assertTrue(existente[0]["description"].startswith("--- Insider ---"))


    def test_projetos_da_versao_sao_os_que_tem_o_campo_menos_o_pid(self):
        with EngageFalso(), mock.patch.dict(os.environ, {"PREPARAR_PROJETOS": ""}):
            self.assertEqual(preparar.projetos_da_versao(), ["NEC", "DEL"])
            os.environ["PREPARAR_PROJETOS"] = "WEB, CX"
            self.assertEqual(preparar.projetos_da_versao(), ["NEC", "CX"])

    def test_chaves_citadas_deixam_ruido_e_mantem_projeto_que_o_engage_nao_tem(self):
        with EngageFalso():
            self.assertEqual(preparar.chaves_citadas("fix/web-31 DEL-2 em UTF-8, SHA-256, PRD-12 e IN-7; passo-3"),
                             {"NEC-31", "DEL-2", "PRD-12", "IN-7"})


class GravacaoDoPreparo(unittest.TestCase):
    def test_valor_compartilhado_entre_os_projetos_nao_derruba_a_gravacao(self):
        por_id = {"NEC-31149": ticket_web("NEC-31149")}
        with EngageFalso() as falso:
            falso.compartilhar_valores("NEC", "PID", "DEL")
            faltam = preparar.projetos_sem_o_valor("v26.4.017", ["DEL"])
            pid = preparar.gravar_no_engage("v26.4.017", faltam, ["NEC-31149"], por_id, [], "Versão - 21/12", "d")
            self.assertEqual(faltam, ["NEC", "PID", "DEL"])
            self.assertEqual(pid, "PID-9001")
            self.assertIn("issues/NEC-31149", [c[1] for c in falso.escritas()])

    def test_valor_faltando_sem_admin_sai_com_5_e_nao_grava_ticket(self):
        por_id = {"NEC-31102": ticket_web("NEC-31102", "v26.4.016")}
        with EngageFalso(sem_admin=True) as falso:
            codigo, mensagem = saida_de(preparar.gravar_no_engage, "v26.4.017", ["NEC", "PID"], ["NEC-31102"],
                                        por_id, [], "Versão - 21/12", "--- Insider ---")
            self.assertEqual(codigo, 5)
            self.assertIn("NEC, PID", mensagem)
            self.assertEqual({c[1].split("/")[0] for c in falso.escritas()}, {"fields"})

    def test_grava_versao_e_cria_ticket_de_versao(self):
        por_id = {"NEC-31102": ticket_web("NEC-31102", "v26.4.016", "Aprovado"),
                  "NEC-31149": ticket_web("NEC-31149")}
        with EngageFalso() as falso:
            pid = preparar.gravar_no_engage("v26.4.017", ["NEC", "PID"], ["NEC-31102", "NEC-31149"], por_id, [],
                                            "Versão - 21/12", "--- Insider ---\nImagem do crm: v26.4.017")
            self.assertEqual(pid, "PID-9001")
            self.assertEqual([(c[0], c[1].split("/")[0]) for c in falso.escritas()],
                             [("POST", "fields"), ("POST", "fields"), ("PATCH", "issues"), ("PATCH", "issues"),
                              ("POST", "projects")])
            corpo = falso.escritas()[-1][3]
            self.assertEqual((corpo["title"], corpo["type"], corpo["priority"]), ("Versão - 21/12", "tarefa", "critica"))
            self.assertEqual(corpo["assigneeId"], "69c182a54da3bad9ef2303a8")
            campos_do_pid = {f["id"]: f for f in falso.projetos["PID"]["project"]["fields"]}
            nomes = {campos_do_pid[k]["name"]: next(o["name"] for o in campos_do_pid[k]["options"] if o["id"] == v)
                     for k, v in corpo["fields"].items()}
            self.assertEqual(nomes, {"Projeto": "Release e CI/CD", "Versão": "v26.4.017"})

    def test_novo_sem_responsavel_vai_para_o_bot_junto_da_troca_de_versao(self):
        with EngageFalso() as falso:
            sobras = preparar.sobras_da_anterior("v26.4.016")
            por_id = {i: issue for i, (issue, _) in sobras.items()}
            preparar.gravar_no_engage("v26.4.017", ["NEC", "PID"], ["NEC-31144"], por_id, [], "Versão - 21/12", "d")
            alteracoes = [c for c in falso.escritas() if c[0] == "PATCH" and "assigneeId" in (c[3] or {})]
            self.assertEqual([c[1] for c in alteracoes], ["issues/NEC-31144"])
            self.assertEqual(alteracoes[0][3]["assigneeId"], "6b0f6d90ba28e44feb156c79")
            self.assertEqual(falso._detalhe("NEC-31144")["assignee"]["name"], "Claude Bot")

    def test_so_novo_sem_responsavel_e_sem_tag_de_espera_vai_para_o_bot(self):
        with EngageFalso():
            sobras = {i: issue for i, (issue, _) in preparar.sobras_da_anterior("v26.4.016").items()}
        self.assertTrue(preparar.vai_para_o_bot("NEC-31144", sobras["NEC-31144"]))
        self.assertFalse(preparar.vai_para_o_bot("NEC-31101", sobras["NEC-31101"]))
        self.assertFalse(preparar.vai_para_o_bot("NEC-23087", sobras["NEC-23087"]))
        novo = copy.deepcopy(sobras["NEC-31144"])
        self.assertFalse(preparar.vai_para_o_bot("DEL-1", novo))
        self.assertFalse(preparar.vai_para_o_bot("NEC-31144", {**novo, "tipo": "tarefa"}))
        self.assertFalse(preparar.vai_para_o_bot("NEC-31144", {**novo, "tags": ["Backlog"]}))
        self.assertFalse(preparar.vai_para_o_bot("NEC-31144", {**novo, "responsavel": "Pessoa 2"}))

    def test_responsavel_que_apareceu_depois_da_busca_nao_e_trocado(self):
        with EngageFalso() as falso:
            falso._detalhe("NEC-31144")["assignee"] = {"id": "x", "name": "Pessoa 2"}
            sobras = preparar.sobras_da_anterior("v26.4.016")
            por_id = {i: issue for i, (issue, _) in sobras.items()}
            preparar.gravar_no_engage("v26.4.017", ["NEC", "PID"], ["NEC-31144"], por_id, [], "Versão - 21/12", "d")
            self.assertFalse([c for c in falso.escritas() if c[0] == "PATCH" and "assigneeId" in (c[3] or {})])

    def test_ticket_que_ja_tem_a_versao_nao_recebe_patch(self):
        por_id = {"NEC-31102": ticket_web("NEC-31102", "v26.4.016", "Aprovado")}
        with EngageFalso() as falso:
            existente = preparar.ticket_de_versao("v26.4.016")
            preparar.gravar_no_engage("v26.4.016", [], ["NEC-31102"], por_id, existente, "Versão - 16/12",
                                      existente[0]["description"])
            self.assertEqual(falso.escritas(), [])

    def test_rodar_de_novo_nao_grava_de_novo(self):
        with EngageFalso() as falso:
            por_id = {"NEC-31149": ticket_web("NEC-31149")}
            preparar.gravar_no_engage("v26.4.017", ["NEC", "PID"], ["NEC-31149"], por_id, [], "Versão - 21/12", "d")
            antes = len(falso.escritas())
            falso.buscas["PID"].append({"key": "PID-9001", "title": "Versão - 21/12", "state": {"name": "Novo"},
                                        "fieldValues": [{"name": "Versão", "value": "v26.4.017"}],
                                        "updatedAt": "2026-12-21T12:00:00Z"})
            falso._detalhe("PID-9001")["description"] = "d"
            existente = preparar.ticket_de_versao("v26.4.017")
            ainda = preparar.projetos_sem_o_valor("v26.4.017")
            preparar.gravar_no_engage("v26.4.017", ainda, ["NEC-31149"], {"NEC-31149": ticket_web("NEC-31149")},
                                      existente, "Versão - 21/12", "d")
            self.assertEqual(ainda, [])
            self.assertEqual(len(falso.escritas()), antes)

    def test_ticket_de_versao_existente_so_atualiza_descricao_que_mudou(self):
        with EngageFalso() as falso:
            existente = preparar.ticket_de_versao("v26.4.016")
            pid = preparar.gravar_no_engage("v26.4.016", [], [], {}, existente, "Versão - 16/12", "nova descrição")
            self.assertEqual(pid, "PID-2395")
            self.assertEqual([(c[0], c[1], c[3]) for c in falso.escritas()],
                             [("PATCH", "issues/PID-2395", {"description": "nova descrição"})])


class TicketsCitadosNoCodigo(unittest.TestCase):
    def test_chave_antiga_citada_no_commit_acha_o_ticket_no_projeto_novo(self):
        por_id = {"NEC-31102": ticket_web("NEC-31102")}
        with EngageFalso() as falso:
            achados, fora = preparar.tickets_citados({"NEC-31099", "NEC-31102", "NEC-404404", "IN-2389"}, por_id)
            self.assertEqual(falso.escritas(), [])
            self.assertNotIn("issues/NEC-31102", falso.caminhos())
            self.assertNotIn("issues/IN-2389", falso.caminhos())
        self.assertEqual(list(achados), ["NEC-31099"])
        self.assertEqual(achados["NEC-31099"]["idReadable"], "DEL-2594")
        self.assertEqual(preparar.campo(achados["NEC-31099"], "State"), "Apto para teste")
        self.assertEqual(fora, {preparar.FORA_NAO_ACHADO: {"": {"NEC-404404", "IN-2389"}}})

    def test_chave_antiga_de_ticket_que_a_busca_ja_trouxe_tambem_conta(self):
        do_del = ticket_web("DEL-2594")
        with EngageFalso():
            achados, fora = preparar.tickets_citados({"NEC-31099"}, {"DEL-2594": do_del})
        self.assertIs(achados["NEC-31099"], do_del)
        self.assertEqual(fora, {})

    def test_qualquer_estado_nao_encerrado_entra_e_encerrado_nao(self):
        abertos = ("Novo", "Em desenvolvimento", "Commit feito", "Em teste", "Aprovado", "Reprovado", "Pausado")
        encerrados = ("Finalizado", "Cancelado", "Duplicado", "Done")
        citados = {f"NEC-{100 + n}" for n in range(len(abertos + encerrados))}
        with EngageFalso() as falso:
            for n, estado in enumerate(abertos + encerrados):
                no_engage(falso, f"NEC-{100 + n}", estado)
            achados, fora = preparar.tickets_citados(citados, {})
        self.assertEqual([preparar.campo(t, "State") for t in achados.values()], list(abertos))
        self.assertEqual(fora, {preparar.FORA_ENCERRADO: {e: {f"NEC-{107 + n}"} for n, e in enumerate(encerrados)}})

    def test_ticket_movido_e_encerrado_fica_fora_com_as_duas_chaves(self):
        with EngageFalso() as falso:
            falso.detalhes["NEC-31099"] = copy.deepcopy(falso.detalhes["DEL-2594"])
            falso.detalhes["NEC-31099"]["state"] = {"name": "Finalizado"}
            self.assertEqual(preparar.tickets_citados({"NEC-31099"}, {}),
                             ({}, {preparar.FORA_ENCERRADO: {"Finalizado": {"NEC-31099 (hoje DEL-2594)"}}}))

    def test_ticket_movido_para_projeto_sem_o_campo_versao_fica_fora(self):
        with EngageFalso() as falso:
            no_engage(falso, "FI-12", "Commit feito", citado="NEC-777")
            achados, fora = preparar.tickets_citados({"NEC-777"}, {})
        self.assertEqual(achados, {})
        self.assertEqual(fora, {preparar.FORA_SEM_CAMPO: {"": {"NEC-777 (hoje FI-12)"}}})

    def test_ticket_citado_de_projeto_sem_o_campo_versao_fica_fora_sem_consulta(self):
        with EngageFalso() as falso:
            achados, fora = preparar.tickets_citados({"FI-12"}, {})
            self.assertNotIn("issues/FI-12", falso.caminhos())
        self.assertEqual(achados, {})
        self.assertEqual(fora, {preparar.FORA_SEM_CAMPO: {"": {"FI-12"}}})

    def test_projeto_fora_do_preparar_projetos_fica_no_mapa(self):
        with EngageFalso(), mock.patch.dict(os.environ, {"PREPARAR_PROJETOS": "NEC"}):
            achados, fora = preparar.tickets_citados({"DEL-2594"}, {})
        self.assertEqual((achados, fora), ({}, {preparar.FORA_DO_PEDIDO: {"": {"DEL-2594"}}}))

    def test_ticket_que_virou_pid_nao_troca_de_versao(self):
        with EngageFalso() as falso:
            no_engage(falso, "PID-50", "Commit feito", citado="NEC-778")
            achados, fora = preparar.tickets_citados({"NEC-778"}, {})
        self.assertEqual(achados, {})
        self.assertEqual(fora, {preparar.FORA_PID: {"": {"NEC-778 (hoje PID-50)"}}})

    def test_novo_que_entrou_pelo_codigo_nao_vai_para_o_bot(self):
        with EngageFalso() as falso:
            no_engage(falso, "NEC-500", "Novo")
            achados, _ = preparar.tickets_citados({"NEC-500"}, {})
        self.assertFalse(preparar.vai_para_o_bot("NEC-500", achados["NEC-500"]))

    def test_valor_da_versao_tambem_no_projeto_novo(self):
        with EngageFalso():
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017", ["DEL"]), ["NEC", "PID", "DEL"])
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017", ["FI"]), ["NEC", "PID"])


class TicketForaAPedido(unittest.TestCase):
    def preparar_com(self, falso, sem_ticket):
        for k in ("NEC", "PID"):
            falso._campo(k, "Versão")["options"].append({"id": f"v017-{k}", "name": "v26.4.017", "color": None})
        movidos, _ = preparar.tickets_citados({"NEC-31099"}, {})
        por_id = {"NEC-31149": ticket_web("NEC-31149"), **{m["idReadable"]: m for m in movidos.values()}}
        with mock.patch.dict(os.environ, {"SEM_TICKET": sem_ticket}):
            entram, a_pedido = preparar.separar_a_pedido(["DEL-2594", "NEC-31149"])
        extras = sorted({i.split("-")[0] for i in entram})
        faltam = preparar.projetos_sem_o_valor("v26.4.017", extras)
        return entram, a_pedido, faltam, por_id

    def test_ticket_movido_sem_o_valor_no_projeto_fica_fora_sem_saida_5_nem_patch(self):
        with EngageFalso(sem_admin=True) as falso:
            entram, a_pedido, faltam, por_id = self.preparar_com(falso, "DEL-2594 DEL-9999")
            pid = preparar.gravar_no_engage("v26.4.017", faltam, entram, por_id, [], "Versão - 21/12", "d")
            caminhos = [c[1] for c in falso.escritas()]
        self.assertEqual((entram, a_pedido, faltam), (["NEC-31149"], ["DEL-2594"], []))
        self.assertEqual(pid, "PID-9001")
        self.assertNotIn("issues/DEL-2594", caminhos)
        self.assertIn("issues/NEC-31149", caminhos)

    def test_sem_o_pedido_o_valor_que_falta_no_projeto_do_ticket_da_saida_5(self):
        with EngageFalso(sem_admin=True) as falso:
            entram, a_pedido, faltam, por_id = self.preparar_com(falso, "")
            codigo, _ = saida_de(preparar.gravar_no_engage, "v26.4.017", faltam, entram, por_id, [], "Versão - 21/12", "d")
        self.assertEqual((a_pedido, faltam, codigo), ([], ["DEL"], 5))


TAG_PROPRIA_NO_CONF = "entra nectar-ai producao=master tag=ai-v"


class ComClones(unittest.TestCase):
    def setUp(self):
        self.falso = EngageFalso()
        self.falso.buscas["aptos"] = []
        self.prs = {}
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = pasta.name
        self.crm = self.clone("nectarcrm")
        self.commit(self.crm, "chore: bump versao para v26.4.016")
        self.git(self.crm, "tag", "v26.4.016")

    def git(self, repo, *args):
        identidade = ["-c", "user.name=Teste", "-c", "user.email=teste@exemplo.com", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "-C", repo, *identidade, *args], check=True, capture_output=True)

    def clone(self, nome):
        repo = os.path.join(self.pasta, nome)
        os.makedirs(repo)
        self.git(repo, "init", "-q")
        self.git(repo, "remote", "add", "origin", f"git@bitbucket.org:gitcolmeia/{nome}.git")
        return repo

    def commit(self, repo, mensagem):
        self.git(repo, "commit", "-q", "--allow-empty", "-m", mensagem)
        self.git(repo, "update-ref", "refs/remotes/origin/alpha", "HEAD")

    def pr(self, numero, titulo, repo="nectarcrm"):
        self.prs.setdefault(f"gitcolmeia/{repo}/pullrequests", []).append(
            {"id": numero, "title": titulo, "source": {"branch": {"name": "fix/branch"}}})

    def plano(self, *extras, **kwargs):
        saida = self.rodar("--plano", *extras, **kwargs)
        self.assertEqual(self.falso.escritas(), [])
        return saida

    def rodar(self, *extras, versao="v26.4.017", sem_ticket="", nectar_ai="fora", bi="entra BI3", **ambiente):
        conf = os.path.join(self.pasta, "projetos.conf")
        with open(conf, "w") as f:
            f.write(f"sparknectarbi {bi}\nnectar-ai {nectar_ai}\n")
        saida, erro = io.StringIO(), io.StringIO()
        with self.falso, mock.patch.dict(os.environ, {"REPO": self.crm, "SEM_TICKET": sem_ticket, "SEM_SERVICO": "",
                                                              "PREPARAR_PROJETOS": "", **ambiente}), \
                mock.patch.object(preparar, "TAG_PROPRIA", {}), mock.patch.object(preparar, "ENTRAM", set()), \
                mock.patch.object(preparar, "BUILD_DE_TESTE", dict(preparar.BUILD_DE_TESTE)), \
                mock.patch.object(preparar, "CONF", conf), mock.patch.object(preparar, "buscar"), \
                mock.patch.object(preparar, "bb", lambda caminho, params: self.prs.get(caminho, [])), \
                mock.patch("sys.argv", ["preparar.py", "--versao", versao, *extras]), \
                contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
            preparar.main()
        return saida.getvalue(), erro.getvalue()

    def sobra(self, chave, estado, versao="v26.4.016"):
        no_engage(self.falso, chave, estado, versao)
        achado = {"key": chave, "title": f"Ticket {chave}", "state": {"name": estado},
                  "fieldValues": [{"name": "Versão", "value": versao}]}
        self.falso.buscas["aptos"].append(achado)
        self.falso.buscas.setdefault(chave.split("-")[0], []).append(achado)

    def servico_com_a_tag_da_anterior(self, mensagem):
        bi = self.clone("sparknectarbi")
        self.commit(bi, mensagem)
        self.git(bi, "tag", "v26.4.016")
        return bi


class QuemEntraNoPlano(ComClones):
    def test_estado_nao_encerrado_entra_por_commit_e_so_pr_aberto_fica_pendente(self):
        for chave, estado in (("NEC-601", "Commit feito"), ("NEC-602", "Reprovado"), ("NEC-603", "Finalizado"),
                              ("NEC-604", "Em desenvolvimento")):
            no_engage(self.falso, chave, estado)
        na_busca(self.falso, "NEC-605", "Aprovado")
        self.commit(self.crm, "NEC-604 fix: na alpha")
        self.commit(self.crm, "NEC-603 fix: encerrado na alpha")
        for n, chave in enumerate(("NEC-601", "NEC-602", "NEC-603", "NEC-605", "NEC-404404")):
            self.pr(n + 1, f"{chave} fix: algo")
        saida, _ = self.plano()
        self.assertEqual(re.findall(r"^  (NEC-6\d\d)  ", saida, re.M), ["NEC-604"])
        self.assertIn("  NEC-604  nectarcrm (commit)  Ticket NEC-604", saida)
        self.assertIn("    código no ramo de teste, ainda sem tag (1): NEC-604\n", saida)
        self.assertIn("    pendente, só PR aberto (3): nectarcrm: NEC-601 (PR #1) NEC-602 (PR #2) NEC-605 (PR #4)\n", saida)
        self.assertIn("    com código, mas encerrado (1): Finalizado: NEC-603\n", saida)
        self.assertIn("    ticket não encontrado no Engage (1): NEC-404404\n", saida)

    def test_todo_projeto_com_o_campo_entra_e_os_sem_o_campo_vao_para_o_mapa(self):
        self.falso.buscas["NEC"] = []
        no_engage(self.falso, "DEL-640", "Reprovado")
        na_busca(self.falso, "DEL-641", "Commit feito")
        for chave in ("DEL-640", "DEL-641", "FI-12", "IN-9"):
            self.commit(self.crm, f"{chave} fix: algo")
        saida, _ = self.plano()
        self.assertIn("  Entra (2):\n    código no ramo de teste, ainda sem tag (2): DEL-640 DEL-641\n", saida)
        self.assertIn("    projeto sem o campo Versão (1): FI-12\n", saida)
        self.assertIn("    ticket não encontrado no Engage (1): IN-9\n", saida)
        self.assertIn("campo Versão: criar em NEC, PID, DEL)", saida)

    def test_pendente_publicado_em_tag_antiga_so_aparece_no_mapa(self):
        self.commit(self.crm, "DEL-650 NEC-651 fix: publicado")
        self.git(self.crm, "tag", "v26.4.016.1")
        self.commit(self.crm, "chore: bump versao para v26.4.017")
        self.git(self.crm, "tag", "v26.4.017")
        self.commit(self.crm, "NEC-653 fix: na principal anterior")
        self.git(self.crm, "tag", "v26.4.018")
        na_busca(self.falso, "DEL-650", "Em teste")
        na_busca(self.falso, "NEC-651", "Aguardando resposta", versao="v26.4.016")
        na_busca(self.falso, "NEC-652", "Commit feito")
        na_busca(self.falso, "NEC-653", "Reprovado")
        na_busca(self.falso, "NEC-654", "Aprovado")
        saida, _ = self.plano(versao="v26.4.019")
        self.assertIn("  Entra (0):\n  Fica fora (3):\n    código já publicado, validação pendente (3): "
                      "v26.4.018: NEC-653 · v26.4.016.1: DEL-650 NEC-651\n", saida)
        self.assertIn("sem versão e sem código achado (1): NEC 1\n", saida)
        self.assertIn("Entram (0):\n", saida)
        self.assertNotIn("NEC-654", saida)

    def test_pendente_do_hotfix_da_anterior_nao_entra_nem_sem_versao_no_campo(self):
        self.falso.buscas["NEC"] = []
        self.git(self.crm, "checkout", "-q", "-b", "hotfix/v26.4.016.1", "v26.4.016")
        self.git(self.crm, "commit", "-q", "--allow-empty", "-m", "DEL-660 NEC-661 NEC-662 fix: urgente")
        self.git(self.crm, "tag", "v26.4.016.1")
        na_busca(self.falso, "DEL-660", "Em teste")
        na_busca(self.falso, "NEC-661", "Em teste", versao="v26.4.015")
        na_busca(self.falso, "NEC-662", "Aprovado")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (2):\n    código já publicado, validação pendente (2): "
                      "v26.4.016.1: DEL-660 NEC-661\n", saida)

    def gravar_arquivo(self, repo, conteudo, mensagem):
        self.escrever(repo, conteudo)
        self.commit(repo, mensagem)

    def escrever(self, repo, conteudo):
        with open(os.path.join(repo, "arquivo.txt"), "w") as arquivo:
            arquivo.write(conteudo)
        self.git(repo, "add", "arquivo.txt")

    def hotfix_com_conflito(self, repo, *opcoes):
        self.gravar_arquivo(repo, "só na alpha\n", "chore: contexto que o hotfix não leva")
        self.gravar_arquivo(repo, "só na alpha\ncorrigido\n", "DEL-701 fix: urgente")
        self.git(repo, "branch", "-f", "alpha-local")
        self.git(repo, "checkout", "-q", "-b", "hotfix/v26.4.016.1", "v26.4.016")
        conflito = subprocess.run(["git", "-C", repo, "-c", "user.name=Teste", "-c", "user.email=teste@exemplo.com",
                                   "cherry-pick", *opcoes, "alpha-local"], capture_output=True)
        self.assertNotEqual(conflito.returncode, 0)
        self.escrever(repo, "corrigido\n")
        self.git(repo, "-c", "core.editor=true", "cherry-pick", "--continue")
        self.git(repo, "tag", "v26.4.016.1")
        self.git(repo, "checkout", "-q", "alpha-local")

    def test_codigo_que_saiu_em_hotfix_nao_conta_como_novo(self):
        self.falso.buscas["NEC"] = []
        self.hotfix_com_conflito(self.crm, "-x")
        self.sobra("DEL-701", "Reprovado")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (1):\n    código já saiu em hotfix, sem commit novo (1): v26.4.016.1: DEL-701\n", saida)
        self.rodar()
        self.assertEqual([c[1] for c in self.falso.escritas() if c[0] == "PATCH"], [])

    def test_commit_do_ticket_depois_do_hotfix_faz_entrar(self):
        self.falso.buscas["NEC"] = []
        self.hotfix_com_conflito(self.crm, "-x")
        self.commit(self.crm, "DEL-701 fix: ajuste depois do hotfix")
        self.sobra("DEL-701", "Reprovado")
        saida, _ = self.plano()
        self.assertIn("  Entra (1):\n    código no ramo de teste, ainda sem tag (1): DEL-701\n  Fica fora (0):\n", saida)

    def test_hotfix_do_servico_fora_do_ramo_e_sem_trailer_conta_como_publicado(self):
        self.falso.buscas["NEC"] = []
        bi = self.servico_com_a_tag_da_anterior("chore: antigo")
        self.hotfix_com_conflito(bi)
        no_engage(self.falso, "DEL-701", "Aprovado")
        saida, _ = self.plano()
        self.assertIn("    código já saiu em hotfix, sem commit novo (1): v26.4.016.1: DEL-701\n", saida)
        self.assertIn("Entram (0):\n", saida)

    def test_hotfix_tagueado_no_proprio_ramo_de_teste_conta_como_publicado(self):
        self.falso.buscas["NEC"] = []
        self.commit(self.crm, "DEL-702 fix: saiu no hotfix")
        self.git(self.crm, "tag", "v26.4.016.1")
        self.commit(self.crm, "DEL-703 fix: depois do hotfix")
        for chave in ("DEL-702", "DEL-703"):
            na_busca(self.falso, chave, "Em teste")
        saida, _ = self.plano()
        self.assertIn("    código no ramo de teste, ainda sem tag (1): DEL-703\n", saida)
        self.assertIn("    código já saiu em hotfix, sem commit novo (1): v26.4.016.1: DEL-702\n", saida)

    def test_merge_so_conta_como_publicado_quando_tudo_que_trouxe_saiu(self):
        self.falso.buscas["NEC"] = []
        self.git(self.crm, "branch", "-f", "principal")
        for chave, extra in (("DEL-704", False), ("DEL-705", True)):
            self.git(self.crm, "checkout", "-q", "-b", chave, "v26.4.016")
            self.git(self.crm, "commit", "-q", "--allow-empty", "-m", f"fix: parte da {chave.lower().replace('-', ' ')}")
            self.git(self.crm, "tag", f"pedaco-{chave}")
            if extra:
                self.git(self.crm, "commit", "-q", "--allow-empty", "-m", "fix: parte que não saiu")
            self.git(self.crm, "checkout", "-q", "principal")
            self.git(self.crm, "merge", "-q", "--no-ff", "-m", f"Merge branch '{chave}'", chave)
        self.git(self.crm, "update-ref", "refs/remotes/origin/alpha", "HEAD")
        self.git(self.crm, "checkout", "-q", "-b", "hotfix/v26.4.016.1", "v26.4.016")
        self.git(self.crm, "cherry-pick", "-x", "--allow-empty", "pedaco-DEL-704", "pedaco-DEL-705")
        self.git(self.crm, "tag", "v26.4.016.1")
        for chave in ("DEL-704", "DEL-705"):
            na_busca(self.falso, chave, "Em teste")
        saida, _ = self.plano()
        self.assertIn("    código no ramo de teste, ainda sem tag (1): DEL-705\n", saida)
        self.assertIn("    código já saiu em hotfix, sem commit novo (1): v26.4.016.1: DEL-704\n", saida)

    def test_sobra_com_commit_ja_na_ultima_tag_nao_troca_de_versao(self):
        self.falso.buscas["NEC"] = []
        self.servico_com_a_tag_da_anterior("DEL-187 fix: já publicado")
        self.sobra("DEL-187", "Aguardando resposta")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (1):\n    fica na versão anterior, sem commit novo (1): v26.4.016: DEL-187\n", saida)
        self.assertIn("Entram (0):\n", saida)

    def test_sobra_com_commit_depois_da_ultima_tag_troca_de_versao(self):
        self.falso.buscas["NEC"] = []
        bi = self.servico_com_a_tag_da_anterior("DEL-187 DEL-188 fix: já publicado")
        self.commit(bi, "DEL-188 fix: ajuste depois da tag")
        self.sobra("DEL-187", "Aguardando resposta")
        self.sobra("DEL-188", "Reprovado")
        saida, _ = self.plano()
        self.assertIn("    código no ramo de teste, ainda sem tag (1): DEL-188\n", saida)
        self.assertIn("  DEL-188  sparknectarbi (commit) + sobra da v26.4.016 (Reprovado)  [troca v26.4.016]", saida)
        self.assertIn("    fica na versão anterior, sem commit novo (1): v26.4.016: DEL-187\n", saida)
        self.rodar()
        self.assertEqual([c[1] for c in self.falso.escritas() if c[0] == "PATCH"], ["issues/DEL-188"])
        self.assertEqual(self.falso.detalhes["DEL-187"]["fields"][0]["text"], "v26.4.016")

    def test_sobra_sem_codigo_nenhum_fica_na_anterior_de_qualquer_projeto_e_linha(self):
        self.falso._campo("NEC", "Versão")["options"].append({"id": "vue016", "name": "vue26.4.016", "color": None})
        self.falso.buscas["NEC"] = []
        self.sobra("DEL-670", "Novo")
        self.sobra("NEC-673", "Em teste", "vue26.4.016")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (2):\n    fica na versão anterior, sem commit novo (2): "
                      "vue26.4.016: NEC-673 · v26.4.016: DEL-670\n", saida)
        self.assertNotIn("Vão para o Claude Bot", saida)

    def test_sobra_so_com_commit_em_projeto_que_nao_sobe_fica_na_anterior(self):
        self.falso.buscas["NEC"] = []
        self.commit(self.clone("nectar-ai"), "DEL-674 feat: só na IA")
        self.sobra("DEL-674", "Em teste")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (1):\n    só em projeto que não sobe na versão (1): nectar-ai: DEL-674\n", saida)

    def test_sobra_so_citada_em_projeto_sem_clone_fica_na_anterior(self):
        self.falso.buscas["NEC"] = []
        self.sobra("DEL-675", "Apto para teste")
        self.falso.detalhes["DEL-675"]["description"] = "https://bitbucket.org/gitcolmeia/projeto-sem-clone/commits/abc"
        saida, _ = self.plano()
        self.assertIn("    fica na versão anterior, sem commit novo (1): v26.4.016: DEL-675\n", saida)
        self.assertNotIn("A CONFIRMAR", saida)

    def test_sobra_com_pr_aberto_fica_na_anterior_e_quem_ja_esta_na_versao_continua(self):
        self.pr(7, "DEL-671 fix: ainda no PR")
        for projeto in ("NEC", "DEL"):
            self.falso._campo(projeto, "Versão")["options"].append({"id": f"{projeto}017", "name": "v26.4.017", "color": None})
        for versao, mapa in (("v26.4.016", "  Entra (0):\n  Fica fora (1):\n    pendente, só PR aberto (1): nectarcrm: DEL-671 (PR #7)\n"),
                             ("v26.4.017", "  Entra (1):\n    já com a v26.4.017 no campo, sem código novo (1): DEL-671\n  Fica fora (0):\n")):
            self.falso.buscas.update(aptos=[], NEC=[], DEL=[])
            self.sobra("DEL-671", "Reprovado", versao)
            saida, _ = self.plano()
            self.assertIn(mapa, saida)

    def test_so_pr_aberto_nao_poe_servico_na_versao_nem_pede_confirmacao(self):
        self.falso.buscas["NEC"] = []
        for repo in ("sparknectarbi", "projeto-novo"):
            clone = self.clone(repo)
            self.commit(clone, "chore: antigo")
            self.git(clone, "tag", "v26.4.016")
        self.pr(8, "NEC-672 fix: no BI", "sparknectarbi")
        self.pr(9, "NEC-672 fix: no projeto novo", "projeto-novo")
        no_engage(self.falso, "NEC-672", "Novo")
        saida, _ = self.plano()
        self.assertIn("    pendente, só PR aberto (1): projeto-novo + sparknectarbi: NEC-672 (PR #9, #8)\n", saida)
        self.assertIn("Serviços na versão: nenhum\n", saida)
        self.assertNotIn("A CONFIRMAR", saida)
        self.assertNotIn("Vão para o Claude Bot", saida)

    def test_ja_na_versao_sem_codigo_entra_pelo_campo(self):
        self.falso._campo("NEC", "Versão")["options"].append({"id": "v017", "name": "v26.4.017", "color": None})
        self.falso.buscas["NEC"] = [{"key": "NEC-611", "title": "Já na versão", "state": {"name": "Novo"},
                                     "fieldValues": [{"name": "Versão", "value": "v26.4.017"}]}]
        na_busca(self.falso, "NEC-611", "Apto para teste", versao="v26.4.017")
        na_busca(self.falso, "NEC-612", "Apto para teste", versao="v26.4.012")
        saida, _ = self.plano()
        self.assertIn("  Entra (1):\n    já com a v26.4.017 no campo, sem código novo (1): NEC-611\n", saida)
        self.assertNotIn("Vão para o Claude Bot", saida)
        self.assertIn("    com outra versão no campo, sem código achado (1): v26.4.012: NEC-612\n", saida)

    def test_projeto_que_nao_sobe_e_ticket_a_pedido_ficam_fora_com_o_motivo(self):
        self.falso.buscas["NEC"] = []
        ai = self.clone("nectar-ai")
        self.commit(ai, "DEL-680 feat: só na IA")
        self.commit(self.crm, "NEC-681 fix: algo")
        no_engage(self.falso, "DEL-680", "Commit feito")
        no_engage(self.falso, "NEC-681", "Commit feito")
        saida, _ = self.plano(sem_ticket="NEC-681")
        self.assertIn("    só em projeto que não sobe na versão (1): nectar-ai: DEL-680\n", saida)
        self.assertIn("    fora a pedido (SEM_TICKET) (1): NEC-681\n", saida)
        self.assertIn("Entram (0):\n", saida)

    def test_chave_antiga_reprovada_entra_pela_atual(self):
        self.falso.detalhes["DEL-2594"]["state"] = {"name": "Reprovado"}
        self.commit(self.crm, "NEC-31099 fix: chave antiga")
        saida, _ = self.plano()
        self.assertIn("  DEL-2594  nectarcrm (commit; citado como NEC-31099)", saida)

    def nectar_ai_com_alpha_e_master_divergentes(self):
        self.falso.buscas["NEC"] = []
        ai = self.clone("nectar-ai")
        self.commit(ai, "DEL-690 feat: publicado")
        self.git(ai, "tag", "-a", "ai-v2026.2.026.099", "-m", "ai-v2026.2.026.099: outra coisa")
        self.commit(ai, "DEL-691 feat: publicado depois")
        self.git(ai, "tag", "-a", "ai-v2026.2.026.100", "-m", "publicado")
        self.git(ai, "checkout", "-q", "-b", "producao")
        self.git(ai, "commit", "-q", "--allow-empty", "-m", "DEL-692 fix: só na master")
        self.git(ai, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.git(ai, "checkout", "-q", "-b", "teste", "ai-v2026.2.026.100")
        self.commit(ai, "DEL-693 fix: só na alpha")
        for chave in ("DEL-690", "DEL-691", "DEL-692", "DEL-693"):
            na_busca(self.falso, chave, "Commit feito")
        return ai

    def test_servico_com_tag_propria_traz_o_que_esta_na_alpha_e_na_producao(self):
        self.nectar_ai_com_alpha_e_master_divergentes()
        saida, _ = self.plano(nectar_ai=TAG_PROPRIA_NO_CONF)
        self.assertIn("    código no ramo de teste, ainda sem tag (2): DEL-692 DEL-693\n", saida)
        self.assertIn("ai-v2026.2.026.100: DEL-691 · ai-v2026.2.026.099: DEL-690\n", saida)
        self.assertIn("nectar-ai [entra]: 2 commit(s) em origin/alpha e origin/master desde ai-v2026.2.026.100", saida)
        self.assertIn("  Imagem do serviço nectar-ai: a definir\n", saida)

    def test_tag_propria_criada_para_a_versao_vai_na_insider_e_mantem_os_tickets(self):
        ai = self.nectar_ai_com_alpha_e_master_divergentes()
        self.git(ai, "merge", "-q", "--no-edit", "producao")
        self.git(ai, "commit", "-q", "--allow-empty", "-m", "chore(version): bump pra ai-v2026.2.026.101 (v26.4.017)")
        self.git(ai, "tag", "-a", "ai-v2026.2.026.101", "-m", "ai-v2026.2.026.101: v26.4.017: DEL-692, DEL-693")
        self.git(ai, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.git(self.crm, "tag", "v26.4.017")
        saida, _ = self.plano("--montagem", nectar_ai=TAG_PROPRIA_NO_CONF)
        self.assertIn("    código no ramo de teste, ainda sem tag (2): DEL-692 DEL-693\n", saida)
        self.assertIn("  Imagem do serviço nectar-ai: ai-v2026.2.026.101\n", saida)
        self.assertIn("AVISO: já tem ai-v2026.2.026.101 da v26.4.017", saida)

    def test_montada_sem_tag_propria_da_versao_fica_sem_a_linha(self):
        self.nectar_ai_com_alpha_e_master_divergentes()
        self.git(self.crm, "tag", "v26.4.017")
        saida, _ = self.plano("--montagem", nectar_ai=TAG_PROPRIA_NO_CONF)
        self.assertNotIn("Imagem do serviço nectar-ai", saida)

    def test_tag_sem_o_ramo_de_producao_no_conf_e_recusada(self):
        with self.assertRaises(SystemExit) as contexto:
            self.plano(nectar_ai="entra nectar-ai tag=ai-v")
        self.assertEqual(contexto.exception.code, 2)

    def test_citacao_so_no_texto_vale_apenas_para_apto(self):
        link = "https://bitbucket.org/gitcolmeia/sparknectarbi/commits/abc"
        na_busca(self.falso, "NEC-620", "Apto para teste", descricao=link)
        na_busca(self.falso, "NEC-621", "Aprovado", descricao=link)
        saida, _ = self.plano()
        self.assertIn("  NEC-620  sparknectarbi (citado no ticket)", saida)
        self.assertIn("    projeto sem clone, citado no ticket (1): NEC-620\n", saida)
        self.assertNotIn("NEC-621", saida)

    def test_outra_linha_aprovado_fica_e_os_demais_pedem_confirmacao(self):
        for n, estado in enumerate(("Aprovado", "Commit feito", "Reprovado", "Apto para teste")):
            por_no_falso = na_busca if estado in preparar.ESTADOS_DA_BUSCA else no_engage
            por_no_falso(self.falso, f"NEC-63{n}", estado, versao="app-1.2")
            self.commit(self.crm, f"NEC-63{n} fix: algo")
        saida, _ = self.plano()
        self.assertIn("    aprovado, fica na versão que já tem (1): app-1.2: NEC-630\n", saida)
        self.assertIn("A CONFIRMAR: NEC-631 NEC-632 NEC-633 já têm versão de outra linha", saida)
        saida, _ = self.plano("--manter", "NEC-631", "NEC-632", "NEC-633")
        self.assertNotIn("A CONFIRMAR: NEC", saida)
        self.assertIn("    fica na versão de outra linha (3): app-1.2: NEC-631 NEC-632 NEC-633\n", saida)
        saida, _ = self.plano("--trocar", "NEC-630", "NEC-631", "NEC-632", "NEC-633")
        self.assertIn("    aprovado, fica na versão que já tem (1): app-1.2: NEC-630\n", saida)


class CitadoOuMexido(ComClones):
    def mexidas(self, assunto, corpo=""):
        with self.falso:
            return preparar.chaves_mexidas(assunto, corpo)

    def shas(self, repo):
        return subprocess.run(["git", "-C", repo, "log", "-1", "--format=%h"], capture_output=True, text=True, check=True).stdout.strip()

    def patches(self):
        return [c[1] for c in self.falso.escritas() if c[0] == "PATCH"]

    def test_assunto_e_item_do_corpo_contam_como_trabalho(self):
        for assunto, corpo, esperadas in (
                ("fix(NEC-31325): anexo (NEC-31326)", "", {"NEC-31325", "NEC-31326"}),
                ("Merge branch 'fix/NEC-701-tela' into alpha", "", {"NEC-701"}),
                ("Merged in ajuste (pull request #17)", "fix (DEL-2111): indexação\n\nvista no DEL-2112", {"DEL-2111"}),
                ("fix(DEL-2845): Ficha em dia", "- DEL-3079: usa o responsável\n  regra da Fila\n- DEL-3080: GET\n* **DEL-3082:** 7 dias",
                 {"DEL-2845", "DEL-3079", "DEL-3080", "DEL-3082"}),
                ("feat: quadros", "DEL-2075, DEL-2076: filtro\nDEL-1777 (parte do front): confirmação", {"DEL-2075", "DEL-2076", "DEL-1777"}),
                ("feat: squash", "- fix(DEL-2653): ligação\n- feat(talk): extrato", {"DEL-2653"}),
                ("fix: ranking", "O gestor vê o time.\n\nDEL-2257 DEL-2258\n\nClaude-Session: x", {"DEL-2257", "DEL-2258"})):
            with self.subTest(assunto):
                self.assertEqual(self.mexidas(assunto, corpo), esperadas)

    def test_mencao_no_meio_do_texto_ou_linha_quebrada_nao_conta(self):
        for corpo in ("(watch incluído no DEL-2559); a anterior ficou de fora.", "A tela cheia usa esse método desde o NEC-23363; a gaveta não",
                      'A regra "abre quem enxerga" (NEC-31302) foi posta', "como o\nNEC-22853, como o TaskFinishFlow. Remove",
                      "tratados em\n  DEL-2051, DEL-2118 e DEL-2180.", "vem da\nDEL-432 e só existe na linha v26.4.011", "o\nDEL-2128 de manter: algo",
                      "igual ao\nDEL-2257", "- lead_score: cargo (NEC-22157)", "Ref: NEC-1", "- PID-2398 trocado por PID-2411"):
            with self.subTest(corpo):
                self.assertEqual(self.mexidas("fix: sem ticket", corpo), set())
        self.assertEqual(self.mexidas("test: rodada", "- NEC-23343 (#7979): obsoleto pelo DEL-2088"), {"NEC-23343"})

    def test_so_citado_fica_fora_do_mapa_com_o_commit_e_sem_gravar(self):
        self.falso.buscas["NEC"] = []
        self.commit(self.crm, "fix(NEC-801): menu\n\nObserva a rota desde o DEL-802, o DEL-803, o DEL-804 e o NEC-805.\n\n- DEL-806: item")
        sha = self.shas(self.crm)
        for chave, estado in (("NEC-801", "Commit feito"), ("DEL-804", "Finalizado"), ("DEL-806", "Novo")):
            no_engage(self.falso, chave, estado)
        self.sobra("DEL-802", "Reprovado")
        na_busca(self.falso, "DEL-803", "Em teste")
        self.pr(5, "NEC-805 fix: em PR")
        no_engage(self.falso, "NEC-805", "Novo")
        saida, _ = self.plano()
        self.assertIn("  Entra (2):\n    código no ramo de teste, ainda sem tag (2): DEL-806 NEC-801\n", saida)
        self.assertIn("  Fica fora (4):\n    pendente, só PR aberto (1): nectarcrm: NEC-805 (PR #5)\n"
                      f"    só citado (3): nectarcrm: DEL-802 (commit {sha}) DEL-803 (commit {sha}) DEL-804 (commit {sha})\n", saida)
        self.rodar()
        self.assertEqual(sorted(self.patches()), ["issues/DEL-806", "issues/NEC-801"])

    def test_citado_num_projeto_e_mexido_em_outro_entra(self):
        self.falso.buscas["NEC"] = []
        self.commit(self.crm, "fix: sem ticket\n\nVem do DEL-810.")
        bi = self.servico_com_a_tag_da_anterior("chore: antigo")
        self.commit(bi, "DEL-810 fix: no BI")
        no_engage(self.falso, "DEL-810", "Commit feito")
        saida, _ = self.plano()
        self.assertIn("  Entra (1):\n    código no ramo de teste, ainda sem tag (1): DEL-810\n  Fica fora (0):\n", saida)

    def test_so_citado_pela_chave_antiga_aparece_com_a_atual(self):
        self.falso.buscas["NEC"] = []
        self.commit(self.crm, "fix: sem ticket\n\nVem do NEC-31099.")
        saida, _ = self.plano()
        self.assertIn(f"    só citado (1): nectarcrm: DEL-2594 (como NEC-31099, commit {self.shas(self.crm)})\n", saida)

class ChaveAntigaDoProjeto(ComClones):
    def setUp(self):
        super().setUp()
        self.falso.buscas["NEC"] = []

    def test_commit_com_a_chave_antiga_poe_o_ticket_atual_na_versao(self):
        na_busca(self.falso, "NEC-901", "Apto para teste")
        no_engage(self.falso, "NEC-902", "Reprovado")
        self.commit(self.crm, "WEB-901 fix: antes da troca de chave")
        self.commit(self.crm, "NEC-901 fix: depois da troca de chave")
        self.commit(self.crm, "fix: squash\n\n- web-902: item")
        saida, _ = self.plano()
        self.assertIn("  Entra (2):\n    código no ramo de teste, ainda sem tag (2): NEC-901 NEC-902\n  Fica fora (0):\n", saida)
        self.assertIn("  NEC-901  nectarcrm (commit)  Ticket NEC-901\n", saida)
        self.assertNotIn("WEB-", saida)
        self.rodar()
        self.assertEqual(sorted(c[1] for c in self.falso.escritas() if c[0] == "PATCH"), ["issues/NEC-901", "issues/NEC-902"])

    def test_chave_antiga_em_tag_publicada_hotfix_pr_e_citacao(self):
        self.commit(self.crm, "WEB-910 fix: publicado")
        self.git(self.crm, "tag", "v26.4.017")
        self.commit(self.crm, "WEB-911 fix: saiu no hotfix")
        self.git(self.crm, "tag", "v26.4.017.1")
        self.commit(self.crm, "fix: sem ticket\n\nVem do WEB-913.")
        for chave in ("NEC-910", "NEC-911", "NEC-913"):
            na_busca(self.falso, chave, "Em teste")
        no_engage(self.falso, "NEC-912", "Novo")
        self.pr(4, "WEB-912 fix: em PR")
        saida, _ = self.plano(versao="v26.4.018")
        self.assertIn("  Entra (0):\n  Fica fora (4):\n", saida)
        self.assertIn("    código já publicado, validação pendente (1): v26.4.017: NEC-910\n", saida)
        self.assertIn("    código já saiu em hotfix, sem commit novo (1): v26.4.017.1: NEC-911\n", saida)
        self.assertIn("    pendente, só PR aberto (1): nectarcrm: NEC-912 (PR #4)\n", saida)
        self.assertRegex(saida, r"    só citado \(1\): nectarcrm: NEC-913 \(commit \w+\)\n")

    def test_pedidos_de_quem_acionou_aceitam_a_chave_antiga(self):
        for chave in ("NEC-920", "NEC-921", "NEC-922"):
            na_busca(self.falso, chave, "Reprovado", versao="app-1.2")
            self.commit(self.crm, f"{chave} fix: algo")
        saida, _ = self.plano("--trocar", "WEB-920", "--manter", "WEB-921", sem_ticket="WEB-922")
        self.assertNotIn("A CONFIRMAR", saida)
        self.assertIn("ainda sem tag (1): NEC-920\n", saida)
        self.assertIn("    fica na versão de outra linha (1): app-1.2: NEC-921\n", saida)
        self.assertIn("    fora a pedido (SEM_TICKET) (1): NEC-922\n", saida)


class VersaoQueNaoTroca(ComClones):
    def setUp(self):
        super().setUp()
        self.falso.buscas["NEC"] = []
        for n in ("017", "018", "019"):
            self.commit(self.crm, f"chore: bump versao para v26.4.{n}")
            self.git(self.crm, "tag", f"v26.4.{n}")

    def com_commit(self, chave, estado, versao=None):
        na_busca(self.falso, chave, estado, versao)
        self.commit(self.crm, f"{chave} fix: commit novo")

    def test_so_as_duas_principais_anteriores_trocam(self):
        for n, versao in enumerate(("v26.4.017", "v26.4.017.3", "vue26.4.015", "v26.4.18", "v26.4.018.2", "vue26.4.019")):
            self.com_commit(f"NEC-83{n}", "Reprovado", versao)
        for extras in ((), ("--trocar", "NEC-830", "NEC-831", "NEC-832")):
            saida, _ = self.plano(*extras, versao="v26.4.020")
            self.assertIn("    código no ramo de teste, ainda sem tag (3): NEC-833 NEC-834 NEC-835\n", saida)
            self.assertIn("  Fica fora (3):\n    versão de mais de duas atrás, não troca nem com commit novo (3): "
                          "vue26.4.015: NEC-832 · v26.4.017: NEC-830 · v26.4.017.3: NEC-831\n", saida)

    def test_na_virada_do_trimestre_conta_pelas_tags(self):
        self.com_commit("NEC-840", "Reprovado", "v26.4.017")
        self.com_commit("NEC-841", "Reprovado", "v26.4.018")
        saida, _ = self.plano(versao="v27.1.001")
        self.assertIn("ainda sem tag (1): NEC-841\n", saida)
        self.assertIn("não troca nem com commit novo (1): v26.4.017: NEC-840\n", saida)

    def test_aprovado_e_encerrado_com_versao_nao_trocam_e_aprovado_sem_versao_entra(self):
        self.com_commit("NEC-850", "Aprovado", "v26.4.019")
        self.com_commit("NEC-851", "Aprovado", "vue26.4.019")
        self.com_commit("NEC-852", "Aprovado")
        self.com_commit("NEC-853", "Reprovado", "v26.4.019")
        encerrados = ("Cancelado", "Done", "Duplicado", "Finalizado")
        for n, estado in enumerate(encerrados):
            no_engage(self.falso, f"NEC-86{n}", estado, "v26.4.019")
            self.commit(self.crm, f"NEC-86{n} fix: commit novo")
        saida, _ = self.plano("--trocar", "NEC-850", "NEC-851", versao="v26.4.020")
        self.assertIn("    código no ramo de teste, ainda sem tag (2): NEC-852 NEC-853\n", saida)
        self.assertIn("    aprovado, fica na versão que já tem (2): vue26.4.019: NEC-851 · v26.4.019: NEC-850\n", saida)
        self.assertIn("    com código, mas encerrado (4): Cancelado: NEC-860 · Done: NEC-861 · Duplicado: NEC-862 · Finalizado: NEC-863\n", saida)
        self.rodar(versao="v26.4.020")
        self.assertEqual(sorted(c[1] for c in self.falso.escritas() if c[0] == "PATCH"), ["issues/NEC-852", "issues/NEC-853"])


BUILD_CRM, BUILD_BI, BUILD_IA = "NectarCrm_Qa_DeployToQa2OnDocker", "NectarBiService_DockerImage", "Resources_NectarAi_Pipeline"


class AmbienteDeTeste(ComClones):
    def setUp(self):
        super().setUp()
        self.falso.buscas["NEC"] = []
        self.tc = self.falso.teamcity

    def ponta(self, repo):
        return subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def test_plano_mostra_a_revisao_o_que_falta_e_o_que_a_ultima_build_fez(self):
        no_engage(self.falso, "NEC-701", "Novo")
        no_engage(self.falso, "NEC-702", "Novo")
        self.commit(self.crm, "NEC-701 fix: publicado")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        no_ambiente = self.ponta(self.crm)[:10]
        self.commit(self.crm, "chore: bump versao para 26.4.017")
        self.commit(self.crm, "NEC-702 fix: depois da build")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), status="FAILURE", texto="Snapshot dependency failed", ambiente="")
        saida, _ = self.plano()
        self.assertIn(f"  nectarcrm: em {no_ambiente} (build alpha-1, 24/12 10:01); faltam 1 commit(s) de origin/alpha; "
                      "build alpha-2 falhou em 24/12 10:02: Snapshot dependency failed\n"
                      "    tickets da versão com commit fora (1): NEC-702\n", saida)
        self.assertIn("Entram (2):", saida)
        self.assertTrue(all(p.get_method() == "GET" for p in self.tc.pedidos))

    def test_deploy_da_alpha_em_outro_ambiente_nao_conta(self):
        antes = self.ponta(self.crm)
        self.tc.build(BUILD_CRM, "alpha", antes, ambiente="")
        self.commit(self.crm, "NEC-703 fix: só no ariane")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="ariane")
        saida, _ = self.plano()
        self.assertIn(f"  nectarcrm: em {antes[:10]} (build alpha-1, 24/12 10:01); faltam 1 commit(s) de origin/alpha\n", saida)

    def test_build_que_publicou_imagem_escolhida_nao_diz_a_revisao(self):
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="", versao="v26.4.015")
        saida, _ = self.plano()
        self.assertIn("  nectarcrm: NÃO CONFERIDO: a build alpha-1 publicou a imagem v26.4.015, não a ponta de alpha\n", saida)

    def test_teamcity_fora_do_ar_ou_recusando_nao_trava(self):
        self.commit(self.crm, "fix: algo")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        for falha, motivo in ((erro_http("x", 401, {}), "TeamCity respondeu HTTP 401"),
                              (urllib.error.URLError("sem rede"), "TeamCity não respondeu (sem rede)"),
                              (TimeoutError(), "TeamCity não respondeu"),
                              (ValueError("Invalid header value b'Bearer token-do-teamcity'"), "TeamCity devolveu uma resposta que não dá para ler")):
            self.tc.erro = falha
            saida, erro = self.plano()
            self.assertIn(f"  nectarcrm: NÃO CONFERIDO: {motivo}\n", saida)
            self.assertNotIn("token-do-teamcity", saida + erro)
        self.tc.erro = None
        saida, _ = self.plano()
        self.assertIn("; nada falta\n", saida)

    def test_sem_token_do_teamcity_nao_confere(self):
        with mock.patch.dict("engage_falso.AMBIENTE", {"TEAMCITY_TOKEN": ""}):
            saida, _ = self.plano()
        self.assertIn("  nectarcrm: NÃO CONFERIDO: sem TEAMCITY_TOKEN no ambiente nem TEAMCITY_RUN_TOKEN em /nao/existe\n", saida)
        self.assertEqual(self.tc.pedidos, [])

    def test_token_do_teamcity_vem_do_arquivo_quando_falta_no_ambiente(self):
        arquivo = os.path.join(self.pasta, "teamcity.env")
        with open(arquivo, "w") as f:
            f.write("export TEAMCITY_RUN_TOKEN='do-arquivo'\n")
        with mock.patch.dict("engage_falso.AMBIENTE", {"TEAMCITY_TOKEN": "", "TEAMCITY_ENV": arquivo}):
            self.plano()
        self.assertEqual(self.tc.pedidos[0].get_header("Authorization"), "Bearer do-arquivo")

    def bi_com_commit(self):
        bi = self.clone("sparknectarbi")
        self.commit(bi, "chore: antigo")
        self.git(bi, "tag", "v26.4.016")
        self.commit(bi, "fix: no BI")
        return bi

    def test_cada_repo_e_conferido_na_sua_revisao(self):
        bi = self.bi_com_commit()
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        self.tc.build(BUILD_BI, "alpha", self.ponta(bi))
        self.commit(self.crm, "fix: no CRM")
        saida, _ = self.plano()
        self.assertRegex(saida, r"  nectarcrm: em \w+ \(build alpha-1, .*\); faltam 1 commit\(s\) de origin/alpha\n")
        self.assertRegex(saida, r"  sparknectarbi: em \w+ \(build alpha-2, .*\); nada falta\n")

    def test_repo_sem_build_mapeada_nao_e_conferido_e_a_variavel_pula_so_ele(self):
        self.bi_com_commit()
        saida, _ = self.plano(bi="entra BI3 build=nenhuma")
        self.assertIn("  sparknectarbi: NÃO CONFERIDO: sem build de teste mapeada\n", saida)
        saida, _ = self.plano(bi="entra BI3 build=nenhuma", SEM_CONFERIR_AMBIENTE="sparknectarbi")
        self.assertIn("  sparknectarbi: NÃO CONFERIDO: conferência pulada (SEM_CONFERIR_AMBIENTE)\n", saida)
        self.assertIn("  nectarcrm: NÃO CONFERIDO: nenhuma build com sucesso", saida)

    def test_build_do_conf_troca_a_padrao_e_nao_entra_no_rotulo(self):
        bi = self.bi_com_commit()
        self.tc.build("Outra_Build", "alpha", self.ponta(bi))
        saida, _ = self.plano(bi="entra BI3 build=Outra_Build")
        self.assertIn(f"  sparknectarbi: em {self.ponta(bi)[:10]} (build alpha-1,", saida)
        self.assertIn("Serviços na versão: BI3\n", saida)

    def test_tag_propria_que_foi_para_a_alpha_conta_e_a_que_nao_foi_nao(self):
        ai = self.clone("nectar-ai")
        self.commit(ai, "feat: publicado")
        self.git(ai, "tag", "-a", "ai-v2026.2.026.100", "-m", "publicado")
        self.git(ai, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.tc.build(BUILD_IA, "alpha", self.ponta(ai), deploy_ambiente="auto")
        self.git(ai, "commit", "-q", "--allow-empty", "-m", "fix: só na master")
        self.git(ai, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.tc.build(BUILD_IA, "ai-v2026.2.026.101", self.ponta(ai), texto="alpha não atualizada: motivo", deploy_ambiente="auto")
        saida, _ = self.plano(nectar_ai=TAG_PROPRIA_NO_CONF)
        self.assertIn("(build alpha-1, 24/12 10:01); faltam 1 commit(s) de origin/alpha e origin/master\n", saida)
        self.tc.build(BUILD_IA, "ai-v2026.2.026.101", self.ponta(ai), deploy_ambiente="auto")
        saida, _ = self.plano(nectar_ai=TAG_PROPRIA_NO_CONF)
        self.assertIn("(build ai-v2026.2.026.101-3, 24/12 10:03); nada falta\n", saida)


if __name__ == "__main__":
    unittest.main()
