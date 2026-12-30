import argparse, contextlib, copy, datetime, io, json, os, re, subprocess, tempfile, unittest, urllib.error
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
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017"), ["WEB", "PID"])
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.016"), [])

    def test_aptos_dentro_da_janela_com_descricao_e_comentarios(self):
        with EngageFalso() as falso:
            aptos = preparar.aptos_do_engage(HOJE)
            self.assertEqual([i["idReadable"] for i in aptos], ["WEB-31149", "WEB-31102", "WEB-19833", "WEB-22851"])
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
        self.assertEqual(sorted(sobras), ["WEB-23087", "WEB-31101", "WEB-31144"])
        self.assertEqual(sobras["WEB-31144"][1], "sobra da v26.4.016 (Novo)")

    def test_sobra_duplicada_conta_como_encerrada(self):
        with EngageFalso() as falso:
            next(i for i in falso.buscas["WEB"] if i["key"] == "WEB-31144")["state"] = {"name": "Duplicado"}
            sobras = preparar.sobras_da_anterior("v26.4.016")
        self.assertEqual(sorted(sobras), ["WEB-23087", "WEB-31101"])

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
            self.assertEqual(preparar.projetos_da_versao(), ["WEB", "DEL"])
            os.environ["PREPARAR_PROJETOS"] = "WEB, CX"
            self.assertEqual(preparar.projetos_da_versao(), ["WEB", "CX"])

    def test_chaves_citadas_deixam_ruido_e_mantem_projeto_que_o_engage_nao_tem(self):
        with EngageFalso():
            self.assertEqual(preparar.chaves_citadas("fix/web-31 DEL-2 em UTF-8, SHA-256, PRD-12 e IN-7; passo-3"),
                             {"WEB-31", "DEL-2", "PRD-12", "IN-7"})


