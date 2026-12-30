import os, pathlib, subprocess, tempfile, unittest

MONTAR = pathlib.Path(__file__).resolve().parent.parent / "skills" / "montar-versao" / "scripts" / "montar.sh"
ULTIMA, NOVA = "ai-v2026.2.026.099", "ai-v2026.2.026.100"


class ServicoComTagPropria(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = pathlib.Path(pasta.name)
        self.conf = self.pasta / "projetos.conf"
        self.conf.write_text("nectar-ai entra nectar-ai producao=master tag=ai-v  # tag própria\n")
        (self.pasta / "gitconfig").write_text("[user]\nname = Teste\nemail = teste@exemplo.com\n"
                                              "[init]\ndefaultBranch = master\n")
        self.ambiente = {**{k: v for k, v in os.environ.items() if k not in ("ALPHA", "SEM_PROMOVER")},
                         "GIT_CONFIG_GLOBAL": str(self.pasta / "gitconfig"), "PREPARAR_CONF": str(self.conf)}
        self.origem, self.dev, self.clone = (self.pasta / n for n in ("nectar-ai.git", "dev", "nectar-ai"))
        self.git(self.pasta, "init", "-q", "--bare", str(self.origem))
        self.git(self.pasta, "clone", "-q", str(self.origem), str(self.dev))
        self.gravar("master", "VERSION", ULTIMA + "\n", f"chore(version): bump pra {ULTIMA}")
        self.git(self.dev, "tag", "-a", ULTIMA, "-m", "publicado")
        self.git(self.dev, "branch", "alpha")
        self.publicar()
        self.git(self.pasta, "clone", "-q", str(self.origem), str(self.clone))

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                              env=self.ambiente).stdout.strip()

    def gravar(self, ramo, arquivo, texto, mensagem):
        if self.git(self.dev, "branch", "--show-current") != ramo:
            self.git(self.dev, "checkout", "-q", ramo)
        (self.dev / arquivo).write_text(texto)
        self.git(self.dev, "add", arquivo)
        self.git(self.dev, "commit", "-q", "-m", mensagem)

    def publicar(self):
        self.git(self.dev, "push", "-q", "origin", "--all")
        self.git(self.dev, "push", "-q", "origin", "--tags")

    def montar(self, *args):
        return subprocess.run(["bash", str(MONTAR), *args], capture_output=True, text=True,
                              env={**self.ambiente, "REPO": str(self.clone)})

    def no_origin(self):
        return self.git(self.origem, "for-each-ref", "--format=%(refname) %(objectname)")

    def sem_sobra_de_worktree(self):
        self.assertEqual(len(self.git(self.clone, "worktree", "list").splitlines()), 1)

    def test_fast_forward_leva_a_alpha_com_bump_e_tag_anotada(self):
        self.gravar("alpha", "a.txt", "a", "fix(sdr): algo (DEL-2, WEB-7)")
        self.gravar("alpha", "b.txt", "b", "fix: outra em UTF-8 (DEL-1, NEC-7)")
        self.publicar()
        r = self.montar("servico", "v26.4.019")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("fast-forward", r.stdout)
        self.assertEqual(self.git(self.origem, "cat-file", "-t", NOVA), "tag")
        self.assertEqual(self.git(self.origem, "rev-parse", f"{NOVA}^{{commit}}"), self.git(self.origem, "rev-parse", "master"))
        self.assertEqual(self.git(self.origem, "rev-parse", "master~1"), self.git(self.origem, "rev-parse", "alpha"))
        self.assertEqual(self.git(self.origem, "show", "master:VERSION"), NOVA)
        self.assertEqual(self.git(self.origem, "show", "--format=", "--name-only", "master"), "VERSION")
        self.assertEqual(self.git(self.origem, "log", "-1", "--format=%s", "master"),
                         f"chore(version): bump pra {NOVA} (v26.4.019: DEL-1, DEL-2, NEC-7)")
        self.assertEqual(self.git(self.origem, "tag", "-l", "--format=%(contents:subject)", NOVA),
                         f"{NOVA}: v26.4.019: DEL-1, DEL-2, NEC-7")
        self.assertEqual(self.git(self.origem, "tag", "-l", "v26*"), "")
        self.sem_sobra_de_worktree()

    def test_master_que_andou_recebe_merge_da_alpha(self):
        self.gravar("alpha", "a.txt", "a", "fix: na alpha (DEL-1)")
        self.gravar("master", "m.txt", "m", "fix: na master (DEL-9)")
        self.publicar()
        antes = self.git(self.origem, "rev-parse", "master")
        r = self.montar("servico", "v26.4.019")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.git(self.origem, "log", "-1", "--format=%P", "master~1").split(),
                         [antes, self.git(self.origem, "rev-parse", "alpha")])
        self.assertEqual(self.git(self.origem, "ls-tree", "--name-only", "master").split(), ["VERSION", "a.txt", "m.txt"])
        self.assertIn("DEL-1, DEL-9", self.git(self.origem, "log", "-1", "--format=%s", "master"))
        self.sem_sobra_de_worktree()

    def test_so_a_master_andou_e_ganha_tag_sem_merge(self):
        self.gravar("master", "m.txt", "m", "fix: na master (DEL-9)")
        self.publicar()
        antes = self.git(self.origem, "rev-parse", "master")
        r = self.montar("servico", "v26.4.019")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.git(self.origem, "rev-parse", "master~1"), antes)

    def test_conflito_nao_publica_nada_e_lista_os_arquivos(self):
        self.gravar("alpha", "igual.txt", "alpha", "fix: na alpha")
        self.gravar("master", "igual.txt", "master", "fix: na master")
        self.publicar()
        antes = self.no_origin()
        for args in (("servico", "v26.4.019"), ("servico", "--plano", "v26.4.019")):
            r = self.montar(*args)
            self.assertEqual(r.returncode, 3, r.stderr)
            self.assertIn("  igual.txt\n", r.stderr)
            self.assertEqual(self.no_origin(), antes)
            self.assertEqual(self.git(self.clone, "tag", "-l", NOVA), "")
            self.sem_sobra_de_worktree()

    def test_plano_mostra_e_nao_cria(self):
        self.gravar("alpha", "a.txt", "a", "fix: na alpha (DEL-1)")
        self.gravar("master", "m.txt", "m", "fix: na master")
        self.publicar()
        antes = self.no_origin()
        r = self.montar("servico", "--plano", "v26.4.019")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"{NOVA} (v26.4.019: DEL-1)", r.stdout)
        self.assertIn("andou 1 commit(s) fora da alpha", r.stdout)
        self.assertEqual(self.no_origin(), antes)
        self.assertEqual(self.git(self.clone, "tag", "-l", NOVA), "")

    def test_sem_nada_novo_nao_cria_tag_nem_rodando_de_novo(self):
        r = self.montar("servico", "v26.4.019")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"Nada desde {ULTIMA}; sem tag nova", r.stdout)
        self.gravar("alpha", "a.txt", "a", "fix: na alpha")
        self.publicar()
        self.montar("servico", "v26.4.019")
        self.assertIn(f"Nada desde {NOVA}; sem tag nova", self.montar("servico", "v26.4.019").stdout)
        self.assertEqual(self.git(self.origem, "tag", "-l").split(), [ULTIMA, NOVA])

    def test_master_que_anda_no_meio_recusa_o_push_e_nada_sobe(self):
        self.gravar("alpha", "a.txt", "a", "fix: na alpha")
        self.publicar()
        self.gravar("master", "m.txt", "m", "fix: entrou no meio")
        gancho = self.clone / ".git" / "hooks" / "pre-push"
        gancho.write_text(f"#!/bin/sh\nunset GIT_DIR\ngit -C '{self.dev}' push -q origin master\n")
        gancho.chmod(0o755)
        r = self.montar("servico", "v26.4.019")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("nada subiu", r.stderr)
        self.assertEqual(self.git(self.origem, "log", "-1", "--format=%s", "master"), "fix: entrou no meio")
        self.assertEqual(self.git(self.origem, "tag", "-l").split(), [ULTIMA])
        self.assertEqual(self.git(self.clone, "tag", "-l").split(), [ULTIMA])
        self.sem_sobra_de_worktree()

    def test_ultima_tag_fora_da_master_e_recusada(self):
        self.gravar("alpha", "a.txt", "a", "fix: na alpha")
        self.git(self.dev, "tag", "-a", NOVA, "-m", "publicada da alpha")
        self.publicar()
        r = self.montar("servico", "v26.4.019")
        self.assertEqual(r.returncode, 2)
        self.assertIn("não está na origin/master", r.stderr)

    def test_hotfix_de_servico_com_tag_propria_e_recusado(self):
        r = self.montar("hotfix", "HEAD")
        self.assertEqual(r.returncode, 2)
        self.assertIn("tag própria", r.stderr)


if __name__ == "__main__":
    unittest.main()
