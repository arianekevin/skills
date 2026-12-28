import os, pathlib, shutil, subprocess, tempfile, unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "skills" / "montar-versao" / "scripts"
POM = "<project><artifactId>nectar-crm</artifactId>\n<version>26.4.016</version></project>\n"
PREPARAR_FALSO = """import os, sys
if "--preparada" in sys.argv:
    print("v26.4.017")
elif "--candidatos" in sys.argv:
    print("sparknectarbi\\t2\\torigin/alpha\\t/clone\\t-")
elif "--subida" in sys.argv:
    print("segunda\\t28/12")
else:
    print("MAPA", " ".join(sys.argv[1:]), "SEM_SERVICO=" + os.environ.get("SEM_SERVICO", "").strip())
"""


class MapaNoPlanoDaMontagem(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = pathlib.Path(pasta.name)
        self.scripts = self.pasta / "scripts"
        self.scripts.mkdir()
        shutil.copy(SCRIPTS / "montar.sh", self.scripts)
        (self.scripts / "preparar.py").write_text(PREPARAR_FALSO)
        self.origem, self.crm = self.pasta / "origem.git", self.pasta / "nectarcrm"
        subprocess.run(["git", "init", "-q", "--bare", str(self.origem)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "alpha", str(self.crm)], check=True)
        (self.crm / "pom.xml").write_text(POM)
        self.git("remote", "add", "origin", str(self.origem))
        self.git("add", "pom.xml")
        self.git("commit", "-q", "-m", "chore: bump versao para 26.4.016")
        self.git("tag", "v26.4.016")
        self.git("push", "-q", "origin", "alpha", "--tags")

    def git(self, *args):
        identidade = ["-c", "user.name=Teste", "-c", "user.email=teste@exemplo.com", "-c", "commit.gpgsign=false",
                      "-c", "tag.gpgsign=false"]
        return subprocess.run(["git", "-C", str(self.crm), *identidade, *args], check=True, capture_output=True,
                              text=True).stdout

    def principal(self, **ambiente):
        limpo = {k: v for k, v in os.environ.items() if k not in ("SERVICOS", "SEM_SERVICO", "SEM_ENGAGE", "ALPHA")}
        r = subprocess.run(["bash", str(self.scripts / "montar.sh"), "principal", "--plano"], capture_output=True, text=True,
                           env={**limpo, "REPO": str(self.crm), "POM": "pom.xml", **ambiente})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.git("tag", "-l").split(), ["v26.4.016"])
        return r.stdout

    def test_plano_da_principal_mostra_o_mapa_sem_tirar_servico(self):
        self.assertIn("MAPA --versao v26.4.017 --montagem --plano SEM_SERVICO=\n", self.principal())

    def test_plano_com_os_servicos_escolhidos_tira_os_outros(self):
        self.assertIn("SEM_SERVICO=sparknectarbi\n", self.principal(SERVICOS="nenhum"))

    def test_sem_engage_nao_ha_mapa(self):
        self.assertNotIn("MAPA", self.principal(SEM_ENGAGE="1"))


if __name__ == "__main__":
    unittest.main()