class GravacaoDoPreparo(unittest.TestCase):
    def test_valor_compartilhado_entre_os_projetos_nao_derruba_a_gravacao(self):
        por_id = {"WEB-31149": ticket_web("WEB-31149")}
        with EngageFalso() as falso:
            falso.compartilhar_valores("WEB", "PID", "DEL")
            faltam = preparar.projetos_sem_o_valor("v26.4.017", ["DEL"])
            pid = preparar.gravar_no_engage("v26.4.017", faltam, ["WEB-31149"], por_id, [], "Versão - 21/12", "d")
            self.assertEqual(faltam, ["WEB", "PID", "DEL"])
            self.assertEqual(pid, "PID-9001")
            self.assertIn("issues/WEB-31149", [c[1] for c in falso.escritas()])

    def test_valor_faltando_sem_admin_sai_com_5_e_nao_grava_ticket(self):
        por_id = {"WEB-31102": ticket_web("WEB-31102", "v26.4.016")}
        with EngageFalso(sem_admin=True) as falso:
            codigo, mensagem = saida_de(preparar.gravar_no_engage, "v26.4.017", ["WEB", "PID"], ["WEB-31102"],
                                        por_id, [], "Versão - 21/12", "--- Insider ---")
            self.assertEqual(codigo, 5)
            self.assertIn("WEB, PID", mensagem)
            self.assertEqual({c[1].split("/")[0] for c in falso.escritas()}, {"fields"})

    def test_grava_versao_e_cria_ticket_de_versao(self):
        por_id = {"WEB-31102": ticket_web("WEB-31102", "v26.4.016", "Aprovado"),
                  "WEB-31149": ticket_web("WEB-31149")}
        with EngageFalso() as falso:
            pid = preparar.gravar_no_engage("v26.4.017", ["WEB", "PID"], ["WEB-31102", "WEB-31149"], por_id, [],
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
            preparar.gravar_no_engage("v26.4.017", ["WEB", "PID"], ["WEB-31144"], por_id, [], "Versão - 21/12", "d")
            alteracoes = [c for c in falso.escritas() if c[0] == "PATCH" and "assigneeId" in (c[3] or {})]
            self.assertEqual([c[1] for c in alteracoes], ["issues/WEB-31144"])
            self.assertEqual(alteracoes[0][3]["assigneeId"], "6b0f6d90ba28e44feb156c79")
            self.assertEqual(falso._detalhe("WEB-31144")["assignee"]["name"], "Claude Bot")

    def test_so_novo_sem_responsavel_e_sem_tag_de_espera_vai_para_o_bot(self):
        with EngageFalso():
            sobras = {i: issue for i, (issue, _) in preparar.sobras_da_anterior("v26.4.016").items()}
        self.assertTrue(preparar.vai_para_o_bot("WEB-31144", sobras["WEB-31144"]))
        self.assertFalse(preparar.vai_para_o_bot("WEB-31101", sobras["WEB-31101"]))
        self.assertFalse(preparar.vai_para_o_bot("WEB-23087", sobras["WEB-23087"]))
        novo = copy.deepcopy(sobras["WEB-31144"])
        self.assertFalse(preparar.vai_para_o_bot("DEL-1", novo))
        self.assertFalse(preparar.vai_para_o_bot("WEB-31144", {**novo, "tipo": "tarefa"}))
        self.assertFalse(preparar.vai_para_o_bot("WEB-31144", {**novo, "tags": ["Backlog"]}))
        self.assertFalse(preparar.vai_para_o_bot("WEB-31144", {**novo, "responsavel": "Pessoa 2"}))

    def test_responsavel_que_apareceu_depois_da_busca_nao_e_trocado(self):
        with EngageFalso() as falso:
            falso._detalhe("WEB-31144")["assignee"] = {"id": "x", "name": "Pessoa 2"}
            sobras = preparar.sobras_da_anterior("v26.4.016")
            por_id = {i: issue for i, (issue, _) in sobras.items()}
            preparar.gravar_no_engage("v26.4.017", ["WEB", "PID"], ["WEB-31144"], por_id, [], "Versão - 21/12", "d")
            self.assertFalse([c for c in falso.escritas() if c[0] == "PATCH" and "assigneeId" in (c[3] or {})])

    def test_ticket_que_ja_tem_a_versao_nao_recebe_patch(self):
        por_id = {"WEB-31102": ticket_web("WEB-31102", "v26.4.016", "Aprovado")}
        with EngageFalso() as falso:
            existente = preparar.ticket_de_versao("v26.4.016")
            preparar.gravar_no_engage("v26.4.016", [], ["WEB-31102"], por_id, existente, "Versão - 16/12",
                                      existente[0]["description"])
            self.assertEqual(falso.escritas(), [])

    def test_rodar_de_novo_nao_grava_de_novo(self):
        with EngageFalso() as falso:
            por_id = {"WEB-31149": ticket_web("WEB-31149")}
            preparar.gravar_no_engage("v26.4.017", ["WEB", "PID"], ["WEB-31149"], por_id, [], "Versão - 21/12", "d")
            antes = len(falso.escritas())
            falso.buscas["PID"].append({"key": "PID-9001", "title": "Versão - 21/12", "state": {"name": "Novo"},
                                        "fieldValues": [{"name": "Versão", "value": "v26.4.017"}],
                                        "updatedAt": "2026-12-21T12:00:00Z"})
            falso._detalhe("PID-9001")["description"] = "d"
            existente = preparar.ticket_de_versao("v26.4.017")
            ainda = preparar.projetos_sem_o_valor("v26.4.017")
            preparar.gravar_no_engage("v26.4.017", ainda, ["WEB-31149"], {"WEB-31149": ticket_web("WEB-31149")},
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


ID_CLAUDE_BOT = "6b0f6d90ba28e44feb156c79"
ID_APTO_WEB = "6b231391d2de693f938cc64c"
ID_AMBIENTE_WEB, ID_ALPHA_WEB = "6b231393d2de693f938ccd94", "6b231393d2de693f938ccd9c"
ID_VERSAO_WEB, ID_V016_WEB = "6b231396d2de693f938cd9da", "6b231396d2de693f938cdb4b"
ID_PROJETO_WEB, ID_BUGFIX_WEB = "6b231392d2de693f938cc6d1", "6b231392d2de693f938cc6de"
ID_APLICACAO_WEB, ID_APLICACAO_WEB_WEB = "6b231397d2de693f938cde6c", "6b231397d2de693f938cde72"
MATERIAL = [{"repo": "nectarcrm", "sha": "aaa1111", "assunto": "fix: filtro da listagem", "arquivos": []},
            {"repo": "nectarcrm", "sha": "bbb2222", "assunto": "fix: modal de tarefa", "arquivos": []}]


def agrupamento(pasta, *secoes):
    caminho = os.path.join(pasta, "outros.json")
    with open(caminho, "w") as f:
        json.dump({"tickets": [{"secoes": [{"nome": nome, "itens": [{"testar": testar, "commits": [sha]}]}]}
                               for nome, testar, sha in secoes]}, f)
    return argparse.Namespace(outros=caminho, versao="v26.4.016", trocar=[], manter=[])


def outros_ajustes_no_web(falso, chave, titulo, descricao):
    falso.buscas["WEB"].append({"key": chave, "title": titulo, "state": {"name": "Apto para teste"},
                                "fieldValues": [{"name": "Versão", "value": "v26.4.016"}],
                                "updatedAt": "2026-12-21T12:00:00Z"})
    falso._detalhe(chave)["description"] = descricao


PULADO = {"nectarcrm": {"pulado": True, "motivo": "pulada"}}


def rodar_outros(a, material, gravar, **kwargs):
    saida = io.StringIO()
    with contextlib.redirect_stdout(saida):
        preparar.outros(a, material, gravar, PULADO, **kwargs)
    return saida.getvalue()


class OutrosAjustes(unittest.TestCase):
    def test_cria_no_web_atualiza_o_de_mesmo_titulo_e_aponta_o_que_sobrou(self):
        with tempfile.TemporaryDirectory() as pasta, EngageFalso() as falso:
            outros_ajustes_no_web(falso, "WEB-25163", "Outros ajustes - Contatos", "antiga")
            outros_ajustes_no_web(falso, "WEB-25164", "Outros ajustes - Produtos", "antiga")
            a = agrupamento(pasta, ("Contatos", "Listar contatos", "aaa1111"), ("Tarefas", "Abrir modal de tarefa", "bbb2222"))
            saida = rodar_outros(a, MATERIAL, gravar=True)
            escritas = falso.escritas()
        self.assertEqual([(c[0], c[1]) for c in escritas], [("PATCH", "issues/WEB-25163"), ("POST", "projects/WEB/issues")])
        self.assertIn("**Contatos**\n- Listar contatos\n\nCommits: nectarcrm aaa1111\n", escritas[0][3]["description"])
        corpo = escritas[1][3]
        self.assertEqual({k: v for k, v in corpo.items() if k != "description"},
                         {"title": "Outros ajustes - Tarefas", "type": "bug", "priority": "baixa",
                          "assigneeId": ID_CLAUDE_BOT, "stateId": ID_APTO_WEB,
                          "fields": {ID_PROJETO_WEB: ID_BUGFIX_WEB, ID_APLICACAO_WEB: ID_APLICACAO_WEB_WEB,
                                     ID_AMBIENTE_WEB: ID_ALPHA_WEB, ID_VERSAO_WEB: ID_V016_WEB}})
        self.assertTrue(corpo["description"].startswith("Ajustes da v26.4.016 sem ticket próprio na versão."))
        self.assertIn("SOBROU: WEB-25164 (Outros ajustes - Produtos)", saida)
        self.assertIn("Outros ajustes: WEB-25163 WEB-9001", saida)

    def test_rodar_de_novo_com_a_mesma_descricao_nao_grava(self):
        with tempfile.TemporaryDirectory() as pasta, EngageFalso() as falso:
            a = agrupamento(pasta, ("Contatos", "Listar contatos", "aaa1111"), ("Tarefas", "Abrir modal de tarefa", "bbb2222"))
            rodar_outros(a, MATERIAL, gravar=True)
            descricoes = {c[3]["title"]: c[3]["description"] for c in falso.escritas()}
            for n, (titulo, descricao) in enumerate(sorted(descricoes.items())):
                outros_ajustes_no_web(falso, f"WEB-900{n + 1}", titulo, descricao)
            antes = len(falso.escritas())
            rodar_outros(a, MATERIAL, gravar=True)
            self.assertEqual(len(falso.escritas()), antes)

    def test_plano_nao_grava(self):
        with tempfile.TemporaryDirectory() as pasta, EngageFalso() as falso:
            outros_ajustes_no_web(falso, "WEB-25163", "Outros ajustes - Contatos", "antiga")
            a = agrupamento(pasta, ("Contatos", "Listar contatos", "aaa1111"), ("Tarefas", "Abrir modal de tarefa", "bbb2222"))
            saida = rodar_outros(a, MATERIAL, gravar=False)
            self.assertEqual(falso.escritas(), [])
        self.assertIn("WEB-25163: Outros ajustes - Contatos (1 itens)", saida)
        self.assertIn("criar: Outros ajustes - Tarefas (1 itens)", saida)

    def test_valor_do_campo_obrigatorio_fora_da_lista_sai_com_4_sem_criar(self):
        with tempfile.TemporaryDirectory() as pasta, EngageFalso() as falso:
            campo = next(f for f in falso.projetos["WEB"]["project"]["fields"] if f["name"] == "Aplicação")
            campo["options"] = [o for o in campo["options"] if o["name"] != "WEB"]
            a = agrupamento(pasta, ("Tarefas", "Abrir modal de tarefa", "bbb2222"))
            with contextlib.redirect_stdout(io.StringIO()):
                codigo, erro = saida_de(preparar.outros, a, MATERIAL[1:], True, PULADO)
            self.assertEqual(falso.escritas(), [])
        self.assertEqual(codigo, 4)
        self.assertIn("Aplicação do projeto WEB não tem o valor WEB", erro)

    def test_sem_o_valor_da_versao_nem_busca(self):
        with tempfile.TemporaryDirectory() as pasta, EngageFalso() as falso:
            a = agrupamento(pasta, ("Contatos", "Listar contatos", "aaa1111"), ("Tarefas", "Abrir modal de tarefa", "bbb2222"))
            rodar_outros(a, MATERIAL, gravar=False, tem_valor=False)
            self.assertFalse([c for c in falso.chamadas if c[1].endswith("/issues")])


class TicketsCitadosNoCodigo(unittest.TestCase):
    def test_chave_antiga_citada_no_commit_acha_o_ticket_no_projeto_novo(self):
        por_id = {"WEB-31102": ticket_web("WEB-31102")}
        with EngageFalso() as falso:
            achados, fora = preparar.tickets_citados({"WEB-31099", "WEB-31102", "WEB-404404", "IN-2389"}, por_id)
            self.assertEqual(falso.escritas(), [])
            self.assertNotIn("issues/WEB-31102", falso.caminhos())
            self.assertNotIn("issues/IN-2389", falso.caminhos())
        self.assertEqual(list(achados), ["WEB-31099"])
        self.assertEqual(achados["WEB-31099"]["idReadable"], "DEL-2594")
        self.assertEqual(preparar.campo(achados["WEB-31099"], "State"), "Apto para teste")
        self.assertEqual(fora, {preparar.FORA_NAO_ACHADO: {"": {"WEB-404404", "IN-2389"}}})

    def test_chave_antiga_de_ticket_que_a_busca_ja_trouxe_tambem_conta(self):
        do_del = ticket_web("DEL-2594")
        with EngageFalso():
            achados, fora = preparar.tickets_citados({"WEB-31099"}, {"DEL-2594": do_del})
        self.assertIs(achados["WEB-31099"], do_del)
        self.assertEqual(fora, {})

    def test_qualquer_estado_nao_encerrado_entra_e_encerrado_nao(self):
        abertos = ("Novo", "Em desenvolvimento", "Commit feito", "Em teste", "Aprovado", "Reprovado", "Pausado")
        encerrados = ("Finalizado", "Cancelado", "Duplicado", "Done")
        citados = {f"WEB-{100 + n}" for n in range(len(abertos + encerrados))}
        with EngageFalso() as falso:
            for n, estado in enumerate(abertos + encerrados):
                no_engage(falso, f"WEB-{100 + n}", estado)
            achados, fora = preparar.tickets_citados(citados, {})
        self.assertEqual([preparar.campo(t, "State") for t in achados.values()], list(abertos))
        self.assertEqual(fora, {preparar.FORA_ENCERRADO: {e: {f"WEB-{107 + n}"} for n, e in enumerate(encerrados)}})

    def test_ticket_movido_e_encerrado_fica_fora_com_as_duas_chaves(self):
        with EngageFalso() as falso:
            falso.detalhes["WEB-31099"] = copy.deepcopy(falso.detalhes["DEL-2594"])
            falso.detalhes["WEB-31099"]["state"] = {"name": "Finalizado"}
            self.assertEqual(preparar.tickets_citados({"WEB-31099"}, {}),
                             ({}, {preparar.FORA_ENCERRADO: {"Finalizado": {"WEB-31099 (hoje DEL-2594)"}}}))

    def test_ticket_movido_para_projeto_sem_o_campo_versao_fica_fora(self):
        with EngageFalso() as falso:
            no_engage(falso, "FI-12", "Commit feito", citado="WEB-777")
            achados, fora = preparar.tickets_citados({"WEB-777"}, {})
        self.assertEqual(achados, {})
        self.assertEqual(fora, {preparar.FORA_SEM_CAMPO: {"": {"WEB-777 (hoje FI-12)"}}})

    def test_ticket_citado_de_projeto_sem_o_campo_versao_fica_fora_sem_consulta(self):
        with EngageFalso() as falso:
            achados, fora = preparar.tickets_citados({"FI-12"}, {})
            self.assertNotIn("issues/FI-12", falso.caminhos())
        self.assertEqual(achados, {})
        self.assertEqual(fora, {preparar.FORA_SEM_CAMPO: {"": {"FI-12"}}})

    def test_projeto_fora_do_preparar_projetos_fica_no_mapa(self):
        with EngageFalso(), mock.patch.dict(os.environ, {"PREPARAR_PROJETOS": "WEB"}):
            achados, fora = preparar.tickets_citados({"DEL-2594"}, {})
        self.assertEqual((achados, fora), ({}, {preparar.FORA_DO_PEDIDO: {"": {"DEL-2594"}}}))

    def test_ticket_que_virou_pid_nao_troca_de_versao(self):
        with EngageFalso() as falso:
            no_engage(falso, "PID-50", "Commit feito", citado="WEB-778")
            achados, fora = preparar.tickets_citados({"WEB-778"}, {})
        self.assertEqual(achados, {})
        self.assertEqual(fora, {preparar.FORA_PID: {"": {"WEB-778 (hoje PID-50)"}}})

    def test_novo_que_entrou_pelo_codigo_nao_vai_para_o_bot(self):
        with EngageFalso() as falso:
            no_engage(falso, "WEB-500", "Novo")
            achados, _ = preparar.tickets_citados({"WEB-500"}, {})
        self.assertFalse(preparar.vai_para_o_bot("WEB-500", achados["WEB-500"]))

    def test_valor_da_versao_tambem_no_projeto_novo(self):
        with EngageFalso():
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017", ["DEL"]), ["WEB", "PID", "DEL"])
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017", ["FI"]), ["WEB", "PID"])


class TicketForaAPedido(unittest.TestCase):
    def preparar_com(self, falso, sem_ticket):
        for k in ("WEB", "PID"):
            falso._campo(k, "Versão")["options"].append({"id": f"v017-{k}", "name": "v26.4.017", "color": None})
        movidos, _ = preparar.tickets_citados({"WEB-31099"}, {})
        por_id = {"WEB-31149": ticket_web("WEB-31149"), **{m["idReadable"]: m for m in movidos.values()}}
        with mock.patch.dict(os.environ, {"SEM_TICKET": sem_ticket}):
            entram, a_pedido = preparar.separar_a_pedido(["DEL-2594", "WEB-31149"])
        extras = sorted({i.split("-")[0] for i in entram})
        faltam = preparar.projetos_sem_o_valor("v26.4.017", extras)
        return entram, a_pedido, faltam, por_id

    def test_ticket_movido_sem_o_valor_no_projeto_fica_fora_sem_saida_5_nem_patch(self):
        with EngageFalso(sem_admin=True) as falso:
            entram, a_pedido, faltam, por_id = self.preparar_com(falso, "DEL-2594 DEL-9999")
            pid = preparar.gravar_no_engage("v26.4.017", faltam, entram, por_id, [], "Versão - 21/12", "d")
            caminhos = [c[1] for c in falso.escritas()]
        self.assertEqual((entram, a_pedido, faltam), (["WEB-31149"], ["DEL-2594"], []))
        self.assertEqual(pid, "PID-9001")
        self.assertNotIn("issues/DEL-2594", caminhos)
        self.assertIn("issues/WEB-31149", caminhos)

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
        for chave, estado in (("WEB-601", "Commit feito"), ("WEB-602", "Reprovado"), ("WEB-603", "Finalizado"),
                              ("WEB-604", "Em desenvolvimento")):
            no_engage(self.falso, chave, estado)
        na_busca(self.falso, "WEB-605", "Aprovado")
        self.commit(self.crm, "WEB-604 fix: na alpha")
        self.commit(self.crm, "WEB-603 fix: encerrado na alpha")
        for n, chave in enumerate(("WEB-601", "WEB-602", "WEB-603", "WEB-605", "WEB-404404")):
            self.pr(n + 1, f"{chave} fix: algo")
        saida, _ = self.plano()
        self.assertEqual(re.findall(r"^  (WEB-6\d\d)  ", saida, re.M), ["WEB-604"])
        self.assertIn("  WEB-604  nectarcrm (commit)  Ticket WEB-604", saida)
        self.assertIn("    código no ramo de teste, ainda sem tag (1): WEB-604\n", saida)
        self.assertIn("    pendente, só PR aberto (3): nectarcrm: WEB-601 (PR #1) WEB-602 (PR #2) WEB-605 (PR #4)\n", saida)
        self.assertIn("    com código, mas encerrado (1): Finalizado: WEB-603\n", saida)
        self.assertIn("    ticket não encontrado no Engage (1): WEB-404404\n", saida)

    def test_todo_projeto_com_o_campo_entra_e_os_sem_o_campo_vao_para_o_mapa(self):
        self.falso.buscas["WEB"] = []
        no_engage(self.falso, "DEL-640", "Reprovado")
        na_busca(self.falso, "DEL-641", "Commit feito")
        for chave in ("DEL-640", "DEL-641", "FI-12", "IN-9"):
            self.commit(self.crm, f"{chave} fix: algo")
        saida, _ = self.plano()
        self.assertIn("  Entra (2):\n    código no ramo de teste, ainda sem tag (2): DEL-640 DEL-641\n", saida)
        self.assertIn("    projeto sem o campo Versão (1): FI-12\n", saida)
        self.assertIn("    ticket não encontrado no Engage (1): IN-9\n", saida)
        self.assertIn("campo Versão: criar em WEB, PID, DEL)", saida)

    def test_pendente_publicado_em_tag_antiga_so_aparece_no_mapa(self):
        self.commit(self.crm, "DEL-650 WEB-651 fix: publicado")
        self.git(self.crm, "tag", "v26.4.016.1")
        self.commit(self.crm, "chore: bump versao para v26.4.017")
        self.git(self.crm, "tag", "v26.4.017")
        self.commit(self.crm, "WEB-653 fix: na principal anterior")
        self.git(self.crm, "tag", "v26.4.018")
        na_busca(self.falso, "DEL-650", "Em teste")
        na_busca(self.falso, "WEB-651", "Aguardando resposta", versao="v26.4.016")
        na_busca(self.falso, "WEB-652", "Commit feito")
        na_busca(self.falso, "WEB-653", "Reprovado")
        na_busca(self.falso, "WEB-654", "Aprovado")
        saida, _ = self.plano(versao="v26.4.019")
        self.assertIn("  Entra (0):\n  Fica fora (3):\n    código já publicado, validação pendente (3): "
                      "v26.4.018: WEB-653 · v26.4.016.1: DEL-650 WEB-651\n", saida)
        self.assertIn("sem versão e sem código achado (1): WEB 1\n", saida)
        self.assertIn("Entram (0):\n", saida)
        self.assertNotIn("WEB-654", saida)

    def test_pendente_do_hotfix_da_anterior_nao_entra_nem_sem_versao_no_campo(self):
        self.falso.buscas["WEB"] = []
        self.git(self.crm, "checkout", "-q", "-b", "hotfix/v26.4.016.1", "v26.4.016")
        self.git(self.crm, "commit", "-q", "--allow-empty", "-m", "DEL-660 WEB-661 WEB-662 fix: urgente")
        self.git(self.crm, "tag", "v26.4.016.1")
        na_busca(self.falso, "DEL-660", "Em teste")
        na_busca(self.falso, "WEB-661", "Em teste", versao="v26.4.015")
        na_busca(self.falso, "WEB-662", "Aprovado")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (2):\n    código já publicado, validação pendente (2): "
                      "v26.4.016.1: DEL-660 WEB-661\n", saida)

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
        self.falso.buscas["WEB"] = []
        self.hotfix_com_conflito(self.crm, "-x")
        self.sobra("DEL-701", "Reprovado")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (1):\n    código já saiu em hotfix, sem commit novo (1): v26.4.016.1: DEL-701\n", saida)
        self.rodar()
        self.assertEqual([c[1] for c in self.falso.escritas() if c[0] == "PATCH"], [])

    def test_commit_do_ticket_depois_do_hotfix_faz_entrar(self):
        self.falso.buscas["WEB"] = []
        self.hotfix_com_conflito(self.crm, "-x")
        self.commit(self.crm, "DEL-701 fix: ajuste depois do hotfix")
        self.sobra("DEL-701", "Reprovado")
        saida, _ = self.plano()
        self.assertIn("  Entra (1):\n    código no ramo de teste, ainda sem tag (1): DEL-701\n  Fica fora (0):\n", saida)

    def test_hotfix_do_servico_fora_do_ramo_e_sem_trailer_conta_como_publicado(self):
        self.falso.buscas["WEB"] = []
        bi = self.servico_com_a_tag_da_anterior("chore: antigo")
        self.hotfix_com_conflito(bi)
        no_engage(self.falso, "DEL-701", "Aprovado")
        saida, _ = self.plano()
        self.assertIn("    código já saiu em hotfix, sem commit novo (1): v26.4.016.1: DEL-701\n", saida)
        self.assertIn("Entram (0):\n", saida)

    def test_hotfix_tagueado_no_proprio_ramo_de_teste_conta_como_publicado(self):
        self.falso.buscas["WEB"] = []
        self.commit(self.crm, "DEL-702 fix: saiu no hotfix")
        self.git(self.crm, "tag", "v26.4.016.1")
        self.commit(self.crm, "DEL-703 fix: depois do hotfix")
        for chave in ("DEL-702", "DEL-703"):
            na_busca(self.falso, chave, "Em teste")
        saida, _ = self.plano()
        self.assertIn("    código no ramo de teste, ainda sem tag (1): DEL-703\n", saida)
        self.assertIn("    código já saiu em hotfix, sem commit novo (1): v26.4.016.1: DEL-702\n", saida)

    def test_merge_so_conta_como_publicado_quando_tudo_que_trouxe_saiu(self):
        self.falso.buscas["WEB"] = []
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

    def test_material_dos_outros_ajustes_nao_repete_o_que_saiu_em_hotfix(self):
        self.falso.buscas["WEB"] = []
        self.commit(self.crm, "fix: sem ticket, saiu no hotfix")
        self.git(self.crm, "branch", "-f", "alpha-local")
        self.git(self.crm, "checkout", "-q", "-b", "hotfix/v26.4.016.1", "v26.4.016")
        self.git(self.crm, "cherry-pick", "-x", "--allow-empty", "alpha-local")
        self.git(self.crm, "tag", "v26.4.016.1")
        self.git(self.crm, "checkout", "-q", "alpha-local")
        self.commit(self.crm, "fix: sem ticket, novo")
        saida, _ = self.plano("--outros-material")
        self.assertEqual([c["assunto"] for c in json.loads(saida)], ["fix: sem ticket, novo"])

    def test_sobra_com_commit_ja_na_ultima_tag_nao_troca_de_versao(self):
        self.falso.buscas["WEB"] = []
        self.servico_com_a_tag_da_anterior("DEL-187 fix: já publicado")
        self.sobra("DEL-187", "Aguardando resposta")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (1):\n    fica na versão anterior, sem commit novo (1): v26.4.016: DEL-187\n", saida)
        self.assertIn("Entram (0):\n", saida)

    def test_sobra_com_commit_depois_da_ultima_tag_troca_de_versao(self):
        self.falso.buscas["WEB"] = []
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
        self.falso._campo("WEB", "Versão")["options"].append({"id": "vue016", "name": "vue26.4.016", "color": None})
        self.falso.buscas["WEB"] = []
        self.sobra("DEL-670", "Novo")
        self.sobra("WEB-673", "Em teste", "vue26.4.016")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (2):\n    fica na versão anterior, sem commit novo (2): "
                      "vue26.4.016: WEB-673 · v26.4.016: DEL-670\n", saida)
        self.assertNotIn("Vão para o Claude Bot", saida)

    def test_sobra_so_com_commit_em_projeto_que_nao_sobe_fica_na_anterior(self):
        self.falso.buscas["WEB"] = []
        self.commit(self.clone("nectar-ai"), "DEL-674 feat: só na IA")
        self.sobra("DEL-674", "Em teste")
        saida, _ = self.plano()
        self.assertIn("  Entra (0):\n  Fica fora (1):\n    só em projeto que não sobe na versão (1): nectar-ai: DEL-674\n", saida)

    def test_sobra_so_citada_em_projeto_sem_clone_fica_na_anterior(self):
        self.falso.buscas["WEB"] = []
        self.sobra("DEL-675", "Apto para teste")
        self.falso.detalhes["DEL-675"]["description"] = "https://bitbucket.org/gitcolmeia/projeto-sem-clone/commits/abc"
        saida, _ = self.plano()
        self.assertIn("    fica na versão anterior, sem commit novo (1): v26.4.016: DEL-675\n", saida)
        self.assertNotIn("A CONFIRMAR", saida)

    def test_sobra_com_pr_aberto_fica_na_anterior_e_quem_ja_esta_na_versao_continua(self):
        self.pr(7, "DEL-671 fix: ainda no PR")
        for projeto in ("WEB", "DEL"):
            self.falso._campo(projeto, "Versão")["options"].append({"id": f"{projeto}017", "name": "v26.4.017", "color": None})
        for versao, mapa in (("v26.4.016", "  Entra (0):\n  Fica fora (1):\n    pendente, só PR aberto (1): nectarcrm: DEL-671 (PR #7)\n"),
                             ("v26.4.017", "  Entra (1):\n    já com a v26.4.017 no campo, sem código novo (1): DEL-671\n  Fica fora (0):\n")):
            self.falso.buscas.update(aptos=[], WEB=[], DEL=[])
            self.sobra("DEL-671", "Reprovado", versao)
            saida, _ = self.plano()
            self.assertIn(mapa, saida)

    def test_so_pr_aberto_nao_poe_servico_na_versao_nem_pede_confirmacao(self):
        self.falso.buscas["WEB"] = []
        for repo in ("sparknectarbi", "projeto-novo"):
            clone = self.clone(repo)
            self.commit(clone, "chore: antigo")
            self.git(clone, "tag", "v26.4.016")
        self.pr(8, "WEB-672 fix: no BI", "sparknectarbi")
        self.pr(9, "WEB-672 fix: no projeto novo", "projeto-novo")
        no_engage(self.falso, "WEB-672", "Novo")
        saida, _ = self.plano()
        self.assertIn("    pendente, só PR aberto (1): projeto-novo + sparknectarbi: WEB-672 (PR #9, #8)\n", saida)
        self.assertIn("Serviços na versão: nenhum\n", saida)
        self.assertNotIn("A CONFIRMAR", saida)
        self.assertNotIn("Vão para o Claude Bot", saida)

    def test_ja_na_versao_sem_codigo_entra_pelo_campo(self):
        self.falso._campo("WEB", "Versão")["options"].append({"id": "v017", "name": "v26.4.017", "color": None})
        self.falso.buscas["WEB"] = [{"key": "WEB-611", "title": "Já na versão", "state": {"name": "Novo"},
                                     "fieldValues": [{"name": "Versão", "value": "v26.4.017"}]}]
        na_busca(self.falso, "WEB-611", "Apto para teste", versao="v26.4.017")
        na_busca(self.falso, "WEB-612", "Apto para teste", versao="v26.4.012")
        saida, _ = self.plano()
        self.assertIn("  Entra (1):\n    já com a v26.4.017 no campo, sem código novo (1): WEB-611\n", saida)
        self.assertNotIn("Vão para o Claude Bot", saida)
        self.assertIn("    com outra versão no campo, sem código achado (1): v26.4.012: WEB-612\n", saida)

    def test_projeto_que_nao_sobe_e_ticket_a_pedido_ficam_fora_com_o_motivo(self):
        self.falso.buscas["WEB"] = []
        ai = self.clone("nectar-ai")
        self.commit(ai, "DEL-680 feat: só na IA")
        self.commit(self.crm, "WEB-681 fix: algo")
        no_engage(self.falso, "DEL-680", "Commit feito")
        no_engage(self.falso, "WEB-681", "Commit feito")
        saida, _ = self.plano(sem_ticket="WEB-681")
        self.assertIn("    só em projeto que não sobe na versão (1): nectar-ai: DEL-680\n", saida)
        self.assertIn("    fora a pedido (SEM_TICKET) (1): WEB-681\n", saida)
        self.assertIn("Entram (0):\n", saida)

    def test_chave_antiga_reprovada_entra_pela_atual(self):
        self.falso.detalhes["DEL-2594"]["state"] = {"name": "Reprovado"}
        self.commit(self.crm, "WEB-31099 fix: chave antiga")
        saida, _ = self.plano()
        self.assertIn("  DEL-2594  nectarcrm (commit; citado como WEB-31099)", saida)

    def nectar_ai_com_alpha_e_master_divergentes(self):
        self.falso.buscas["WEB"] = []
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
        na_busca(self.falso, "WEB-620", "Apto para teste", descricao=link)
        na_busca(self.falso, "WEB-621", "Aprovado", descricao=link)
        saida, _ = self.plano()
        self.assertIn("  WEB-620  sparknectarbi (citado no ticket)", saida)
        self.assertIn("    projeto sem clone, citado no ticket (1): WEB-620\n", saida)
        self.assertNotIn("WEB-621", saida)

    def test_outra_linha_aprovado_fica_e_os_demais_pedem_confirmacao(self):
        for n, estado in enumerate(("Aprovado", "Commit feito", "Reprovado", "Apto para teste")):
            por_no_falso = na_busca if estado in preparar.ESTADOS_DA_BUSCA else no_engage
            por_no_falso(self.falso, f"WEB-63{n}", estado, versao="app-1.2")
            self.commit(self.crm, f"WEB-63{n} fix: algo")
        saida, _ = self.plano()
        self.assertIn("    aprovado, fica na versão que já tem (1): app-1.2: WEB-630\n", saida)
        self.assertIn("A CONFIRMAR: WEB-631 WEB-632 WEB-633 já têm versão de outra linha", saida)
        saida, _ = self.plano("--manter", "WEB-631", "WEB-632", "WEB-633")
        self.assertNotIn("A CONFIRMAR: WEB", saida)
        self.assertIn("    fica na versão de outra linha (3): app-1.2: WEB-631 WEB-632 WEB-633\n", saida)
        saida, _ = self.plano("--trocar", "WEB-630", "WEB-631", "WEB-632", "WEB-633")
        self.assertIn("    aprovado, fica na versão que já tem (1): app-1.2: WEB-630\n", saida)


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
                ("fix(WEB-31325): anexo (WEB-31326)", "", {"WEB-31325", "WEB-31326"}),
                ("Merge branch 'fix/WEB-701-tela' into alpha", "", {"WEB-701"}),
                ("Merged in ajuste (pull request #17)", "fix (DEL-2111): indexação\n\nvista no DEL-2112", {"DEL-2111"}),
                ("fix(DEL-2845): Ficha em dia", "- DEL-3079: usa o responsável\n  regra da Fila\n- DEL-3080: GET\n* **DEL-3082:** 7 dias",
                 {"DEL-2845", "DEL-3079", "DEL-3080", "DEL-3082"}),
                ("feat: quadros", "DEL-2075, DEL-2076: filtro\nDEL-1777 (parte do front): confirmação", {"DEL-2075", "DEL-2076", "DEL-1777"}),
                ("feat: squash", "- fix(DEL-2653): ligação\n- feat(talk): extrato", {"DEL-2653"}),
                ("fix: ranking", "O gestor vê o time.\n\nDEL-2257 DEL-2258\n\nClaude-Session: x", {"DEL-2257", "DEL-2258"})):
            with self.subTest(assunto):
                self.assertEqual(self.mexidas(assunto, corpo), esperadas)

    def test_mencao_no_meio_do_texto_ou_linha_quebrada_nao_conta(self):
        for corpo in ("(watch incluído no DEL-2559); a anterior ficou de fora.", "A tela cheia usa esse método desde o WEB-23363; a gaveta não",
                      'A regra "abre quem enxerga" (WEB-31302) foi posta', "como o\nWEB-22853, como o TaskFinishFlow. Remove",
                      "tratados em\n  DEL-2051, DEL-2118 e DEL-2180.", "vem da\nDEL-432 e só existe na linha v26.4.011", "o\nDEL-2128 de manter: algo",
                      "igual ao\nDEL-2257", "- lead_score: cargo (WEB-22157)", "Ref: WEB-1", "- PID-2398 trocado por PID-2411"):
            with self.subTest(corpo):
                self.assertEqual(self.mexidas("fix: sem ticket", corpo), set())
        self.assertEqual(self.mexidas("test: rodada", "- WEB-23343 (#7979): obsoleto pelo DEL-2088"), {"WEB-23343"})

    def test_so_citado_fica_fora_do_mapa_com_o_commit_e_sem_gravar(self):
        self.falso.buscas["WEB"] = []
        self.commit(self.crm, "fix(WEB-801): menu\n\nObserva a rota desde o DEL-802, o DEL-803, o DEL-804 e o WEB-805.\n\n- DEL-806: item")
        sha = self.shas(self.crm)
        for chave, estado in (("WEB-801", "Commit feito"), ("DEL-804", "Finalizado"), ("DEL-806", "Novo")):
            no_engage(self.falso, chave, estado)
        self.sobra("DEL-802", "Reprovado")
        na_busca(self.falso, "DEL-803", "Em teste")
        self.pr(5, "WEB-805 fix: em PR")
        no_engage(self.falso, "WEB-805", "Novo")
        saida, _ = self.plano()
        self.assertIn("  Entra (2):\n    código no ramo de teste, ainda sem tag (2): DEL-806 WEB-801\n", saida)
        self.assertIn("  Fica fora (4):\n    pendente, só PR aberto (1): nectarcrm: WEB-805 (PR #5)\n"
                      f"    só citado (3): nectarcrm: DEL-802 (commit {sha}) DEL-803 (commit {sha}) DEL-804 (commit {sha})\n", saida)
        self.rodar()
        self.assertEqual(sorted(self.patches()), ["issues/DEL-806", "issues/WEB-801"])

    def test_citado_num_projeto_e_mexido_em_outro_entra(self):
        self.falso.buscas["WEB"] = []
        self.commit(self.crm, "fix: sem ticket\n\nVem do DEL-810.")
        bi = self.servico_com_a_tag_da_anterior("chore: antigo")
        self.commit(bi, "DEL-810 fix: no BI")
        no_engage(self.falso, "DEL-810", "Commit feito")
        saida, _ = self.plano()
        self.assertIn("  Entra (1):\n    código no ramo de teste, ainda sem tag (1): DEL-810\n  Fica fora (0):\n", saida)

    def test_so_citado_pela_chave_antiga_aparece_com_a_atual(self):
        self.falso.buscas["WEB"] = []
        self.commit(self.crm, "fix: sem ticket\n\nVem do WEB-31099.")
        saida, _ = self.plano()
        self.assertIn(f"    só citado (1): nectarcrm: DEL-2594 (como WEB-31099, commit {self.shas(self.crm)})\n", saida)

    def test_material_leva_o_commit_que_so_menciona_outro_ticket(self):
        self.falso.buscas["WEB"] = []
        self.commit(self.crm, "fix: lista em branco\n\nVem do DEL-820.")
        self.commit(self.crm, "fix: com item\n\n- DEL-821: filtro")
        self.commit(self.crm, "fix(WEB-822): com ticket")
        saida, _ = self.plano("--outros-material")
        self.assertEqual([c["assunto"] for c in json.loads(saida)], ["fix: lista em branco"])


