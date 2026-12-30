import contextlib, dataclasses, datetime, io, json, os, pathlib, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
COMUM = pathlib.Path(os.environ.get("ESTEIRA_COMUM") or "~/esteira/comum").expanduser()
sys.path.insert(0, str(SCRIPTS))
if str(COMUM) not in sys.path:
    sys.path.append(str(COMUM))

try:
    from esteira_comum.tracker import abrir as abrir_porta
    from esteira_comum.tracker.simulador import TOKEN_ARI, TOKEN_BOT, TOKEN_MEMBER, Simulador
except ImportError:
    Simulador = None

import bitbucket, porta_tracker, prioridade

ESTADOS_NEC = [("Novo", "aberto"), ("Em teste", "em_andamento"), ("Reprovado", "aberto"), ("Finalizado", "resolvido")]
CENARIO = {
    "projetos": [{"chave": "NEC", "nome": "Nectar", "espelhado": True, "estados": ESTADOS_NEC, "campos": []}],
    "usuarios": [{"apelido": "ana.teste", "nome": "Ana Teste", "papel": "editor"}],
    "tickets": [
        {"chave": "ETE-1", "titulo": "Botão salvar some", "estado": "Em teste", "prioridade": "critica",
         "campos": {"Solicitante": ["Cliente Exemplo"], "PrazoSLA": "2026-12-20"},
         "comentarios": [
             {"autor": "ana.teste", "quando": "-3h",
              "texto": "PR https://bitbucket.org/empresa/repo/pull-requests/123 e commit `abcdef1`"},
             {"autor": "claudebot", "quando": "-2h",
              "texto": "O PR #7 recebeu pedido de mudança na revisão automática: https://bb/pr/7\n\nvelho"},
             {"autor": "ana.teste", "quando": "-1h",
              "texto": "O PR #7 recebeu pedido de mudança na revisão automática: citado por humano"}]},
        {"chave": "ETE-2", "titulo": "Já entregue", "estado": "Finalizado", "prioridade": "normal"},
        {"chave": "ETE-3", "titulo": "Na versão", "estado": "Novo", "prioridade": "alta",
         "campos": {"Solicitante": ["NectarCRM"], "Versão": "v26.4.100"}},
        {"chave": "NEC-5", "titulo": "Espelho", "estado": "Novo", "prioridade": "baixa"},
    ],
}

AMBIENTE_REAL = ("ENGAGE_URL", "ENGAGE_TOKEN_BOT", "ENGAGE_TOKEN_ARI", "ENGAGE_BOT_USA_ARI", "YOUTRACK_URL",
                 "YOUTRACK_TOKEN_BOT", "BUGFIX_YOUTRACK_TOKEN", "PROJETOS_YOUTRACK_TOKEN", "YOUTRACK_API_TOKEN",
                 "YOUTRACK_TOKEN_ARI", "YOUTRACK_WRITE_TOKEN", "REVISOR_PULADOS")


