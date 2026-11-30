"""tenkm.termhost: the host process of an interactive operator session
(docs/requirements-mcp.md, Operator Sessions, Interactive: M90-M93).

    python3 -I termhost.py <session dir> <cols> <rows> <grace> <bash>
    (the agent command in TENKM_TERMINAL_AGENT)

10km starts it through LAUNCHER (tenkm/opsessions.py), detached, in the session's
loop worktree. It runs the agent command with <bash> (config.bash() of the 10km
that launched it: bash on its PATH, else /bin/bash; the agent's PATH may hold
none) on a pseudo-terminal of <cols> x <rows> and, until the agent exits:

  - appends everything the agent writes to <session dir>/terminal.log, raw (M91);
  - writes to the agent what arrives on the FIFO <session dir>/terminal.in, and
    applies the window sizes ("<cols> <rows>" lines) that arrive on the FIFO
    <session dir>/terminal.ctl (M92);
  - keeps <session dir>/terminal.json current: {cols, rows, host_pid, agent_pid,
    started_at, code, exited_at}; `code` is null while the agent runs, then its
    exit status (128 + n for signal n) (M93).

The agent runs in a session of its own (its terminal's), so the launcher's
process-group signal reaches only the host: on SIGTERM the host hangs up the
agent's terminal and sends SIGTERM to its group, then SIGKILL after <grace>
seconds, so it is gone before the launcher's KILL_GRACE ends. The host holds both
FIFOs open for reading while it runs, so a writer that opens them with O_NONBLOCK
fails (ENXIO) exactly when no host is reading.

Run as a script, with only the standard library: it doesn't import tenkm.
"""
import errno
import fcntl
import json
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

LOG, IN, CTL, STATUS = "terminal.log", "terminal.in", "terminal.ctl", "terminal.json"
AGENT_VAR = "TENKM_TERMINAL_AGENT"
CHUNK = 65536


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def set_size(fd, cols, rows):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def parse_size(line):
    """(cols, rows) from b"<cols> <rows>", or None."""
    parts = line.split()
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    cols, rows = int(parts[0]), int(parts[1])
    return (cols, rows) if 0 < cols <= 1000 and 0 < rows <= 1000 else None


def exit_code(status):
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return os.WEXITSTATUS(status) if os.WIFEXITED(status) else 1


