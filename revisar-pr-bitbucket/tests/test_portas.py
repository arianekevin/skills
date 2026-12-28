import contextlib, io, json, pathlib, sys, tempfile, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import cron, portas

API, V2 = "src/api/OrderResource.java", "src/api/v2/OrderResource.java"


def door(onde, metodo=None, distinta_por=None, o_que="no access check"):
    return {k: v for k, v in (("onde", onde), ("metodo", metodo), ("distinta_por", distinta_por), ("o_que", o_que)) if v}


class DoorsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.history, self.listing, self.checked = (self.dir / n for n in ("vereditos.jsonl", "trabalho/portas.md", "checked.json"))
        for name, value in (("DIR", self.dir), ("DOORS", self.listing), ("DOORS_CHECKED", str(self.checked)),
                            ("commit_hash", lambda ref: ref)):
            p = mock.patch.object(cron, name, value)
            p.start()
            self.addCleanup(p.stop)

    def old(self, *doors, pr="1"):
        with open(self.history, "a") as fh:
            fh.write(json.dumps({"pr": pr, "portas_abertas": list(doors)}) + "\n")

    def round(self, *doors, pr=2):
        record = self.dir / "record.jsonl"
        record.write_text(json.dumps({"pr": pr, "commit": "abc", "veredito": "aprovado", "portas_abertas": list(doors)}) + "\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cron.keep_verdicts(record, pathlib.Path("20261228-1700.log"))
        self.log = out.getvalue()
        return json.loads(self.history.read_text().splitlines()[-1])["portas_abertas"]

    def keys(self, *doors, **kw):
        return [d["chave"] for d in self.round(*doors, **kw)]

    def test_same_method_on_another_line_is_the_same_door(self):
        first = self.keys(door(f"{API}:374", "changeStatus"))
        self.assertEqual(first, [f"{API}#changeStatus"])
        self.assertEqual(self.log, "")
        self.assertEqual(self.keys(door(f"{API}:392", "OrderResource.changeStatus(Long id)"), pr=3), first)
        self.assertIn(f"#3: porta já registrada antes, segue como a mesma: {first[0]}", self.log)

    def test_another_method_or_another_file_is_another_door(self):
        keys = self.keys(door(f"{API}:10", "list"), door(f"{API}:40", "export"), door(f"{V2}:10", "list"))
        self.assertEqual(keys, [f"{API}#list", f"{API}#export", f"{V2}#list"])

    def test_another_failure_in_a_known_method_stays_apart(self):
        self.keys(door(f"{API}:10", "filter"))
        other = self.keys(door(f"{API}:12", "filter", "Token  scope"))
        self.assertEqual(other, [f"{API}#filter#token scope"])
        self.assertEqual(self.log, "")
        self.assertEqual(self.keys(door(f"{API}:19", "filter", "token scope")), other)

    def test_two_failures_of_one_review_in_the_same_method_keep_both_texts(self):
        doors = self.round(door(f"{API}:10", "filter", o_que="no role"), door(f"{API}:12", "filter", o_que="no scope"))
        self.assertEqual([(d["chave"], d["o_que"]) for d in doors], [(f"{API}#filter", "no role; no scope")])

    def test_old_door_without_method_keeps_its_key(self):
        self.old(door(f"{API}:214"), door(f"{API}:218"))
        self.assertEqual(list(portas.Known(self.history).doors), [f"{API}:214", f"{API}:218"])
        self.assertEqual(self.keys(door(f"{API}:214", "doGet")), [f"{API}:214"])
        self.assertEqual(self.keys(door(f"{API}:230", "doGet")), [f"{API}:214"])
        self.assertEqual(self.keys(door(f"{API}:218")), [f"{API}:218"])

    def test_another_failure_on_the_line_of_an_old_door_does_not_take_its_key(self):
        self.old(door(f"{API}:214"))
        self.assertEqual(self.keys(door(f"{API}:214", "doGet", "file path")), [f"{API}#doGet#file path"])
        self.assertEqual(self.keys(door(f"{API}:214", "doGet")), [f"{API}:214"])

    def test_door_without_method_falls_back_to_the_place(self):
        self.assertEqual(self.keys(door("conf/web.xml:646")), ["conf/web.xml:646"])

    def test_key_fits_the_limit_of_who_stores_it(self):
        key, = self.keys(door("a/" * 400 + "A.java:1", "m" * 400, "x" * 400))
        self.assertLess(len(key), 480)

    def test_listing_brings_every_door_with_the_pr_that_fixes_it(self):
        self.old(door(f"{V2}:9", o_que="one\ntwo"), door(f"{API}:30"), pr="7")
        self.round(door(f"{API}:10", "list", "team"), pr=8)
        self.checked.write_text(json.dumps({f"{API}#list#team": {"estado": "pr_corrige", "pr": 99}, f"{API}:30": {"estado": "corrigida"},
                                            f"{V2}:9": {"estado": "aberta", "pr": None}}))
        prompt = cron.known_doors()
        self.assertIn(str(self.listing), prompt)
        self.assertIn("(3, inclusive", prompt)
        self.assertEqual(self.listing.read_text().splitlines(), [
            "3 portas registradas",
            f"- {API}:30 | no access check | achada no #7 | já corrigida no destino",
            f"- {API}:10 | método list | distinta por: team | no access check | achada no #8 | o PR #99 corrige",
            f"- {V2}:9 | one two | achada no #7"])

    def test_listing_keeps_the_most_recent_and_the_prompt_does_not_grow(self):
        self.old(door(f"{API}:1", "m1"))
        small = len(cron.known_doors())
        self.old(*(door(f"{API}:{i}", f"m{i}") for i in range(2, 401)))
        self.old(door(f"{API}:7", "m1"))
        self.assertLess(len(cron.known_doors()) - small, 5)
        lines = self.listing.read_text().splitlines()
        self.assertEqual(lines[0], "300 portas registradas (as mais recentes de 400)")
        self.assertEqual(len(lines), 301)
        self.assertTrue(any("método m1 " in line for line in lines))
        self.assertFalse(any("método m2 " in line for line in lines))

    def test_without_doors_the_prompt_says_nothing(self):
        self.assertEqual(cron.known_doors(), "")
        self.old()
        self.history.write_text(self.history.read_text() + 'broken\n{"portas_abertas": 3}\n[]\n')
        self.assertEqual(cron.known_doors(), "")
        self.assertFalse(self.listing.exists())


if __name__ == "__main__":
    unittest.main()
