import contextlib, datetime, io, os, tempfile, unittest
from unittest import mock

from engage_falso import EngageFalso

import tracker_engage as engage

ID_VERSAO_WEB = "6b231396d2de693f938cd9da"
ID_VERSAO_DEL = "6b11746ee5a247927ce9adba"
ID_VERSAO_PID = "6b229fe825785e39371fd28d"
ID_PROJETO_PID = "6b229fe825785e39371fd1e5"
ID_RELEASE_PID = "6b229fe825785e39371fd219"
ID_HUGO = "69c182a54da3bad9ef2303a8"


def saida_de(funcao, *args, **kwargs):
    erro = io.StringIO()
    with contextlib.redirect_stderr(erro):
        try:
            funcao(*args, **kwargs)
        except SystemExit as e:
            return e.code, erro.getvalue()
    raise AssertionError("esperava SystemExit")


class Leitura(unittest.TestCase):
    def test_projeto_fica_em_cache(self):
        with EngageFalso() as falso:
            engage.projeto("WEB")
            engage.projeto("WEB")
            self.assertEqual(falso.caminhos(), ["projects/WEB"])

    def test_valores_do_campo_versao_por_projeto(self):
        with EngageFalso():
            self.assertIn("v26.4.016", engage.valores("WEB"))
            self.assertIn("v26.4.016", engage.valores("PID"))
            self.assertEqual(engage.valores("FI"), [])
            self.assertIsNone(engage.campo_do_projeto("FI", "Versão"))

    def test_busca_devolve_o_formato_antigo(self):
        with EngageFalso() as falso:
            aptos = engage.buscar("WEB", "estado: {Apto para teste}, {Aprovado}")
            self.assertEqual([i["idReadable"] for i in aptos], ["WEB-31149", "WEB-31102", "WEB-19833", "WEB-22851"])
            web31102 = aptos[1]
            self.assertEqual(web31102["customFields"][0], {"name": "State", "value": {"name": "Aprovado"}})
            self.assertEqual(web31102["customFields"][1], {"name": "Versão", "value": {"name": "v26.4.016"}})
            self.assertEqual(web31102["updated"], int(datetime.datetime(2026, 12, 18, 17, 21, 18, 522000, datetime.timezone.utc).timestamp() * 1000))
            self.assertEqual(falso.chamadas[-1][2]["campos"], ["Versão"])

    def test_busca_pagina_ate_o_total(self):
        with EngageFalso() as falso, mock.patch.object(engage, "LIMITE_POR_PAGINA", 3):
            aptos = engage.buscar("WEB", "estado: {Apto para teste}, {Aprovado}")
            self.assertEqual(len(aptos), 4)
            self.assertEqual([c[2]["pagina"] for c in falso.chamadas if c[1].endswith("/issues")], [["1"], ["2"]])

    def test_busca_respeita_o_limite_pedido(self):
        with EngageFalso():
            self.assertEqual(len(engage.buscar("WEB", "estado: {Aprovado}", limite=2)), 2)

    def test_erro_do_engage_sai_com_4_e_a_mensagem(self):
        with EngageFalso():
            codigo, mensagem = saida_de(engage.buscar, "PID", "Versão: v26.4.099")
        self.assertEqual(codigo, 4)
        self.assertIn("“v26.4.099” não existe em Versão.", mensagem)

    def test_ticket_movido_vem_pela_chave_atual(self):
        with EngageFalso():
            self.assertEqual(engage.ticket("WEB-31099")["idReadable"], "DEL-2594")

    def test_achar_devolve_none_para_chave_que_nao_existe(self):
        with EngageFalso():
            self.assertIsNone(engage.achar("WEB-404404"))
            self.assertEqual(engage.achar("WEB-31099")["idReadable"], "DEL-2594")

    def test_achar_com_outro_erro_sai_com_4(self):
        with EngageFalso() as falso:
            falso.forcadas = [(500, {"message": "falhou"}, None)]
            codigo, mensagem = saida_de(engage.achar, "WEB-31102")
        self.assertEqual(codigo, 4)
        self.assertIn("falhou", mensagem)

    def test_ticket_com_comentarios(self):
        with EngageFalso():
            t = engage.ticket("WEB-31102", comentarios=True)
        self.assertEqual(t["summary"], "Ticket de exemplo 31102")
        self.assertIn("bitbucket.org/gitcolmeia/sparknectarbi", t["comments"][0]["text"])
        self.assertEqual(len(t["comments"]), 2)
        self.assertIn({"name": "Versão", "value": {"name": "v26.4.016"}}, t["customFields"])

    def test_429_espera_o_retry_after_e_tenta_de_novo(self):
        with EngageFalso() as falso:
            falso.forcadas = [(429, {"message": "devagar"}, {"Retry-After": "2"})]
            self.assertIn("v26.4.016", engage.valores("WEB"))
            falso.dormir.assert_called_once_with(2)

    def test_429_insistente_desiste_com_4(self):
        with EngageFalso() as falso:
            falso.forcadas = [(429, {"message": "devagar"}, {"Retry-After": "1"})] * 4
            codigo, _ = saida_de(engage.projeto, "WEB")
            self.assertEqual(codigo, 4)
            self.assertEqual(falso.dormir.call_count, 3)

    def test_credenciais_do_arquivo_quando_o_ambiente_nao_tem(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = os.path.join(pasta, "env.engage")
            with open(arquivo, "w") as f:
                f.write("export ENGAGE_URL=http://do.arquivo/\nexport ENGAGE_TOKEN_ARI='segredo'\n")
            sem_credencial = {k: v for k, v in os.environ.items() if not k.startswith("ENGAGE_")}
            with mock.patch.dict(os.environ, {**sem_credencial, "ENGAGE_ENV": arquivo}, clear=True):
                self.assertEqual(engage.credenciais(), ("http://do.arquivo", "segredo"))
            with mock.patch.dict(os.environ, {**sem_credencial, "ENGAGE_ENV": os.path.join(pasta, "nada")}, clear=True):
                codigo, mensagem = saida_de(engage.credenciais)
                self.assertEqual(codigo, 2)
                self.assertIn("ENGAGE_TOKEN_ARI", mensagem)

    def test_link(self):
        self.assertEqual(engage.link("PID-2395"), "https://engage.nectarcrm.com.br/admin/tracker/issues?issue=PID-2395")


class Escrita(unittest.TestCase):
    def test_criar_valor_sem_admin_levanta_e_nao_grava(self):
        with EngageFalso(sem_admin=True) as falso:
            with self.assertRaises(engage.PrecisaSerAdmin) as contexto:
                engage.criar_valor("WEB", "v26.4.017")
            self.assertEqual(contexto.exception.projeto, "WEB")
            self.assertNotIn("v26.4.017", engage.valores("WEB"))

    def test_criar_valor_com_admin(self):
        with EngageFalso() as falso:
            self.assertTrue(engage.criar_valor("PID", "v26.4.017"))
            self.assertEqual(falso.escritas()[0][:2], ("POST", f"fields/{ID_VERSAO_PID}/options"))
            self.assertEqual(falso.escritas()[0][3], {"name": "v26.4.017"})
            self.assertIn("v26.4.017", engage.valores("PID"))

    def test_criar_valor_que_ja_existe_nao_posta(self):
        with EngageFalso() as falso:
            self.assertFalse(engage.criar_valor("WEB", "v26.4.016"))
            self.assertEqual(falso.escritas(), [])

    def test_valor_que_outro_projeto_ja_criou_no_campo_compartilhado_segue(self):
        with EngageFalso() as falso:
            falso.compartilhar_valores("WEB", "PID")
            self.assertNotIn("v26.4.017", engage.valores("PID"))
            self.assertTrue(engage.criar_valor("WEB", "v26.4.017"))
            self.assertFalse(engage.criar_valor("PID", "v26.4.017"))
            self.assertIn("v26.4.017", engage.valores("PID"))

    def test_409_sem_o_valor_no_projeto_sai_com_4(self):
        with EngageFalso() as falso:
            engage.valores("PID")
            falso.forcadas = [(409, {"message": "Conflito"}, None)]
            codigo, mensagem = saida_de(engage.criar_valor, "PID", "v26.4.017")
        self.assertEqual(codigo, 4)
        self.assertIn("Conflito", mensagem)

    def test_por_campo_usa_os_ids_do_projeto_real(self):
        with EngageFalso() as falso:
            self.assertTrue(engage.por_campo("WEB-31099", "Versão", "v26.4.016"))
            metodo, caminho, _, corpo = falso.escritas()[0]
            self.assertEqual((metodo, caminho), ("PATCH", "issues/DEL-2594"))
            opcao = next(o["id"] for f in falso.projetos["DEL"]["project"]["fields"] if f["id"] == ID_VERSAO_DEL
                         for o in f["options"] if o["name"] == "v26.4.016")
            self.assertEqual(corpo, {"fields": {ID_VERSAO_DEL: opcao}})

    def test_por_campo_e_idempotente(self):
        with EngageFalso() as falso:
            self.assertFalse(engage.por_campo("WEB-31102", "Versão", "v26.4.016"))
            self.assertTrue(engage.por_campo("WEB-31102", "Versão", "v26.4.015"))
            self.assertFalse(engage.por_campo("WEB-31102", "Versão", "v26.4.015"))
            self.assertEqual([c[1] for c in falso.escritas()], ["issues/WEB-31102"])

    def test_por_campo_com_valor_que_o_projeto_nao_tem_sai_com_4(self):
        with EngageFalso() as falso:
            codigo, mensagem = saida_de(engage.por_campo, "WEB-31102", "Versão", "v26.4.099")
            self.assertEqual(codigo, 4)
            self.assertIn("v26.4.099", mensagem)
            self.assertEqual(falso.escritas(), [])

    def test_por_descricao_e_idempotente(self):
        with EngageFalso() as falso:
            atual = engage.ticket("PID-2395")["description"]
            self.assertFalse(engage.por_descricao("PID-2395", atual))
            self.assertTrue(engage.por_descricao("PID-2395", atual + "\nnova"))
            self.assertEqual(falso.escritas()[0][3], {"description": atual + "\nnova"})

    def test_criar_ticket_de_versao_no_pid(self):
        with EngageFalso() as falso:
            engage.criar_valor("PID", "v26.4.017")
            chave = engage.criar("PID", "Versão - 21/12", "--- Insider ---", "tarefa", "critica", "Hugo_Freitas",
                                 {"Projeto": "Release e CI/CD", "Versão": "v26.4.017"})
            self.assertEqual(chave, "PID-9001")
            metodo, caminho, _, corpo = falso.escritas()[-1]
            self.assertEqual((metodo, caminho), ("POST", "projects/PID/issues"))
            nova = next(o["id"] for f in falso.projetos["PID"]["project"]["fields"] if f["id"] == ID_VERSAO_PID
                        for o in f["options"] if o["name"] == "v26.4.017")
            self.assertEqual(corpo, {"title": "Versão - 21/12", "description": "--- Insider ---", "type": "tarefa",
                                     "priority": "critica", "assigneeId": ID_HUGO,
                                     "fields": {ID_PROJETO_PID: ID_RELEASE_PID, ID_VERSAO_PID: nova}})

    def test_criar_com_estado_manda_o_id_do_estado(self):
        with EngageFalso() as falso:
            engage.criar("WEB", "t", "d", "bug", "baixa", "Claude_Bot", {"Ambiente de Teste": "Alpha"}, estado="Apto para teste")
            corpo = falso.escritas()[-1][3]
        self.assertEqual(corpo["stateId"], "6b231391d2de693f938cc64c")
        self.assertEqual(corpo["assigneeId"], "6b0f6d90ba28e44feb156c79")

    def test_estado_desconhecido_sai_com_4(self):
        with EngageFalso() as falso:
            codigo, mensagem = saida_de(engage.criar, "WEB", "t", "d", "bug", "baixa", "Claude_Bot", {}, estado="Nada")
            self.assertEqual(codigo, 4)
            self.assertIn("Nada", mensagem)
            self.assertEqual(falso.escritas(), [])

    def test_responsavel_desconhecido_sai_com_4(self):
        with EngageFalso() as falso:
            codigo, mensagem = saida_de(engage.criar, "PID", "t", "d", "tarefa", "critica", "Ninguem_Aqui", {})
            self.assertEqual(codigo, 4)
            self.assertIn("Ninguem_Aqui", mensagem)
            self.assertEqual(falso.escritas(), [])


if __name__ == "__main__":
    unittest.main()
