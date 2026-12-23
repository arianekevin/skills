import json, os, pathlib, socket, sys, tempfile, threading, time, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import bitbucket, corrigir, cron


class MuteServer:
    def __enter__(self):
        self.hits, self.open = 0, []
        self.sock = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self.accept, daemon=True).start()
        return self

    def accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            self.open.append(conn)

    def __exit__(self, *_):
        self.sock.close()
        for conn in self.open:
            conn.close()

    @property
    def api(self):
        return f"http://127.0.0.1:{self.sock.getsockname()[1]}"


class TimeoutTest(unittest.TestCase):
    def call(self, method):
        with MuteServer() as server, mock.patch.object(bitbucket, "API", server.api), \
                mock.patch.object(bitbucket, "TIMEOUT", 0.2), mock.patch.object(bitbucket.time, "sleep"), \
                mock.patch.dict(os.environ, {"BITBUCKET_ACCESS_TOKEN": "x"}):
            started = time.monotonic()
            answer = bitbucket.call(method, "company/repo/pullrequests/1", params={"fields": "state"})
            return answer, server.hits, time.monotonic() - started

    def test_get_that_never_answers_comes_back_as_504_after_one_retry(self):
        (status, body), hits, spent = self.call("GET")
        self.assertEqual((status, hits), (504, 2))
        self.assertIn("GET company/repo/pullrequests/1", body)
        self.assertLess(spent, 5)

    def test_write_is_never_sent_twice(self):
        (status, _), hits, _ = self.call("POST")
        self.assertEqual((status, hits), (504, 1))

    def test_refused_connection_does_not_raise(self):
        with mock.patch.object(bitbucket, "API", "http://127.0.0.1:9"), mock.patch.object(bitbucket.time, "sleep"), \
                mock.patch.dict(os.environ, {"BITBUCKET_ACCESS_TOKEN": "x"}):
            self.assertEqual(bitbucket.call("GET", "company/repo")[0], 504)


class QueueSurvivesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pr = pathlib.Path(tmp.name) / "7"
        self.pr.mkdir()
        (self.pr / "marca.json").write_text(json.dumps({"commit": "a" * 12}))
        (self.pr / "evidencia.md").write_text("x")
        silent = mock.patch.object(bitbucket, "call", return_value=(504, "no answer"))
        silent.start()
        self.addCleanup(silent.stop)

    def test_proof_and_evidence_stay(self):
        with mock.patch.object(cron, "PROVEN", self.pr.parent), mock.patch.object(cron, "FLAGS", self.pr.parent):
            self.assertEqual((cron.proven("base", {}), cron.flagged("base", {})), ([], []))
        self.assertTrue((self.pr / "marca.json").exists())

    def test_correction_stays_queued(self):
        with mock.patch.object(corrigir, "WORK", self.pr.parent), mock.patch.object(corrigir, "log"):
            corrigir.correct("base", "7", False)
        self.assertTrue((self.pr / "marca.json").exists())


if __name__ == "__main__":
    unittest.main()