class Host:
    def __init__(self, directory, cols, rows, grace, bash="bash"):
        self.dir, self.cols, self.rows, self.grace = directory, cols, rows, grace
        self.bash = bash
        self.status = {"cols": cols, "rows": rows, "host_pid": os.getpid(), "agent_pid": None,
                       "started_at": now(), "code": None, "exited_at": None}
        self.pending = b""      # input not yet taken by the terminal
        self.ctl_buf = b""
        self.stopping = None    # monotonic time SIGTERM arrived
        self.killed = False

    def path(self, name):
        return os.path.join(self.dir, name)

    def save(self):
        tmp = self.path(STATUS + ".tmp")
        with open(tmp, "w") as f:
            json.dump(self.status, f)
        os.replace(tmp, self.path(STATUS))

    def fifo(self, name):
        """(read fd, write fd) of a FIFO, made if missing. The write end keeps the
        read end from seeing end-of-file when writers close."""
        p = self.path(name)
        try:
            os.mkfifo(p, 0o600)
        except FileExistsError:
            pass
        r = os.open(p, os.O_RDONLY | os.O_NONBLOCK)
        w = os.open(p, os.O_WRONLY | os.O_NONBLOCK)
        return r, w

    def run(self, command):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, self.on_term)
        self.log = os.open(self.path(LOG), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        self.inp, self._inw = self.fifo(IN)
        self.ctl, self._ctlw = self.fifo(CTL)
        env = {k: v for k, v in os.environ.items() if k != AGENT_VAR}
        env.setdefault("TERM", "xterm-256color")
        pid, master = pty.fork()
        if pid == 0:  # the agent: its own session, the terminal as stdio
            try:
                # the host ignores these; the agent gets the defaults back, so it ends
                # when its terminal closes (SIGHUP) as a terminal program does
                signal.signal(signal.SIGHUP, signal.SIG_DFL)
                signal.signal(signal.SIGINT, signal.SIG_DFL)
                set_size(0, self.cols, self.rows)
                for fd in (self.log, self.inp, self._inw, self.ctl, self._ctlw):
                    os.close(fd)
                os.execvpe(self.bash, [self.bash, "-c", command], env)
            finally:
                os._exit(127)
        self.pid, self.master = pid, master
        fl = fcntl.fcntl(master, fcntl.F_GETFL)
        fcntl.fcntl(master, fcntl.F_SETFL, fl | os.O_NONBLOCK)
        self.status["agent_pid"] = pid
        self.save()
        code = self.loop()
        self.status.update(code=code, exited_at=now())
        self.save()
        return 0

    def on_term(self, signum, frame):
        if self.stopping is None:
            self.stopping = time.monotonic()
            for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGCONT):
                self.signal_agent(sig)

    def signal_agent(self, sig):
        try:
            os.killpg(self.pid, sig)
        except OSError:
            pass

    def output(self):
        """Copy what the agent wrote to terminal.log; False at end of file."""
        try:
            data = os.read(self.master, CHUNK)
        except BlockingIOError:
            return True
        except OSError as e:  # EIO: the terminal's other side is closed (Linux)
            if e.errno == errno.EIO:
                return False
            raise
        if not data:
            return False
        os.write(self.log, data)
        return True

    def input(self):
        try:
            data = os.read(self.inp, CHUNK)
        except BlockingIOError:
            return
        self.pending += data

    def control(self):
        try:
            data = os.read(self.ctl, CHUNK)
        except BlockingIOError:
            return
        self.ctl_buf += data
        *lines, self.ctl_buf = self.ctl_buf.split(b"\n")
        for line in lines:
            size = parse_size(line)
            if size:
                self.cols, self.rows = size
                set_size(self.master, *size)  # the agent's group gets SIGWINCH
                self.status.update(cols=size[0], rows=size[1])
                self.save()

    def flush_input(self):
        try:
            n = os.write(self.master, self.pending[:CHUNK])
            self.pending = self.pending[n:]
        except BlockingIOError:
            pass
        except OSError:
            self.pending = b""

    def loop(self):
        """Serve the terminal until the agent exits; its exit code."""
        open_ = True
        while True:
            done, status = os.waitpid(self.pid, os.WNOHANG)
            if done:
                self.drain()
                self.signal_agent(signal.SIGHUP)  # what it left behind on the terminal
                return exit_code(status)
            if self.stopping is not None and not self.killed \
                    and time.monotonic() - self.stopping >= self.grace:
                self.killed = True
                self.signal_agent(signal.SIGKILL)
            reads = [self.inp, self.ctl] + ([self.master] if open_ else [])
            writes = [self.master] if self.pending and open_ else []
            try:
                r, w, _ = select.select(reads, writes, [], 0.1)
            except InterruptedError:
                continue
            if self.master in r:
                open_ = self.output()
            if self.inp in r:
                self.input()
            if self.ctl in r:
                self.control()
            if self.master in w:
                self.flush_input()
            if not open_:
                time.sleep(0.05)  # the agent's side closed: wait for it to exit

    def drain(self):
        """What the agent wrote just before it exited."""
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            r, _, _ = select.select([self.master], [], [], 0.05)
            if not r or not self.output():
                return


def main(argv):
    if len(argv) != 5 or not os.environ.get(AGENT_VAR):
        print(f"usage: {AGENT_VAR}=<command> termhost.py <session dir> <cols> <rows> <grace> "
              "<bash>", file=sys.stderr)
        return 2
    directory, cols, rows, grace = argv[0], int(argv[1]), int(argv[2]), float(argv[3])
    print(f"10km terminal host {os.getpid()}: {os.environ[AGENT_VAR]!r} on {cols}x{rows}, "
          f"output in {os.path.join(directory, LOG)}", flush=True)
    host = Host(directory, cols, rows, grace, argv[4])
    host.run(os.environ[AGENT_VAR])
    print(f"10km terminal host {os.getpid()}: the agent exited {host.status['code']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
