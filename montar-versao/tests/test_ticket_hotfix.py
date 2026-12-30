import contextlib, datetime, io, unittest

from engage_falso import EngageFalso

import ticket_hotfix

HOJE = datetime.date(2026, 12, 21)
ID_HUGO = "69c182a54da3bad9ef2303a8"
ID_PROJETO_PID = "6b229fe825785e39371fd1e5"
ID_RELEASE_PID = "6b229fe825785e39371fd219"
ID_VERSAO_PID = "6b229fe825785e39371fd28d"


def rodar(*argv):
    saida = io.StringIO()
    with contextlib.redirect_stdout(saida):
        ticket_hotfix.main(list(argv), hoje=HOJE)
    return saida.getvalue()


def ticket_no_pid(falso, chave, titulo, descricao):
    falso.buscas["PID"].append({"key": chave, "title": titulo, "state": {"name": "Novo"}, "fieldValues": [],
                                "updatedAt": "2026-12-21T12:00:00Z"})
    falso._detalhe(chave)["description"] = descricao


class TicketDeHotfix(unittest.TestCase):
    def test_cria_no_pid_sem_versao_quando_o_valor_do_hotfix_nao_existe(self):
        with EngageFalso() as falso:
            saida = rodar("insider", "Imagem do crm", "v26.4.016.2", "NEC-31102")
            metodo, caminho, _, corpo = falso.escritas()[0]
        self.assertEqual(len(falso.escritas()), 1)
        self.assertEqual((metodo, caminho), ("POST", "projects/PID/issues"))
        self.assertEqual(corpo, {"title": "Hotfix - 21/12", "type": "tarefa", "priority": "critica",
                                 "assigneeId": ID_HUGO, "fields": {ID_PROJETO_PID: ID_RELEASE_PID},
                                 "description": "--- Insider ---\nImagem do crm: v26.4.016.2\n"
                                                "Tickets no hotfix: NEC-31102"})
        self.assertIn("PID-9001", saida)
        self.assertIn("/admin/tracker/issues?issue=PID-9001", saida)

    def test_cria_com_versao_quando_o_valor_do_hotfix_ja_existe(self):
        with EngageFalso() as falso:
            versao = next(f for f in falso.projetos["PID"]["project"]["fields"] if f["id"] == ID_VERSAO_PID)
            versao["options"].append({"id": "opcao-hotfix", "name": "v26.4.016.2", "color": None})
            rodar("insider", "Imagem do crm", "v26.4.016.2")
            corpo = falso.escritas()[0][3]
        self.assertEqual(corpo["fields"], {ID_PROJETO_PID: ID_RELEASE_PID, ID_VERSAO_PID: "opcao-hotfix"})

    def test_segundo_hotfix_do_dia_atualiza_o_mesmo_ticket_e_nao_mexe_no_de_versao(self):
        with EngageFalso() as falso:
            ticket_no_pid(falso, "PID-2416", "Hotfix - 21/12",
                          "--- Insider ---\nImagem do crm: v26.4.016.1\nTickets no hotfix: NEC-31104")
            ticket_no_pid(falso, "PID-2420", "Versão - 21/12", "--- Insider ---\nImagem do crm: v26.4.017")
            rodar("app", "Imagem do serviço nectar-reloaded", "v26.4.015.3", "NEC-31102")
            escritas = falso.escritas()
        self.assertEqual(len(escritas), 1)
        self.assertEqual(escritas[0][:2], ("PATCH", "issues/PID-2416"))
        self.assertEqual(escritas[0][3], {"description": "--- App ---\nImagem do serviço nectar-reloaded: v26.4.015.3\n\n"
                                                         "--- Insider ---\nImagem do crm: v26.4.016.1\n"
                                                         "Tickets no hotfix: NEC-31102, NEC-31104"})

    def test_mesmo_ticket_com_a_chave_antiga_e_a_atual_sai_uma_vez(self):
        with EngageFalso() as falso:
            ticket_no_pid(falso, "PID-2416", "Hotfix - 21/12", "--- Insider ---\nImagem do crm: v26.4.016.1\nTickets no hotfix: WEB-31104")
            rodar("insider", "Imagem do crm", "v26.4.016.2", "WEB-31102", "NEC-31104", "NEC-31102")
            descricao = falso.escritas()[0][3]["description"]
        self.assertTrue(descricao.endswith("\nTickets no hotfix: NEC-31102, NEC-31104"))

    def test_hotfix_igual_ao_que_ja_esta_no_ticket_nao_grava(self):
        with EngageFalso() as falso:
            ticket_no_pid(falso, "PID-2416", "Hotfix - 21/12", "--- Insider ---\nImagem do crm: v26.4.016.1")
            saida = rodar("insider", "Imagem do crm", "v26.4.016.1")
            self.assertEqual(falso.escritas(), [])
        self.assertIn("já estava em dia", saida)

    def test_plano_mostra_e_nao_grava(self):
        with EngageFalso() as falso:
            saida = rodar("--plano", "insider", "Imagem do crm", "v26.4.016.2", "NEC-31102")
            self.assertEqual(falso.escritas(), [])
        self.assertIn("criar no PID para Hugo_Freitas (Projeto: Release e CI/CD)", saida)
        self.assertIn("Imagem do crm: v26.4.016.2", saida)
        self.assertIn("(plano: nada gravado)", saida)


if __name__ == "__main__":
    unittest.main()
