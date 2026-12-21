import contextlib, datetime, io, unittest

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


if __name__ == "__main__":
    unittest.main()
