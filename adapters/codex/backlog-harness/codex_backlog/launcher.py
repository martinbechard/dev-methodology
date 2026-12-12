"""Private supervisor: acknowledge identity before allowing the CLI to start."""
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path


def main() -> int:
    control_fd, identity_fd = int(sys.argv[1]), int(sys.argv[2])
    terminal_path = None
    argv = sys.argv[3:]
    if argv[:1] == ['--terminal-record']:
        terminal_path = Path(argv[1])
        argv = argv[2:]
    identity = {"pid": os.getpid(), "pgid": os.getpgrp(),
                "nonce": uuid.uuid4().hex, "started_unix": time.time()}
    with os.fdopen(identity_fd, "w") as output:
        output.write(json.dumps(identity) + "\n")
        output.flush()
    with os.fdopen(control_fd, "rb") as control:
        if control.readline() != b"GO\n":
            return 125
    # The wrapper remains alive until its exact CLI child has exited.
    child = subprocess.Popen(argv, stdin=sys.stdin.buffer,
                             stdout=sys.stdout.buffer, stderr=sys.stderr.buffer)
    returncode = child.wait()
    if terminal_path is not None:
        record = {'identity': identity, 'child_pid': child.pid, 'returncode': returncode,
                  'finished_unix': time.time()}
        with terminal_path.open('x') as output:
            json.dump(record, output, sort_keys=True)
            output.flush()
            os.fsync(output.fileno())
    return returncode


if __name__ == "__main__":
    raise SystemExit(main())
