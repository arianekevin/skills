import json, pathlib, shutil, sys, tempfile, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import bitbucket, clone, corrigir

HEAD = "9468acc51ee8"
PR = {"state": "OPEN", "title": "feat: chatbot", "source": {"branch": {"name": "feat/chatbot"}},
      "destination": {"branch": {"name": "alpha"}}}


def git_falso(*args, cwd=None):
    if args[:2] == ("rev-parse", "--short=12"):
        return 0, HEAD
    return 0, ""


class PastaArquivadaDuranteASessao(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="corretor-arquivada-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.work_raiz = self.tmp / "correcao"
        self.work = self.work_raiz / "4440"
        self.work.mkdir(parents=True)
        (self.work / "achados.md").write_text("## PR (#4440)\n\nachado\n")
        (self.work / "marca.json").write_text(json.dumps({"commit": HEAD, "desde": "2026-12-17T19:28:09+00:00"}))
        self.sessoes = []
        self.patches = [
            mock.patch.object(corrigir, "WORK", self.work_raiz),
            mock.patch.object(corrigir, "TREES", self.tmp / "copias"),
            mock.patch.object(corrigir, "DIR", self.tmp),
            mock.patch.object(corrigir, "git", git_falso),
            mock.patch.object(corrigir, "bring", lambda tree, dest: None),
            mock.patch.object(corrigir, "tickets", lambda d, issues: None),
            mock.patch.object(corrigir, "author", lambda pr, branch: ""),
            mock.patch.object(corrigir, "log", lambda msg: None),
            mock.patch.object(corrigir, "publish", mock.Mock(side_effect=AssertionError("não devia publicar"))),
            mock.patch.object(corrigir, "session", self.sessao),
            mock.patch.object(clone, "fetch", lambda repo: (0, "")),
            mock.patch.object(bitbucket, "call", lambda *a, **k: (200, PR)),
            mock.patch.object(bitbucket, "resolve_repo", lambda repo: "empresa/repo"),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def arquivar_como_a_rodada(self):
        destino = self.work_raiz / "feitos" / "20261217-1630-4440-mudou"
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.work), str(destino))

    def sessao(self, cmd, prompt, cwd, env, out):
        self.sessoes.append(cmd)
        if self.arquivar_em == len(self.sessoes):
            self.arquivar_como_a_rodada()
        self.work.mkdir(parents=True, exist_ok=True)
        if cmd is corrigir.CORRETOR:
            (self.work / "resposta.md").write_text("resposta da volta\n")
        else:
            (self.work / "veredito.json").write_text(json.dumps({"estado": "reprovado", "motivo": "falta"}))
        return "saiu com 0"

    def test_rodada_arquiva_durante_o_corretor(self):
        self.arquivar_em = 1
        with self.assertRaises(corrigir.BranchAndou):
            corrigir.correct("empresa/repo/pullrequests", "4440", dry=False)
        self.assertEqual(len(self.sessoes), 1)

    def test_rodada_arquiva_durante_o_portao(self):
        self.arquivar_em = 2
        with self.assertRaises(corrigir.BranchAndou):
            corrigir.correct("empresa/repo/pullrequests", "4440", dry=False)
        self.assertEqual(len(self.sessoes), 2)


if __name__ == "__main__":
    unittest.main()