class VersaoQueNaoTroca(ComClones):
    def setUp(self):
        super().setUp()
        self.falso.buscas["WEB"] = []
        for n in ("017", "018", "019"):
            self.commit(self.crm, f"chore: bump versao para v26.4.{n}")
            self.git(self.crm, "tag", f"v26.4.{n}")

    def com_commit(self, chave, estado, versao=None):
        na_busca(self.falso, chave, estado, versao)
        self.commit(self.crm, f"{chave} fix: commit novo")

    def test_so_as_duas_principais_anteriores_trocam(self):
        for n, versao in enumerate(("v26.4.017", "v26.4.017.3", "vue26.4.015", "v26.4.18", "v26.4.018.2", "vue26.4.019")):
            self.com_commit(f"WEB-83{n}", "Reprovado", versao)
        for extras in ((), ("--trocar", "WEB-830", "WEB-831", "WEB-832")):
            saida, _ = self.plano(*extras, versao="v26.4.020")
            self.assertIn("    código no ramo de teste, ainda sem tag (3): WEB-833 WEB-834 WEB-835\n", saida)
            self.assertIn("  Fica fora (3):\n    versão de mais de duas atrás, não troca nem com commit novo (3): "
                          "vue26.4.015: WEB-832 · v26.4.017: WEB-830 · v26.4.017.3: WEB-831\n", saida)

    def test_na_virada_do_trimestre_conta_pelas_tags(self):
        self.com_commit("WEB-840", "Reprovado", "v26.4.017")
        self.com_commit("WEB-841", "Reprovado", "v26.4.018")
        saida, _ = self.plano(versao="v27.1.001")
        self.assertIn("ainda sem tag (1): WEB-841\n", saida)
        self.assertIn("não troca nem com commit novo (1): v26.4.017: WEB-840\n", saida)

    def test_aprovado_e_encerrado_com_versao_nao_trocam_e_aprovado_sem_versao_entra(self):
        self.com_commit("WEB-850", "Aprovado", "v26.4.019")
        self.com_commit("WEB-851", "Aprovado", "vue26.4.019")
        self.com_commit("WEB-852", "Aprovado")
        self.com_commit("WEB-853", "Reprovado", "v26.4.019")
        encerrados = ("Cancelado", "Done", "Duplicado", "Finalizado")
        for n, estado in enumerate(encerrados):
            no_engage(self.falso, f"WEB-86{n}", estado, "v26.4.019")
            self.commit(self.crm, f"WEB-86{n} fix: commit novo")
        saida, _ = self.plano("--trocar", "WEB-850", "WEB-851", versao="v26.4.020")
        self.assertIn("    código no ramo de teste, ainda sem tag (2): WEB-852 WEB-853\n", saida)
        self.assertIn("    aprovado, fica na versão que já tem (2): vue26.4.019: WEB-851 · v26.4.019: WEB-850\n", saida)
        self.assertIn("    com código, mas encerrado (4): Cancelado: WEB-860 · Done: WEB-861 · Duplicado: WEB-862 · Finalizado: WEB-863\n", saida)
        self.rodar(versao="v26.4.020")
        self.assertEqual(sorted(c[1] for c in self.falso.escritas() if c[0] == "PATCH"), ["issues/WEB-852", "issues/WEB-853"])


