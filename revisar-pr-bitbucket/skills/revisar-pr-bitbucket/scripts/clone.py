import subprocess, time

TRIES = 3
PAUSE = 5


def fetch(path):
    for attempt in range(TRIES):
        if attempt:
            time.sleep(PAUSE)
        r = subprocess.run(["git", "fetch", "origin", "--prune", "-q"], cwd=path, capture_output=True, text=True)
        if r.returncode == 0:
            break
    return r.returncode, r.stderr.strip()
