import contextlib, os, signal, subprocess, sys


def arvore(raiz):
    ps = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid="], capture_output=True, text=True).stdout
    rows = [tuple(map(int, line.split())) for line in ps.splitlines()]
    found = {raiz} | {pid for pid, _, pgid in rows if pgid == raiz}
    while more := {pid for pid, ppid, _ in rows if ppid in found} - found:
        found |= more
    return found


def sinal(pid, sig):
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, sig)


def matar(raiz):
    seen = set()
    while new := arvore(raiz) - seen:
        for pid in new:
            sinal(pid, signal.SIGSTOP)
        seen |= new
    for pid in seen:
        sinal(pid, signal.SIGKILL)


@contextlib.contextmanager
def vigia(raiz):
    guard = subprocess.Popen([sys.executable, os.path.abspath(__file__), str(raiz)], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        yield
    except BaseException:
        matar(raiz)
        raise
    finally:
        guard.kill()
        guard.wait()
        guard.stdin.close()


def run(args, timeout=None, capture_output=False, **kw):
    if capture_output:
        kw.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with subprocess.Popen(args, start_new_session=True, **kw) as proc, vigia(proc.pid):
        out, err = proc.communicate(timeout=timeout)
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


if __name__ == "__main__":
    sys.stdin.buffer.read()
    matar(int(sys.argv[1]))