BUILD_CRM, BUILD_BI, BUILD_IA = "NectarCrm_Qa_DeployToQa2OnDocker", "NectarBiService_DockerImage", "Resources_NectarAi_Pipeline"
ID_COMMIT_FEITO_WEB = "6b231391d2de693f938cc64e"


class AmbienteDeTeste(ComClones):
    def setUp(self):
        super().setUp()
        self.falso.buscas["WEB"] = []
        self.tc = self.falso.teamcity

    def ponta(self, repo, *args):
        return subprocess.run(["git", "-C", repo, "rev-parse", *args, "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def sha(self, repo, mensagem):
        self.commit(repo, mensagem)
        return self.ponta(repo, "--short")

    def agrupar(self, *secoes):
        return ("--outros", agrupamento(self.pasta, *secoes).outros)

    def criar_versao(self):
        for k in ("WEB", "PID"):
            self.falso._campo(k, "Versão")["options"].append({"id": f"v017-{k}", "name": "v26.4.017", "color": None})

    def existente(self, chave, titulo, estado):
        self.falso.buscas["WEB"].append({"key": chave, "title": titulo, "state": {"name": estado},
                                         "fieldValues": [{"name": "Versão", "value": "v26.4.017"}]})

    def escritas_em(self, trecho):
        return [c for c in self.falso.escritas() if trecho in c[1]]

    def test_plano_mostra_a_revisao_o_que_falta_e_o_que_a_ultima_build_fez(self):
        no_engage(self.falso, "WEB-701", "Novo")
        no_engage(self.falso, "WEB-702", "Novo")
        self.commit(self.crm, "WEB-701 fix: publicado")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        no_ambiente = self.ponta(self.crm)[:10]
        self.commit(self.crm, "chore: bump versao para 26.4.017")
        self.commit(self.crm, "WEB-702 fix: depois da build")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), status="FAILURE", texto="Snapshot dependency failed", ambiente="")
        saida, _ = self.plano()
        self.assertIn(f"  nectarcrm: em {no_ambiente} (build alpha-1, 24/12 10:01); faltam 1 commit(s) de origin/alpha; "
                      "build alpha-2 falhou em 24/12 10:02: Snapshot dependency failed\n"
                      "    tickets da versão com commit fora (1): WEB-702\n", saida)
        self.assertIn("Entram (2):", saida)
        self.assertNotIn("Avisar Ariane", saida)
        self.assertTrue(all(p.get_method() == "GET" for p in self.tc.pedidos))

    def test_deploy_da_alpha_em_outro_ambiente_nao_conta(self):
        antes = self.ponta(self.crm)
        self.tc.build(BUILD_CRM, "alpha", antes, ambiente="")
        self.commit(self.crm, "WEB-703 fix: só no ariane")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="ariane")
        saida, _ = self.plano()
        self.assertIn(f"  nectarcrm: em {antes[:10]} (build alpha-1, 24/12 10:01); faltam 1 commit(s) de origin/alpha\n", saida)

    def test_build_que_publicou_imagem_escolhida_nao_diz_a_revisao(self):
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="", versao="v26.4.015")
        saida, _ = self.plano()
        self.assertIn("  nectarcrm: NÃO CONFERIDO: a build alpha-1 publicou a imagem v26.4.015, não a ponta de alpha\n", saida)

    def test_cada_ticket_vai_para_apto_so_com_todos_os_commits_na_build(self):
        dentro = self.sha(self.crm, "fix: dentro")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        fora = self.sha(self.crm, "fix: fora")
        secoes = self.agrupar(("Contatos", "Listar contatos", dentro), ("Tarefas", "Abrir modal", fora))
        saida, _ = self.rodar(*secoes)
        criados = {c[3]["title"]: c[3]["stateId"] for c in self.escritas_em("projects/WEB/issues")}
        self.assertEqual(criados, {"Outros ajustes - Contatos": ID_APTO_WEB, "Outros ajustes - Tarefas": ID_COMMIT_FEITO_WEB})
        self.assertIn(f"criar: Outros ajustes - Tarefas (1 itens) [Commit feito]\n  falta na build: nectarcrm {fora} fix: fora\n", saida)
        self.assertIn("Outros ajustes - Contatos (1 itens) [Apto para teste]\n", saida)

    def test_ticket_com_um_commit_dentro_e_um_fora_espera_a_build(self):
        dentro = self.sha(self.crm, "fix: dentro")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        fora = self.sha(self.crm, "fix: fora")
        with open(os.path.join(self.pasta, "junto.json"), "w") as f:
            json.dump({"tickets": [{"secoes": [{"nome": "Contatos", "itens": [{"testar": "Listar", "commits": [dentro, fora]}]}]}]}, f)
        saida, _ = self.plano("--outros", f.name)
        self.assertIn("(1 itens) [Commit feito]", saida)
        self.assertNotIn(f"falta na build: nectarcrm {dentro}", saida)
        self.assertIn(f"\n  Commits: nectarcrm {dentro} {fora}\n", saida)
        self.assertIn("Esperando a build: Outros ajustes - Contatos. O organizador passa cada um para Apto para teste sozinho", saida)
        self.assertNotIn("Avisar Ariane", saida)

    def com_gente(self, motivo, *shas):
        caminho = os.path.join(self.pasta, "gente.json")
        with open(caminho, "w") as f:
            json.dump({"tickets": [{"secoes": [{"nome": "Tarefas", "itens": [
                {"testar": "Enviar campanha", "commits": list(shas), "gente": motivo}]}]}]}, f)
        return "--outros", caminho

    def descricao(self, chave):
        return self.falso._detalhe(chave)["description"]

    def test_quem_so_espera_a_build_nao_ganha_comentario_e_a_lista_nao_se_repete(self):
        self.criar_versao()
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        fora = self.sha(self.crm, "fix: fora")
        self.existente("WEB-710", "Outros ajustes - Tarefas", "Apto para teste")
        secoes = self.agrupar(("Tarefas", "Abrir modal", fora))
        for esperado in ("[Apto para teste → Commit feito]", "[Commit feito]"):
            saida, _ = self.rodar(*secoes)
            self.assertIn(f"WEB-710: Outros ajustes - Tarefas (1 itens) {esperado}\n", saida)
            self.assertIn("Esperando a build: WEB-710.", saida)
            self.assertNotIn("Avisar Ariane", saida)
            self.assertTrue(self.descricao("WEB-710").endswith(f"- Abrir modal\n\nCommits: nectarcrm {fora}\n"))
            self.assertEqual(self.descricao("WEB-710").count("Commits"), 1)
        self.assertEqual(self.escritas_em("comments"), [])

        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        saida, _ = self.rodar(*secoes)
        self.assertIn("[Commit feito → Apto para teste]", saida)
        self.assertNotIn("Esperando a build", saida)

    def test_lista_junta_os_commits_por_repo_sem_repetir(self):
        bi, sha_bi = self.bi_com_commit()
        um, dois = self.sha(self.crm, "fix: um"), self.sha(self.crm, "fix: dois")
        caminho = os.path.join(self.pasta, "lista.json")
        with open(caminho, "w") as f:
            json.dump({"tickets": [{"secoes": [{"nome": "BI", "itens": [
                {"testar": "Abrir painel", "commits": [um, sha_bi]}, {"testar": "Filtrar", "commits": [um, dois]}]}]}]}, f)
        saida, _ = self.plano("--outros", caminho)
        self.assertIn(f"\n  Commits: nectarcrm {um} {dois}; sparknectarbi {sha_bi}\n", saida)

    def test_item_que_precisa_de_gente_avisa_uma_vez_por_motivo_e_marca_a_lista(self):
        self.criar_versao()
        dentro = self.sha(self.crm, "fix: dentro")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        self.existente("WEB-710", "Outros ajustes - Tarefas", "Commit feito")
        pedido = self.com_gente(" exige MailCenter\nv26.3.009 ", dentro)
        for _ in range(2):
            saida, erro = self.rodar(*pedido)
            self.assertIn("WEB-710: Outros ajustes - Tarefas (1 itens) [Commit feito]\n", saida)
            self.assertIn("\nAvisar Ariane: precisa liberar para teste à mão (1 em Commit feito)\n"
                          "  Outros ajustes - Tarefas: https://engage.nectarcrm.com.br/admin/tracker/issues?issue=WEB-710\n"
                          "    motivo: exige MailCenter v26.3.009\n"
                          "  Conferido isso, passe o ticket para Apto para teste no Engage\n", saida)
            self.assertNotIn("Esperando a build", saida)
        self.assertNotIn("ENGAGE_TOKEN_BOT", erro)
        self.assertTrue(self.descricao("WEB-710").endswith(
            f"\n\nLiberação manual: exige MailCenter v26.3.009\n\nCommits (liberação manual): nectarcrm {dentro}\n"))
        comentarios = [c[3]["body"] for c in self.escritas_em("issues/WEB-710/comments")]
        self.assertEqual(comentarios, ["@ariane.casas precisa liberar para teste à mão: exige MailCenter v26.3.009"])
        self.assertEqual(self.falso.tokens["issues/WEB-710/comments"], "Bearer token-do-bot")
        self.assertEqual(self.falso.tokens["issues/WEB-710"], "Bearer token-de-teste")
        self.rodar(*self.com_gente("exige outra coisa", dentro))
        self.assertEqual(len(self.escritas_em("issues/WEB-710/comments")), 2)

    def test_liberado_a_mao_fica_em_apto_ate_o_motivo_ou_a_build_mudar(self):
        self.criar_versao()
        dentro = self.sha(self.crm, "fix: dentro")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        self.existente("WEB-710", "Outros ajustes - Tarefas", "Apto para teste")
        for motivo, esperado in (("exige A", "[Apto para teste]"), ("exige A", "[Apto para teste]"),
                                 ("exige B", "[Apto para teste → Commit feito]")):
            saida, _ = self.rodar(*self.com_gente(motivo, dentro))
            self.assertIn(f"(1 itens) {esperado}\n", saida)
            self.assertEqual("Avisar Ariane" in saida, motivo == "exige B")
        fora = self.sha(self.crm, "fix: fora")
        self.falso._detalhe("WEB-710")["state"] = self.falso.buscas["WEB"][-1]["state"] = {"name": "Apto para teste"}
        saida, _ = self.rodar(*self.com_gente("exige B", dentro, fora))
        self.assertIn("[Apto para teste → Commit feito]", saida)
        self.assertIn(f"    motivo: exige B\n    falta na build: nectarcrm {fora} fix: fora\n", saida)

    def test_gente_sem_motivo_e_recusado(self):
        sha = self.sha(self.crm, "fix: algo")
        for vazio in ("", "  ", None, True):
            codigo, erro = saida_de(lambda: preparar.outros(argparse.Namespace(outros=self.com_gente(vazio, sha)[1], versao="v26.4.017"),
                                                            [{"repo": "nectarcrm", "sha": sha, "assunto": "fix: algo"}], False, PULADO))
            self.assertEqual(codigo, 2)
            self.assertIn('"gente" sem o motivo (item: Enviar campanha)', erro)

    def test_sem_token_do_bot_comenta_e_diz_que_nao_notifica(self):
        fora = self.sha(self.crm, "fix: fora")
        with mock.patch.dict("engage_falso.AMBIENTE", {"ENGAGE_TOKEN_BOT": ""}):
            _, erro = self.rodar(*self.com_gente("exige MailCenter", fora))
        self.assertIn("sem ENGAGE_TOKEN_BOT", erro)
        self.assertEqual(self.falso.tokens["issues/WEB-9002/comments"], "Bearer token-de-teste")

    def test_ticket_em_qualquer_outro_estado_nao_tem_o_estado_mexido(self):
        self.criar_versao()
        fora = self.sha(self.crm, "fix: fora")
        for estado in ("Em teste", "Aprovado", "Reprovado", "Aguardando resposta"):
            self.falso.buscas["WEB"] = []
            self.falso.detalhes.pop("WEB-711", None)
            self.existente("WEB-711", "Outros ajustes - Tarefas", estado)
            saida, _ = self.rodar(*self.agrupar(("Tarefas", "Abrir modal", fora)))
            self.assertIn(f"(1 itens) [{estado}]\n  falta na build:", saida)
            self.assertNotIn("Esperando a build", saida)
            saida, _ = self.rodar(*self.com_gente("exige MailCenter", fora))
            self.assertNotIn("Avisar Ariane", saida)
            self.assertEqual(self.falso._detalhe("WEB-711")["state"]["name"], estado)
        self.assertEqual(self.escritas_em("comments"), [])

    def test_estado_trocado_por_outra_pessoa_no_meio_tempo_fica(self):
        self.criar_versao()
        fora = self.sha(self.crm, "fix: fora")
        self.existente("WEB-712", "Outros ajustes - Tarefas", "Apto para teste")
        self.falso._detalhe("WEB-712")["state"] = {"name": "Em teste"}
        saida, _ = self.rodar(*self.agrupar(("Tarefas", "Abrir modal", fora)))
        self.assertIn("WEB-712: saiu de Apto para teste nesse meio-tempo; estado não mexido", saida)
        self.assertEqual(self.falso._detalhe("WEB-712")["state"]["name"], "Em teste")
        self.assertEqual(self.escritas_em("comments"), [])

    def test_teamcity_fora_do_ar_ou_recusando_nao_vira_apto_nem_trava(self):
        sha = self.sha(self.crm, "fix: algo")
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        for falha, motivo in ((erro_http("x", 401, {}), "TeamCity respondeu HTTP 401"),
                              (urllib.error.URLError("sem rede"), "TeamCity não respondeu (sem rede)"),
                              (TimeoutError(), "TeamCity não respondeu"),
                              (ValueError("Invalid header value b'Bearer token-do-teamcity'"), "TeamCity devolveu uma resposta que não dá para ler")):
            self.tc.erro = falha
            saida, erro = self.plano(*self.agrupar(("Tarefas", "Abrir modal", sha)))
            self.assertIn(f"  nectarcrm: NÃO CONFERIDO: {motivo}\n", saida)
            self.assertIn(f"[Commit feito]\n  falta na build: nectarcrm {sha} fix: algo (não conferido: {motivo})\n", saida)
            self.assertNotIn("token-do-teamcity", saida + erro)
        self.tc.erro = None
        saida, _ = self.plano(*self.agrupar(("Tarefas", "Abrir modal", sha)))
        self.assertIn("[Apto para teste]", saida)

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
        return bi, self.sha(bi, "fix: no BI")

    def test_cada_commit_e_conferido_na_revisao_do_seu_repo(self):
        bi, sha_bi = self.bi_com_commit()
        self.tc.build(BUILD_CRM, "alpha", self.ponta(self.crm), ambiente="")
        self.tc.build(BUILD_BI, "alpha", self.ponta(bi))
        sha_crm = self.sha(self.crm, "fix: no CRM")
        saida, _ = self.plano(*self.agrupar(("BI", "Abrir painel", sha_bi), ("Tarefas", "Abrir modal", sha_crm)))
        self.assertIn("Outros ajustes - BI (1 itens) [Apto para teste]", saida)
        self.assertIn("Outros ajustes - Tarefas (1 itens) [Commit feito]", saida)
        self.assertIn("; nada falta\n", saida)

    def test_repo_sem_build_mapeada_nao_vai_para_apto_e_a_variavel_pula_so_ele(self):
        _, sha = self.bi_com_commit()
        secoes = self.agrupar(("BI", "Abrir painel", sha))
        saida, _ = self.plano(*secoes, bi="entra BI3 build=nenhuma")
        self.assertIn("  sparknectarbi: NÃO CONFERIDO: sem build de teste mapeada\n", saida)
        self.assertIn("[Commit feito]", saida)
        self.assertIn(f"    motivo: sparknectarbi sem build de teste para conferir ({sha})\n", saida)
        self.assertIn(f"  Commits (liberação manual): sparknectarbi {sha}\n", saida)
        saida, _ = self.plano(*secoes, bi="entra BI3 build=nenhuma", SEM_CONFERIR_AMBIENTE="sparknectarbi")
        self.assertIn("  sparknectarbi: NÃO CONFERIDO: conferência pulada (SEM_CONFERIR_AMBIENTE)\n", saida)
        self.assertIn("  nectarcrm: NÃO CONFERIDO: nenhuma build com sucesso", saida)
        self.assertIn("[Apto para teste]", saida)
        self.assertNotIn("Commits", saida)

    def test_repo_com_build_propria_no_conf_so_pede_gente_enquanto_falta_commit(self):
        bi, sha = self.bi_com_commit()
        secoes = self.agrupar(("BI", "Abrir painel", sha))
        saida, _ = self.plano(*secoes, bi="entra BI3 build=Outra_Build")
        self.assertIn(f"    motivo: sparknectarbi sem build de teste para conferir ({sha})\n", saida)
        self.tc.build("Outra_Build", "alpha", self.ponta(bi))
        saida, _ = self.plano(*secoes, bi="entra BI3 build=Outra_Build")
        self.assertIn("(1 itens) [Apto para teste]\n", saida)
        self.assertNotIn("Avisar Ariane", saida)

    def test_build_do_conf_troca_a_padrao_e_nao_entra_no_rotulo(self):
        bi, _ = self.bi_com_commit()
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

    def test_material_leva_tudo_e_nao_le_o_teamcity(self):
        fora = self.sha(self.crm, "fix: fora")
        saida, _ = self.plano("--outros-material")
        self.assertEqual([c["sha"] for c in json.loads(saida)], [fora])
        self.assertEqual(self.tc.pedidos, [])


if __name__ == "__main__":
    unittest.main()
