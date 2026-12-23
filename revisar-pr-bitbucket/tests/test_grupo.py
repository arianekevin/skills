import fcntl, os, pathlib, signal, subprocess, sys, tempfile, time, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import corrigir, grupo, passos

SLOT = """import fcntl, os, subprocess, sys
slot = open("{dir}/slot", "w")
fcntl.flock(slot, fcntl.LOCK_EX)
same = subprocess.Popen(["sleep", "300"])
apart = subprocess.Popen(["sleep", "300"], start_new_session=True)
with open("{dir}/pids.tmp", "w") as f:
    f.write(" ".join(map(str, (os.getppid(), os.getpid(), same.pid, apart.pid))))
os.rename("{dir}/pids.tmp", "{dir}/pids")
same.wait()
"""
CALLER = """import sys
sys.path.insert(0, {scripts!r})
import grupo
grupo.run({suite!r}, shell=True)
"""


def alive(pid):
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class GrupoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        (self.dir / "slot.py").write_text(SLOT.format(dir=self.dir))
        self.suite = self.dir / "suite.sh"
        self.suite.write_text(f"#!/usr/bin/env bash\n{sys.executable} {self.dir}/slot.py\necho end\n")
        self.suite.chmod(0o755)
        self.addCleanup(self.sweep)

    def pids(self):
        self.until(lambda: (self.dir / "pids").exists(), "the fake suite did not start")
        return [int(p) for p in (self.dir / "pids").read_text().split()]

    def sweep(self):
        if (self.dir / "pids").exists():
            for pid in self.pids():
                grupo.sinal(pid, signal.SIGKILL)

    def until(self, check, message):
        end = time.time() + 20
        while time.time() < end:
            if check():
                return
            time.sleep(0.1)
        self.fail(message)

    def assert_gone(self):
        pids = self.pids()
        self.assertEqual(len(pids), 4)
        self.until(lambda: not any(map(alive, pids)), "part of the suite is still running")
        with open(self.dir / "slot", "w") as slot:
            fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def caller_killed_by(self, sig):
        code = CALLER.format(scripts=str(SCRIPTS), suite=str(self.suite))
        caller = subprocess.Popen([sys.executable, "-c", code])
        self.assertTrue(all(map(alive, self.pids())))
        caller.send_signal(sig)
        self.assertEqual(caller.wait(), -sig)
        self.assert_gone()

    def test_timeout_takes_the_whole_tree_down(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            grupo.run(str(self.suite), timeout=3, shell=True, stdout=subprocess.PIPE)
        self.assert_gone()

    def test_killed_caller_takes_the_whole_tree_down(self):
        self.caller_killed_by(signal.SIGKILL)

    def test_terminated_caller_takes_the_whole_tree_down(self):
        self.caller_killed_by(signal.SIGTERM)

    def test_run_that_ends_returns_like_subprocess_and_leaves_no_guard(self):
        guards = []
        popen = subprocess.Popen

        def spy(*args, **kw):
            guards.append(popen(*args, **kw))
            return guards[-1]
        with mock.patch.object(grupo.subprocess, "Popen", spy):
            r = grupo.run("echo out; echo err >&2; exit 3", shell=True, capture_output=True, text=True, timeout=20)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, "out\n", "err\n"))
        self.assertEqual(len(guards), 2)
        self.assertFalse(any(alive(p.pid) for p in guards))

    def test_fixer_suite_cut_by_time_leaves_nothing_behind(self):
        with mock.patch.object(corrigir, "SUITE", str(self.suite)), mock.patch.object(corrigir, "TIMEOUT", 3):
            self.assertIsNone(corrigir.suite(self.dir, self.dir / "suite.log"))
        self.assert_gone()

    def test_session_cut_by_time_leaves_nothing_behind(self):
        start = time.time()
        with self.assertRaises(subprocess.TimeoutExpired):
            passos.run([str(self.suite)], "prompt", self.dir, dict(os.environ), self.dir / "session.log", 3)
        self.assertLess(time.time() - start, 60)
        self.assert_gone()


if __name__ == "__main__":
    unittest.main()
