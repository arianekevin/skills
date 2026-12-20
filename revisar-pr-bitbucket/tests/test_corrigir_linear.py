import os, pathlib, subprocess, sys, tempfile, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import bitbucket, corrigir

HERDADO = "fix(produtos): grade da oportunidade respeita a ordem dos campos personalizados"
PROPRIO = "feat(chatbot): esconde os Agentes de atendimento do nChat"
TITULO = "feat(chatbot): esconde os Agentes de atendimento do nChat até a liberação"


def run(tree, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "Dev", "GIT_AUTHOR_EMAIL": "dev@x", "GIT_COMMITTER_NAME": "Dev",
           "GIT_COMMITTER_EMAIL": "dev@x", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", *args], cwd=tree, env=env, check=True, capture_output=True, text=True).stdout.strip()


def commit(tree, name, msg):
    (pathlib.Path(tree) / name).write_text(msg + "\n")
    run(tree, "add", name)
    run(tree, "commit", "-q", "-m", msg)
    return run(tree, "rev-parse", "HEAD")


class LinearTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tree = self.tree = self.tmp.name
        run(tree, "init", "-q", "-b", "alpha")
        commit(tree, "base.txt", "base")
        run(tree, "checkout", "-q", "-b", "outra")
        commit(tree, "produtos.txt", HERDADO)
        run(tree, "checkout", "-q", "alpha")
        run(tree, "merge", "-q", "--squash", "outra")
        run(tree, "commit", "-q", "-m", HERDADO + " (#2040)")
        self.alpha = run(tree, "rev-parse", "HEAD")
        run(tree, "checkout", "-q", "-b", "pr", "outra")
        self.head = commit(tree, "chatbot.txt", PROPRIO)
        run(tree, "merge", "-q", "--no-edit", "alpha")

    def tearDown(self):
        self.tmp.cleanup()

    def linear(self, call):
        with mock.patch.object(bitbucket, "call", call), \
                mock.patch.object(bitbucket, "resolve_repo", return_value="empresa/repo"):
            sha = corrigir.linear(self.tree, "alpha", self.head, 2047, "Corretor", "corretor@x")
        self.assertTrue(sha)
        self.assertEqual(run(self.tree, "rev-parse", f"{sha}^"), self.alpha)
        return run(self.tree, "log", "-1", "--format=%B", sha)

    def test_titulo_do_pr_vira_assunto(self):
        call = mock.Mock(return_value=(200, {"title": f"  {TITULO} "}))
        msg = self.linear(call)
        self.assertEqual(msg.splitlines()[0], TITULO)
        self.assertNotIn("Commits do PR", msg)
        self.assertNotIn(HERDADO, msg)
        call.assert_called_once_with("GET", "empresa/repo/pullrequests/2047", params={"fields": "title"})

    def test_sem_titulo_usa_o_commit_da_ponta(self):
        msg = self.linear(mock.Mock(return_value=(404, "not found")))
        self.assertEqual(msg.splitlines()[0], PROPRIO)
        self.assertNotIn("Commits do PR", msg)

    def test_bitbucket_fora_usa_o_commit_da_ponta(self):
        msg = self.linear(mock.Mock(side_effect=OSError("rede")))
        self.assertEqual(msg.splitlines()[0], PROPRIO)


if __name__ == "__main__":
    unittest.main()
