"""Start a program with the pseudo-terminal on stdin as its controlling terminal.

The supervisor runs this as a tiny stepping stone:

    python3 -I _ptyshim.py <program> [args...]

It becomes a session leader, adopts the terminal and then *replaces itself*
with the program, so the process id the supervisor knows is TPM's own. TPM
needs a real terminal (it opens /dev/tty), and owning the session means the
whole process group can be stopped together.
"""

import os
import sys


def main() -> None:
    argv = sys.argv[1:]
    if not argv:
        sys.stderr.write("ptyshim: no program given\n")
        sys.exit(2)
    try:
        os.setsid()
    except OSError:
        pass
    try:
        import fcntl
        import termios

        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    except (OSError, ImportError):
        pass
    try:
        os.execvp(argv[0], argv)
    except OSError as exc:
        sys.stderr.write("cannot start %s: %s\n" % (argv[0], exc.strerror or exc))
        sys.exit(126 if isinstance(exc, PermissionError) else 127)


if __name__ == "__main__":
    main()
