"""Run a command while holding a lock file. Fails at once if another run holds it.

with_lock.py LOCK_FILE COMMAND...
The lock ends with this process, even after a crash, and background helpers cannot keep it.
"""
import fcntl
import os
import signal
import subprocess
import sys

lock = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit("Another heavy build is already running")
child = subprocess.Popen(sys.argv[2:])
for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(name, lambda number, _: child.send_signal(number))
code = child.wait()
sys.exit(code if code >= 0 else 128 - code)
