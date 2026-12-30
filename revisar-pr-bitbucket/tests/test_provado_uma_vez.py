import contextlib, datetime, io, json, os, pathlib, sys, tempfile, time, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import cron

PR, COMMIT = "7", "a7c4d15fcd1d"


class ProvenOnceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        work = self.dir / "trabalho"
        self.reviews, self.called, self.commit = [], [], COMMIT
        self.activity = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        self.verdict = "aprovado"
        self.conflicts, self.argv = [], ["cron.py"]
        paths = {"DIR": self.dir, "STATE": self.dir / "estado.json", "WORK": work / "correcao", "FLAGS": work / "validacao",
                 "VQUEUE": work / "validacao-fila", "PROVEN": work / "validacao-provada", "VERDICTS": work / "vereditos",
                 "DOORS": work / "portas.md", "DOORS_CHECKED": None, "CLONE": str(self.dir)}
        for name, value in {**paths, "TRIAGE": True, "HANDOFF": True, "URGENT": False, "ONLY": None, "REDO": [],
                            "to_review": dict, "conflicts": lambda commit: self.conflicts, "validator": self.called.append,
                            "wake": lambda: None, "commit_hash": lambda ref: ref}.items():
            self.patch(cron, name, value)
        self.patch(cron.os, "chdir", lambda path: None)
        self.patch(cron.sys, "argv", self.argv)
        self.patch(cron.bitbucket, "resolve_repo", lambda arg: "/repo")
        self.patch(cron.bitbucket, "call", self.bitbucket)
        self.patch(cron.clone, "fetch", lambda path: (0, ""))
        self.patch(cron.passos, "pausada", lambda: False)
        self.patch(cron.passos, "limite", lambda out: None)
        self.patch(cron.passos, "run", self.review)
        self.prove()

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def prove(self):
        flag = cron.PROVEN / PR
        flag.mkdir(parents=True, exist_ok=True)
        (flag / "marca.json").write_text(json.dumps({"commit": self.commit}))

    def bitbucket(self, method, path, body=None, params=None):
        if path.endswith("/activity"):
            return 200, {"values": [{"approval": {"date": self.activity.isoformat()}}]}
        return 200, {"state": "OPEN", "source": {"commit": {"hash": self.commit}}}

    def review(self, claude, prompt, *args):
        self.reviews.append(self.commit)
        folder, name = (cron.VQUEUE, "aprovado.md") if self.verdict == "aprovado" else (cron.WORK, "achados.md")
        (folder / PR).mkdir(parents=True, exist_ok=True)
        written = folder / PR / name
        written.write_text("## PR\nok\n")
        os.utime(written, ns=(time.time_ns(),) * 2)
        return 0

    def rounds(self, n):
        for _ in range(n):
            with contextlib.redirect_stdout(io.StringIO()):
                cron.main()

    def test_three_rounds_on_the_same_commit_review_once_and_keep_calling_the_validator(self):
        self.rounds(3)
        self.assertEqual(self.reviews, [COMMIT])
        self.assertEqual(self.called, [PR] * 3)

    def test_new_activity_brings_it_back_once(self):
        self.rounds(2)
        self.activity = datetime.datetime.now(datetime.timezone.utc)
        self.rounds(3)
        self.assertEqual(self.reviews, [COMMIT] * 2)

    def test_new_commit_proven_again_is_reviewed_again_once(self):
        self.rounds(2)
        self.commit = "b" * 12
        self.prove()
        self.rounds(3)
        self.assertEqual(self.reviews, [COMMIT, "b" * 12])

    def test_with_the_fixer_it_is_neither_reviewed_nor_sent_to_the_validator(self):
        self.verdict = "ajuste"
        self.rounds(1)
        self.prove()
        self.rounds(2)
        self.assertEqual(self.reviews, [COMMIT])
        self.assertEqual(self.called, [])

    def test_conflict_waits_for_the_fixer_without_calling_the_validator(self):
        self.conflicts = ["A.java"]
        self.rounds(1)
        mark = (cron.WORK / PR / "marca.json").read_text()
        self.rounds(2)
        self.assertEqual((cron.WORK / PR / "marca.json").read_text(), mark)
        self.assertEqual((self.reviews, self.called), ([], []))

    def test_asked_by_hand_is_reviewed_again(self):
        self.rounds(1)
        self.patch(cron, "REDO", [PR])
        self.rounds(1)
        self.assertEqual(self.reviews, [COMMIT] * 2)


if __name__ == "__main__":
    unittest.main()
