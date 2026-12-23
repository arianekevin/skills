import os, pathlib, stat, subprocess, sys, tempfile, unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "skills" / "revisar-pr-bitbucket" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import clone, corrigir, cron

RIVAL = """#!/bin/sh
git-upload-pack "$@"
code=$?
if [ -z "$RIVAL" ] && [ ! -e "{once}" ]; then
  touch "{once}"
  RIVAL=1 git -C "{dev}" commit -q --allow-empty -m again
  RIVAL=1 git -C "{dev}" push -q origin HEAD:alpha
  env -u GIT_DIR RIVAL=1 git -C "{copy}" fetch origin --prune -q
fi
exit $code
"""


class FetchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        identity = {f"GIT_{who}_{what}": "x" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
        env = mock.patch.dict(os.environ, {**identity, "GIT_CONFIG_GLOBAL": os.devnull})
        env.start()
        self.addCleanup(env.stop)
        pause = mock.patch.object(clone.time, "sleep")
        self.sleep = pause.start()
        self.addCleanup(pause.stop)
        self.origin, self.dev, self.copy = (self.dir / n for n in ("origin.git", "dev", "copy"))
        self.git("init", "-q", "--bare", "-b", "alpha", str(self.origin))
        self.git("clone", "-q", str(self.origin), str(self.dev))
        self.commit("first")
        self.git("clone", "-q", str(self.origin), str(self.copy))

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.dir, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, name):
        self.git("commit", "-q", "--allow-empty", "-m", name, cwd=self.dev)
        self.git("push", "-q", "origin", "HEAD:alpha", cwd=self.dev)

    def rival(self):
        script = self.dir / "upload-pack"
        script.write_text(RIVAL.format(once=self.dir / "once", dev=self.dev, copy=self.copy))
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        self.git("config", "remote.origin.uploadpack", str(script), cwd=self.copy)
        self.commit("second")

    def tips(self):
        return self.git("rev-parse", "origin/alpha", cwd=self.copy), self.git("rev-parse", "alpha", cwd=self.origin)

    def test_ref_moved_by_another_fetch_is_fetched_again(self):
        self.rival()
        self.assertEqual(clone.fetch(self.copy), (0, ""))
        self.assertEqual(self.sleep.call_count, 1)
        self.assertEqual(*self.tips())

    def test_without_a_second_try_the_race_fails_the_run(self):
        self.rival()
        with mock.patch.object(clone, "TRIES", 1):
            code, reason = clone.fetch(self.copy)
        self.assertNotEqual(code, 0)
        self.assertIn("cannot lock ref 'refs/remotes/origin/alpha'", reason)

    def test_failure_that_stays_comes_back_with_the_reason(self):
        self.git("remote", "set-url", "origin", str(self.dir / "gone.git"), cwd=self.copy)
        code, reason = clone.fetch(self.copy)
        self.assertNotEqual(code, 0)
        self.assertIn("gone.git", reason)
        self.assertEqual(self.sleep.call_count, clone.TRIES - 1)

    def test_clean_fetch_does_not_wait(self):
        self.commit("second")
        self.assertEqual(clone.fetch(self.copy), (0, ""))
        self.sleep.assert_not_called()
        self.assertEqual(*self.tips())

    def test_reviewer_and_fixer_fetch_only_through_here(self):
        for module in (cron, corrigir):
            self.assertNotIn('"fetch", "origin"', pathlib.Path(module.__file__).read_text())


if __name__ == "__main__":
    unittest.main()