@unittest.skipIf(Simulador is None, f"esteira_comum não encontrado em {COMUM}")
class ComSimulador(unittest.TestCase):
    tokens = {"ENGAGE_TOKEN_BOT": "bot", "ENGAGE_TOKEN_ARI": "ari"}

    def setUp(self):
        self.sim = Simulador(json.loads(json.dumps(CENARIO))).subir()
        self.sim.estado.issues["WEB-5"] = self.sim.estado.issues["NEC-5"]
        self.addCleanup(self.sim.derrubar)
        self.pasta = pathlib.Path(tempfile.mkdtemp(prefix="revisor-porta-teste-"))
        self.addCleanup(shutil.rmtree, self.pasta, True)
        conf = self.pasta / "tracker.conf"
        conf.write_text('padrao = "youtrack"\n[prefixos]\nETE = "engage"\nWEB = "engage"\nNEC = "engage"\n'
                        '[youtrack]\nvirados = ["ETE", "WEB", "NEC"]\n'
                        '[engage]\nlink_ticket = "/admin/tracker/issues?issue={chave}"\n')
        valores = {"bot": TOKEN_BOT, "ari": TOKEN_ARI, "member": TOKEN_MEMBER}
        linhas = [f"ENGAGE_URL={self.sim.url}"] + [f"{k}={valores[v]}" for k, v in self.tokens.items()]
        (self.pasta / "env.engage").write_text("\n".join(linhas) + "\n")
        (self.pasta / "env.youtrack").write_text("YOUTRACK_URL=http://127.0.0.1:9\n")
        self.env = {k: v for k, v in os.environ.items() if k not in AMBIENTE_REAL}
        self.env.update({"ESTEIRA_COMUM": str(COMUM), "ESTEIRA_TRACKER_CONF": str(conf),
                         "ESTEIRA_TRACKER_PESSOAS": str(COMUM / "config" / "pessoas.toml"),
                         "ESTEIRA_ENGAGE_ENV": str(self.pasta / "env.engage"),
                         "ESTEIRA_YOUTRACK_ENV": str(self.pasta / "env.youtrack"),
                         "ESTEIRA_ESTADO": str(self.pasta / "estado"), "REVISOR_DIR": str(self.pasta / "revisor")})
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        porta_tracker._abertos.clear()
        prioridade._known.clear()
        self.addCleanup(porta_tracker._abertos.clear)

    def leitor(self):
        return abrir_porta(ensaio=True)

    def comentarios(self, chave):
        return [c.texto for c in self.leitor().comentarios(chave)]

    def estado(self, chave):
        return self.leitor().exigir_ticket(chave).estado

    def escritas(self):
        return [(m, c) for m, c in self.sim.estado.chamadas if m != "GET"]


