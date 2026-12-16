"""Bounded private IPC with the browser Python already configured by Dashboard."""
import os
from pathlib import Path
from queue import Queue, Empty
import signal
import subprocess
import sys
from threading import Thread
from time import monotonic

from .dashboard_worker import read_message, write_message, OUTCOMES
from .run import Pause

# No database configuration, encryption key path, debug flags or API secrets
# are inherited by the browser. Only runtime and browser installation settings.
ENV_NAMES = frozenset(('PATH','HOME','USERPROFILE','SYSTEMROOT','WINDIR','TEMP','TMP',
    'TMPDIR','LANG','LC_ALL','LC_CTYPE','TZ','PLAYWRIGHT_BROWSERS_PATH',
    'SSL_CERT_FILE','SSL_CERT_DIR','REQUESTS_CA_BUNDLE','NODE_EXTRA_CA_CERTS',
    'LD_LIBRARY_PATH','XDG_CACHE_HOME','XDG_RUNTIME_DIR','KISMA_SRI_BROWSER',
    'KISMA_SRI_INHERIT_AS_LIMIT'))


def _environment():
    return {key: value for key,value in os.environ.items() if key.upper() in ENV_NAMES}


def _read_loop(stream, queue):
    try:
        while True:
            frame = read_message(stream)
            queue.put(frame)
            if 'outcome' in frame:
                break
    except Exception:
        queue.put(None)


def _cleanup(child):
    # Isolate descendants on Linux/Docker; no shell or kill-by-name.
    if child.poll() is None:
        try:
            if os.name == 'posix':
                os.killpg(child.pid, signal.SIGTERM)
            else:
                child.terminate()
            child.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                if os.name == 'posix':
                    os.killpg(child.pid, signal.SIGKILL)
                else:
                    child.kill()
                child.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
    for stream in (child.stdin,child.stdout):
        try:
            stream.close()
        except (OSError,ValueError):
            pass


def execute(job, password, rpc, seconds=2700, *, command=None):
    """Child sees only the current job, no lease, Odoo UID, DB or credentials file."""
    if command is None:
        python = os.environ.get('KISMA_SRI_PYTHON') or sys.executable
        command = [python,'-u','-m','agent.dashboard_worker']
    child_job = {k:job[k] for k in ('recipient','want_pdf','windows','checkpoint')}
    try:
        child = subprocess.Popen(command, cwd=str(Path(__file__).resolve().parents[1]),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=_environment(), start_new_session=(os.name=='posix'))
    except (OSError, ValueError):
        raise Pause('browser_start') from None
    q = Queue(maxsize=2)
    deadline = monotonic()+seconds
    try:
        write_message(child.stdin, {'job':child_job,'password':password}, limit=65536)
        password = None
        Thread(target=_read_loop,args=(child.stdout,q),daemon=True).start()
        while True:
            remaining = deadline-monotonic()
            if remaining <= 0:
                raise Pause('timeout')
            try:
                frame = q.get(timeout=remaining)
            except Empty:
                raise Pause('timeout') from None
            if frame is None:
                raise Pause('runner')
            if set(frame)=={'outcome'}:
                result=frame['outcome']
                if not isinstance(result,str) or result not in OUTCOMES:
                    raise Pause('runner')
                if result!='done':
                    raise Pause(result)
                return
            if set(frame)!={'method','args'} or not isinstance(frame['method'],str) or frame['method']=='agent_finish' or not isinstance(frame['args'],list) or len(frame['args'])>6:
                raise Pause('runner')
            try:
                result=rpc.job(job,frame['method'],*frame['args'])
            except Exception as exc:
                # Never forward exceptions, stack traces or secrets to child.
                try:
                    write_message(child.stdin,{'ok':False})
                except Exception:
                    pass
                raise Pause(exc.code if isinstance(exc,Pause) and exc.code in OUTCOMES else 'file') from None
            write_message(child.stdin,{'ok':True,'result':result})
    finally:
        password=None
        _cleanup(child)
