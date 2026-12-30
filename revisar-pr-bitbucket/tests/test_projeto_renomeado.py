import contextlib, io, os, pathlib, sys, tempfile, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import bitbucket, corrigir, porta_tracker


class Chaves(unittest.TestCase):
    def test_sigla_antiga_vira_a_nova_com_o_mesmo_numero(self):
        self.assertEqual(porta_tracker.tickets_em("agente/WEB-31102 corrige salvar"), ["NEC-31102"])
        self.assertEqual(porta_tracker.tickets_em("agente/NEC-31102 corrige salvar"), ["NEC-31102"])

    def test_as_duas_siglas_sao_um_ticket_so_na_ordem_do_texto(self):
        self.assertEqual(porta_tracker.tickets_em("DEL-7 WEB-5 NEC-5 WEB-51"), ["DEL-7", "NEC-5", "NEC-51"])

    def test_outros_projetos_ficam_como_estao(self):
        self.assertEqual(porta_tracker.chave_atual("DEL-2594"), "DEL-2594")
        self.assertEqual(porta_tracker.chaves_equivalentes("DEL-2594"), ["DEL-2594"])

    def test_equivalentes_valem_nos_dois_sentidos(self):
        self.assertEqual(porta_tracker.chaves_equivalentes("NEC-5"), ["NEC-5", "WEB-5"])
        self.assertEqual(porta_tracker.chaves_equivalentes("WEB-5"), ["NEC-5", "WEB-5"])

    def test_texto_que_nao_e_chave_nao_muda(self):
        self.assertEqual(porta_tracker.chaves_equivalentes("web"), ["web"])
        self.assertEqual(porta_tracker.chaves_equivalentes("WEB"), ["WEB"])


class DiagnosticoDoBugfix(unittest.TestCase):
    def pasta_citada(self, pasta, branch):
        with tempfile.TemporaryDirectory() as tmp:
            diag = pathlib.Path(tmp) / "trabalho" / pasta
            diag.mkdir(parents=True)
            with mock.patch.object(corrigir, "BUGFIX", pathlib.Path(tmp)):
                return str(diag) in corrigir.author("7", branch)

    def test_branch_e_pasta_com_siglas_diferentes(self):
        self.assertTrue(self.pasta_citada("WEB-5", "agente/NEC-5"))
        self.assertTrue(self.pasta_citada("NEC-5", "agente/WEB-5"))
        self.assertTrue(self.pasta_citada("WEB-5", "agente/WEB-5"))

    def test_outro_numero_nao_serve(self):
        self.assertFalse(self.pasta_citada("WEB-51", "agente/NEC-5"))


class Relacionados(unittest.TestCase):
    def citados(self, *grep):
        pr = {"id": 8, "title": "WEB-5 corrige salvar", "author": {"display_name": "Dev"},
              "source": {"branch": {"name": "fix/salvar"}}, "destination": {"branch": {"name": "alpha"}}}
        saida = io.StringIO()
        argv = ["bitbucket.py", "--repo", "empresa/repo", "related", "7"]
        for g in grep:
            argv += ["--grep", g]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(bitbucket, "call", return_value=(200, {**pr, "id": 7})), \
                mock.patch.object(bitbucket, "open_prs", return_value=[pr]), \
                mock.patch.object(bitbucket, "changed_files", side_effect=lambda dest, b: set()), \
                mock.patch.object(bitbucket, "git", return_value=""), contextlib.redirect_stdout(saida):
            bitbucket.main()
        return saida.getvalue()

    def test_ticket_novo_acha_pr_com_a_sigla_antiga(self):
        self.assertIn("cita: NEC-5", self.citados("NEC-5"))

    def test_termo_comum_continua_literal(self):
        self.assertIn("cita: salvar", self.citados("salvar"))
        self.assertNotIn("cita:", self.citados("NEC-6"))


if __name__ == "__main__":
    unittest.main()