class Leitura(ComSimulador):
    def baixar(self, *ids, env=None):
        out = self.pasta / "issues"
        r = subprocess.run([sys.executable, str(SCRIPTS / "youtrack.py"), "--ids", *ids, "--out", str(out)],
                           env=env or self.env, capture_output=True, text=True, timeout=60)
        return r, out

    def test_json_no_formato_antigo_e_linha_impressa(self):
        r, out = self.baixar("ETE-1", "ETE-2")
        self.assertEqual(r.returncode, 0, r.stderr)
        linhas = r.stdout.splitlines()
        self.assertEqual(linhas[0], "ETE-1 | 1 - Urgente | Em teste | PRs=123 | commits=abcdef1 | Botão salvar some")
        self.assertEqual(linhas[1], "ETE-2 | 3 - Média | Finalizado | PRs=- | commits=- | Já entregue")
        d = json.loads((out / "ETE-1.json").read_text())
        self.assertEqual(d["idReadable"], "ETE-1")
        self.assertEqual(d["summary"], "Botão salvar some")
        campos = {c["name"]: c["value"] for c in d["customFields"]}
        self.assertEqual(campos["State"], {"name": "Em teste"})
        self.assertEqual(campos["Priority"], {"name": "1 - Urgente"})
        self.assertEqual(campos["Solicitante"], [{"name": "Cliente Exemplo"}])
        self.assertIsInstance(campos["PrazoSLA"], int)
        self.assertEqual([c["author"]["login"] for c in d["comments"]], ["ana.teste", "claudebot", "ana.teste"])
        self.assertTrue(all(isinstance(c["created"], int) for c in d["comments"]))
        self.assertEqual(d["tracker"], "engage")
        self.assertIsNone(d["resolved"])
        self.assertIsInstance(json.loads((out / "ETE-2.json").read_text())["resolved"], int)

    def test_ticket_que_nao_existe_nao_derruba_os_outros(self):
        r, out = self.baixar("ETE-404", "ETE-3")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ETE-404 | ERRO TicketNaoExiste", r.stderr)
        self.assertTrue(r.stdout.startswith("ETE-3 | 2 - Alta | Novo |"))
        self.assertFalse((out / "ETE-404.json").exists())

    def test_leitura_nao_escreve(self):
        self.baixar("ETE-1", "WEB-5")
        self.assertEqual(self.escritas(), [])

    def test_sem_porta_para_com_mensagem(self):
        r, _ = self.baixar("ETE-1", env={**self.env, "ESTEIRA_COMUM": str(self.pasta / "nao-existe")})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ESTEIRA_COMUM", r.stderr)
        self.assertIn(str(self.pasta / "nao-existe"), r.stderr)

    def test_link_do_engage_vira_id(self):
        out = self.pasta / "issues"
        r = subprocess.run([sys.executable, str(SCRIPTS / "youtrack.py"), "--url",
                            f"{self.sim.url}/admin/tracker/issues?issue=ETE-3", "--out", str(out)],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((out / "ETE-3.json").exists())


    def test_chave_antiga_e_nova_leem_o_mesmo_ticket(self):
        r, out = self.baixar("WEB-5", "NEC-5")
        self.assertEqual(r.returncode, 0, r.stderr)
        lidos = [json.loads((out / f"{chave}.json").read_text())["idReadable"] for chave in ("WEB-5", "NEC-5")]
        self.assertEqual(lidos, ["NEC-5", "NEC-5"])


class Prioridade(ComSimulador):
    def test_cliente_urgente_com_prazo(self):
        prazo = int(datetime.datetime(2026, 12, 20, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        self.assertEqual(prioridade.ticket_rank("ETE-1"), (0, 1, prazo))

    def test_interno_na_versao(self):
        self.assertEqual(prioridade.ticket_rank("ETE-3"), (1, 2, float("inf")))

    def test_ilegivel_fica_desconhecido(self):
        self.assertEqual(prioridade.ticket_rank("ETE-404"), prioridade.UNKNOWN)

    def test_menor_entre_tickets(self):
        self.assertEqual(prioridade.tickets_rank(["ETE-3", "ETE-1"])[0], 0)


class Resolvido(ComSimulador):
    def setUp(self):
        super().setUp()
        os.environ.setdefault("REVISOR_CLONE", str(self.pasta))
        import cron
        self.cron = cron

    def test_fechado(self):
        quando, estado = self.cron.resolved("ETE-2")
        self.assertIsInstance(quando, datetime.datetime)
        self.assertEqual(estado, "Finalizado")

    def test_aberto(self):
        self.assertEqual(self.cron.resolved("ETE-1"), (None, "Em teste"))

    def test_inexistente(self):
        self.assertEqual(self.cron.resolved("ETE-404"), (None, None))

    def test_indisponivel(self):
        self.sim.estado.falhas.append({"metodo": "GET", "caminho": "/issues/ETE-2$", "status": 503, "vezes": 99})
        self.assertEqual(self.cron.resolved("ETE-2"), (None, None))


PR = {"source": {"branch": {"name": "agente/ETE-1-salvar"}}, "title": "ETE-1 WEB-5 ETE-2 corrige salvar",
      "links": {"html": {"href": "https://bitbucket.org/empresa/repo/pull-requests/7"}}}


class Retrabalho(ComSimulador):
    def setUp(self):
        super().setUp()
        os.environ.update({"REVISOR_TICKET_PROJETOS": "ETE,WEB", "REVISOR_TICKET_REWORK": "Reprovado"})

    def rodar(self, projetos=None):
        if projetos is not None:
            os.environ["REVISOR_TICKET_PROJETOS"] = projetos
        saida = io.StringIO()
        with mock.patch.object(bitbucket, "call", return_value=(200, PR)), \
                mock.patch.object(bitbucket, "paginate", return_value=[{"content": {"raw": "achado: falta validar"}}]), \
                contextlib.redirect_stdout(saida):
            bitbucket.ticket_rework("empresa/repo/pullrequests", "7")
        return saida.getvalue()

    def pulados(self):
        caminho = self.pasta / "revisor" / "pulados-engage.jsonl"
        return [json.loads(l) for l in caminho.read_text().splitlines()] if caminho.exists() else []


class RetrabalhoComBot(Retrabalho):
    tokens = {"ENGAGE_TOKEN_BOT": "bot", "ENGAGE_TOKEN_ARI": "ari"}

    def test_comenta_apaga_o_aviso_anterior_do_agente_e_muda_estado(self):
        out = self.rodar("ETE")
        self.assertIn("ticket ETE-1: comentário e estado = Reprovado", out)
        textos = self.comentarios("ETE-1")
        self.assertFalse(any("velho" in t for t in textos))
        self.assertTrue(any("citado por humano" in t for t in textos))
        novo = [t for t in textos if "achado: falta validar" in t]
        self.assertEqual(len(novo), 1)
        self.assertTrue(novo[0].startswith("O PR #7 recebeu pedido de mudança na revisão automática: "
                                           "https://bitbucket.org/empresa/repo/pull-requests/7"))
        self.assertRegex(novo[0], r"\n\n_🤖 [^_\n]+_\Z")
        self.assertEqual(self.estado("ETE-1"), "Reprovado")

    def test_segunda_rodada_reconhece_pelo_rodape_e_deixa_um_aviso_so(self):
        porta = porta_tracker.abrir()
        ler = porta.comentarios
        with mock.patch.object(porta, "comentarios", lambda t: [dataclasses.replace(c, meu=False) for c in ler(t)]):
            self.rodar("ETE")
            self.rodar("ETE")
        self.assertEqual(sum("achado: falta validar" in t for t in self.comentarios("ETE-1")), 1)

    def test_resolvido_so_comenta(self):
        out = self.rodar("ETE")
        self.assertIn("ticket ETE-2: comentário (estado mantido: Finalizado)", out)
        self.assertEqual(self.estado("ETE-2"), "Finalizado")
        self.assertEqual(len(self.comentarios("ETE-2")), 1)

    def test_espelhado_vira_pulado_sem_escrever(self):
        out = self.rodar("WEB")
        self.assertIn("ticket NEC-5: PULADO ProjetoEspelhado", out)
        self.assertEqual(self.escritas(), [])
        self.assertEqual([(p["ticket"], p["decisao"], p["erro"], p["origem"]) for p in self.pulados()],
                         [("NEC-5", "retrabalho", "ProjetoEspelhado", "revisor")])

    def test_projeto_configurado_pela_sigla_nova_acha_o_pr_com_a_antiga(self):
        self.assertIn("ticket NEC-5: PULADO ProjetoEspelhado", self.rodar("NEC"))

    def test_pr_com_as_duas_siglas_e_um_ticket_so(self):
        with mock.patch.dict(PR, title="NEC-5 WEB-5 corrige salvar"):
            out = self.rodar("WEB,NEC")
        self.assertEqual(out.count("ticket "), 1, out)
        self.assertIn("ticket NEC-5: ", out)

    def test_pulado_nao_repete_no_registro(self):
        self.rodar("WEB")
        self.rodar("WEB")
        self.assertEqual(len(self.pulados()), 1)

    def test_sem_projeto_configurado_nao_toca_no_tracker(self):
        self.assertEqual(self.rodar(""), "")
        self.assertEqual(self.sim.estado.chamadas, [])

    def test_post_state_termina_em_ok_mesmo_com_recusa(self):
        os.environ["REVISOR_TICKET_PROJETOS"] = "WEB"
        saida = io.StringIO()
        with mock.patch.object(bitbucket, "guard", return_value=True), \
                mock.patch.object(bitbucket, "call", side_effect=lambda m, u, **k: (200, PR)), \
                mock.patch.object(bitbucket, "paginate", return_value=[]), contextlib.redirect_stdout(saida):
            bitbucket.post_state("empresa/repo/pullrequests", "7", "request-changes")
        self.assertTrue(saida.getvalue().strip().endswith("7 ok"), saida.getvalue())

    def test_sem_porta_vira_pulado(self):
        with mock.patch.dict(sys.modules, {"esteira_comum": None, "esteira_comum.tracker": None}):
            out = self.rodar("ETE")
        self.assertIn("PULADO", out)
        self.assertIn("ESTEIRA_COMUM", out)
        self.assertEqual(self.escritas(), [])


class RetrabalhoSemTokenDoBot(Retrabalho):
    tokens = {"ENGAGE_TOKEN_ARI": "ari"}

    def test_pulado_sem_escrever(self):
        out = self.rodar("ETE")
        self.assertIn("ticket ETE-1: PULADO SemTokenDoBot", out)
        self.assertEqual(self.escritas(), [])
        self.assertEqual({p["erro"] for p in self.pulados()}, {"SemTokenDoBot"})

    def test_conta_da_ari_nao_e_usada_como_bot(self):
        self.rodar("ETE")
        self.assertEqual(len(self.comentarios("ETE-1")), 3)


class RetrabalhoBotSemPapel(Retrabalho):
    tokens = {"ENGAGE_TOKEN_BOT": "member", "ENGAGE_TOKEN_ARI": "ari"}

    def test_pulado_sem_permissao(self):
        out = self.rodar("ETE")
        self.assertIn("ticket ETE-1: PULADO SemPermissao", out)
        self.assertEqual(self.escritas(), [])


LOGIN_DO_TOKEN = {"Bearer token-leitura-ari": "ariane", "Bearer token-escrita-bot": "Claude_Bot"}
TICKET_WES = {
    "idReadable": "WES-10", "summary": "Tela de pedidos", "description": "passos", "created": 1765900000000,
    "updated": 1765990000000, "resolved": None, "project": {"shortName": "WES"}, "tags": [],
    "reporter": {"id": "1-1", "login": "ana.teste", "fullName": "Ana Teste"},
    "customFields": [
        {"name": "State", "$type": "StateIssueCustomField", "value": {"name": "Review", "isResolved": False}},
        {"name": "Priority", "$type": "SingleEnumIssueCustomField", "value": {"name": "2 - Alta"}},
        {"name": "Type", "$type": "SingleEnumIssueCustomField", "value": {"name": "Bug"}}],
    "links": [],
}
COMENTARIOS_WES = {"comments": [
    {"id": "4-1", "text": "commit `1234abc` na branch", "created": 1765900001000, "deleted": False,
     "author": {"id": "1-1", "login": "ana.teste", "fullName": "Ana Teste"}},
    {"id": "4-2", "text": "O PR #7 recebeu pedido de mudança na revisão automática: velho", "created": 1765900002000,
     "deleted": False, "author": {"id": "1-9", "login": "Claude_Bot", "fullName": "Claude Bot"}}]}


def youtrack_falso(pedido):
    m, c, f = pedido["metodo"], pedido["caminho"], (pedido["params"].get("fields") or [""])[0]
    if c == "/api/users/me":
        login = LOGIN_DO_TOKEN.get(pedido["autorizacao"])
        return (200, {"id": "1-9" if login == "Claude_Bot" else "1-2", "login": login}) if login else (401, {})
    if m == "GET" and c == "/api/issues/WES-10":
        return 200, COMENTARIOS_WES if f.startswith("comments(") else TICKET_WES
    if m == "POST" and c in ("/api/issues/WES-10/comments", "/api/issues/WES-10"):
        return 200, {"id": "4-99", "customFields": []}
    if m == "DELETE" and c.startswith("/api/issues/WES-10/comments/"):
        return 200, {}
    return 404, {"error": "Not Found"}


@unittest.skipIf(Simulador is None, f"esteira_comum não encontrado em {COMUM}")
class RotaYoutrack(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(COMUM / "tests"))
        from apoio_tracker import ServidorGravado
        self.servidor = ServidorGravado(youtrack_falso).__enter__()
        self.addCleanup(self.servidor.__exit__)
        self.pasta = pathlib.Path(tempfile.mkdtemp(prefix="revisor-porta-teste-"))
        self.addCleanup(shutil.rmtree, self.pasta, True)
        conf = self.pasta / "tracker.conf"
        conf.write_text('padrao = "youtrack"\n[prefixos]\nETE = "engage"\n[youtrack]\nlogin_bot = "Claude_Bot"\n'
                        'virados = ["ETE"]\n')
        (self.pasta / "env.vazio").write_text("")
        self.env = {k: v for k, v in os.environ.items() if k not in AMBIENTE_REAL}
        self.env.update({"ESTEIRA_COMUM": str(COMUM), "ESTEIRA_TRACKER_CONF": str(conf),
                         "ESTEIRA_TRACKER_PESSOAS": str(COMUM / "config" / "pessoas.toml"),
                         "ESTEIRA_ENGAGE_ENV": str(self.pasta / "env.vazio"),
                         "ESTEIRA_YOUTRACK_ENV": str(self.pasta / "env.vazio"),
                         "ESTEIRA_ESTADO": str(self.pasta / "estado"), "REVISOR_DIR": str(self.pasta / "revisor"),
                         "YOUTRACK_URL": self.servidor.url, "YOUTRACK_API_TOKEN": "token-leitura-ari",
                         "REVISOR_TICKET_PROJETOS": "WES", "REVISOR_TICKET_REWORK": "Needs rework"})
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        porta_tracker._abertos.clear()
        self.addCleanup(porta_tracker._abertos.clear)

    def escritas(self):
        return [p for p in self.servidor.pedidos if p["metodo"] != "GET"]

    def rodar(self):
        saida = io.StringIO()
        pr = {**PR, "title": "WES-10 corrige pedidos"}
        with mock.patch.object(bitbucket, "call", return_value=(200, pr)), \
                mock.patch.object(bitbucket, "paginate", return_value=[{"content": {"raw": "achado"}}]), \
                contextlib.redirect_stdout(saida):
            bitbucket.ticket_rework("empresa/repo/pullrequests", "7")
        return saida.getvalue()

    def test_leitura_pelo_youtrack(self):
        out = self.pasta / "issues"
        r = subprocess.run([sys.executable, str(SCRIPTS / "youtrack.py"), "--ids", "WES-10", "--out", str(out)],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "WES-10 | 2 - Alta | Review | PRs=- | commits=1234abc | Tela de pedidos")
        self.assertEqual(json.loads((out / "WES-10.json").read_text())["tracker"], "youtrack")
        self.assertEqual(self.escritas(), [])

    def test_escrita_sai_com_o_token_de_escrita_do_bot(self):
        os.environ["YOUTRACK_WRITE_TOKEN"] = "token-escrita-bot"
        out = self.rodar()
        self.assertIn("ticket WES-10: comentário e estado = Needs rework", out)
        escritas = self.escritas()
        self.assertEqual(sorted({(p["metodo"], p["caminho"]) for p in escritas}),
                         [("DELETE", "/api/issues/WES-10/comments/4-2"), ("POST", "/api/issues/WES-10"),
                          ("POST", "/api/issues/WES-10/comments")])
        self.assertEqual({p["autorizacao"] for p in escritas}, {"Bearer token-escrita-bot"})

    def test_sem_token_de_escrita_nao_escreve_com_o_token_da_ari(self):
        out = self.rodar()
        self.assertIn("ticket WES-10: PULADO SemTokenDoBot", out)
        self.assertEqual(self.escritas(), [])


if __name__ == "__main__":
    unittest.main()
