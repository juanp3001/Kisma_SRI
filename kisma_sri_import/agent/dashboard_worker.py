"""Isolated local browser child. Private stdin/stdout pipes; no Odoo access."""
import contextlib
import json
import os
import sys

from .dashboard_browser import run_browser
from .run import Pause

MAX_LINE = 16 * 1024 * 1024
OUTCOMES = frozenset(('done', 'session', 'portal', 'file', 'stop', 'browser_start',
                      'login', 'received', 'query', 'timeout', 'runner'))


def read_message(stream, limit=MAX_LINE):
    line = stream.readline(limit + 1)
    if not line or len(line) > limit or not line.endswith(b'\n'):
        raise Pause('runner')
    value = json.loads(line)
    if not isinstance(value, dict):
        raise Pause('runner')
    return value


def write_message(stream, value, limit=MAX_LINE):
    line = json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii') + b'\n'
    if len(line) > limit:
        raise Pause('runner')
    stream.write(line)
    stream.flush()


class PipeRPC:
    # The parent validates the XML and RIDE before accepting either file.
    server_verifies_pdf = True

    def __init__(self, source, output, expected):
        self.source, self.output, self.expected = source, output, expected

    def job(self, job, method, *args):
        if job is not self.expected:
            raise Pause('runner')
        write_message(self.output, {'method': method, 'args': list(args)})
        reply = read_message(self.source)
        if reply.get('ok') is not True:
            raise Pause('stop')
        return reply.get('result')


def prepare_worker_memory():
    # Same isolated-child policy as Dashboard, never modifies Odoo or a hard limit.
    if os.environ.get('KISMA_SRI_INHERIT_AS_LIMIT') == '1':
        return
    try:
        import resource
    except ImportError:
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    if hard == resource.RLIM_INFINITY and soft != hard:
        resource.setrlimit(resource.RLIMIT_AS, (hard, hard))


def main():
    source, output = sys.stdin.buffer, sys.stdout.buffer
    outcome = 'runner'
    try:
        payload = read_message(source, 65536)
        job, password = payload['job'], payload['password']
        if not isinstance(job, dict) or not isinstance(password, str) or not password.strip() or len(password)>256:
            raise Pause('runner')
        # Browser progress and library prints must not become protocol frames.
        with contextlib.redirect_stdout(sys.stderr):
            prepare_worker_memory()
            run_browser(job,password,PipeRPC(source,output,job))
        outcome = 'done'
    except Pause as exc:
        outcome = exc.code if exc.code in OUTCOMES else 'runner'
    except KeyboardInterrupt:
        outcome = 'stop'
    except Exception:
        pass
    try:
        write_message(output,{'outcome':outcome})
    except Exception:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
