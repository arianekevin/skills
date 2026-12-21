import argparse, contextlib, copy, datetime, io, json, os, tempfile, unittest
from unittest import mock

from engage_falso import EngageFalso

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


class GravacaoDoPreparo(unittest.TestCase):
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
    return argparse.Namespace(outros=caminho, versao="v26.4.016")


def outros_ajustes_no_web(falso, chave, titulo, descricao):
    falso.buscas["WEB"].append({"key": chave, "title": titulo, "state": {"name": "Apto para teste"},
                                "fieldValues": [{"name": "Versão", "value": "v26.4.016"}],
                                "updatedAt": "2026-12-21T12:00:00Z"})
    falso._detalhe(chave)["description"] = descricao


def rodar_outros(*args, **kwargs):
    saida = io.StringIO()
    with contextlib.redirect_stdout(saida):
        preparar.outros(*args, **kwargs)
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
        self.assertIn("**Contatos**\n- Listar contatos", escritas[0][3]["description"])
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
                codigo, erro = saida_de(preparar.outros, a, MATERIAL[1:], gravar=True)
            self.assertEqual(falso.escritas(), [])
        self.assertEqual(codigo, 4)
        self.assertIn("Aplicação do projeto WEB não tem o valor WEB", erro)

    def test_sem_o_valor_da_versao_nem_busca(self):
        with tempfile.TemporaryDirectory() as pasta, EngageFalso() as falso:
            a = agrupamento(pasta, ("Contatos", "Listar contatos", "aaa1111"), ("Tarefas", "Abrir modal de tarefa", "bbb2222"))
            rodar_outros(a, MATERIAL, gravar=False, tem_valor=False)
            self.assertFalse([c for c in falso.chamadas if c[1].endswith("/issues")])


class TicketQueMudouDeProjeto(unittest.TestCase):
    def test_chave_antiga_citada_no_commit_acha_o_ticket_no_projeto_novo(self):
        por_id = {"WEB-31102": ticket_web("WEB-31102")}
        with EngageFalso() as falso:
            movidos, avisos = preparar.movidos_de_projeto({"WEB-31099", "WEB-31102", "WEB-404404", "IN-2389"}, por_id)
            self.assertEqual(falso.escritas(), [])
            self.assertNotIn("issues/WEB-31102", falso.caminhos())
            self.assertNotIn("issues/IN-2389", falso.caminhos())
        self.assertEqual(list(movidos), ["WEB-31099"])
        self.assertEqual(movidos["WEB-31099"]["idReadable"], "DEL-2594")
        self.assertEqual(preparar.campo(movidos["WEB-31099"], "State"), "Apto para teste")
        self.assertEqual(avisos, [])

    def test_ticket_movido_fora_dos_estados_que_entram_fica_fora_sem_aviso(self):
        with EngageFalso() as falso:
            falso.detalhes["WEB-31099"] = copy.deepcopy(falso.detalhes["DEL-2594"])
            falso.detalhes["WEB-31099"]["state"] = {"name": "Finalizado"}
            self.assertEqual(preparar.movidos_de_projeto({"WEB-31099"}, {}), ({}, []))

    def test_ticket_movido_para_projeto_sem_o_campo_versao_vira_aviso(self):
        with EngageFalso() as falso:
            falso.detalhes["WEB-777"] = {"key": "FI-12", "title": "t", "state": {"name": "Apto para teste"},
                                         "project": {"key": "FI"}, "fields": []}
            movidos, avisos = preparar.movidos_de_projeto({"WEB-777"}, {})
        self.assertEqual(movidos, {})
        self.assertEqual(avisos, ["WEB-777 virou FI-12, num projeto sem o campo Versão; fica fora da versão"])

    def test_valor_da_versao_tambem_no_projeto_novo(self):
        with EngageFalso():
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017", ["DEL"]), ["WEB", "PID", "DEL"])
            self.assertEqual(preparar.projetos_sem_o_valor("v26.4.017", ["FI"]), ["WEB", "PID"])


class TicketForaAPedido(unittest.TestCase):
    def preparar_com(self, falso, sem_ticket):
        for k in ("WEB", "PID"):
            falso._campo(k, "Versão")["options"].append({"id": f"v017-{k}", "name": "v26.4.017", "color": None})
        movidos, _ = preparar.movidos_de_projeto({"WEB-31099"}, {})
        por_id = {"WEB-31149": ticket_web("WEB-31149"), **{m["idReadable"]: m for m in movidos.values()}}
        with mock.patch.dict(os.environ, {"SEM_TICKET": sem_ticket}):
            entram, a_pedido = preparar.separar_a_pedido(["DEL-2594", "WEB-31149"])
        extras = sorted({i.split("-")[0] for i in entram} - set(preparar.PROJETOS_ENGAGE))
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


if __name__ == "__main__":
    unittest.main()
