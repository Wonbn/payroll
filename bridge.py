"""Runs the unchanged payroll server inside the browser: no network, no threads."""
import asyncio, io, os, shutil, sys, traceback, types, zipfile
from datetime import datetime, timezone
from pathlib import Path

DATA = Path('/work/data')
os.environ['LABPAY_DATA_DIR'] = str(DATA)
sys.path.insert(0, '/work/app')

import anyio.to_thread


async def _run_here(func, *args, **_):
    return func(*args)

anyio.to_thread.run_sync = _run_here   # browsers cannot start threads

payroll = None
_cookie = ''


def load(blob):
    """Replace the working data with a saved zip (same layout as the PC backup)."""
    shutil.rmtree(DATA, ignore_errors=True)
    (DATA / 'attachments').mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(bytes(blob))) as z:
        (DATA / 'payroll.sqlite3').write_bytes(z.read('data/payroll.sqlite3'))
        for name in z.namelist():
            if name.startswith('data/attachments/') and not name.endswith('/'):
                (DATA / 'attachments' / Path(name).name).write_bytes(z.read(name))


def start():
    global payroll, _cookie
    import app as payroll
    payroll.init_db()
    request = types.SimpleNamespace(url=types.SimpleNamespace(scheme='https'), headers={'host': '127.0.0.1'})
    response = types.SimpleNamespace(set_cookie=lambda key, value, **_: globals().update(_cookie=f'{key}={value}'))
    with payroll.db() as c:
        payroll._new_session(response, request, payroll.professor_user_id(c))
    for item in payroll._SESSIONS.values():   # the GitHub key is the login; it ends with the page
        item['expires'] = datetime.max.replace(tzinfo=timezone.utc)


def state():
    return (DATA / 'payroll.sqlite3').read_bytes()


def pack():
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.write(DATA / 'payroll.sqlite3', 'data/payroll.sqlite3')
        for f in sorted((DATA / 'attachments').iterdir()):
            z.write(f, f'data/attachments/{f.name}')
    return out.getvalue()


async def handle(method, path, query, headers, body):
    """One request. Returns status, headers, body, and whether the database changed."""
    before = state()
    raw = [(k.encode(), v.encode()) for k, v in headers.to_py() if k not in ('host', 'cookie')]
    raw += [(b'host', b'127.0.0.1'), (b'cookie', _cookie.encode())]
    from urllib.parse import unquote
    scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'}, 'http_version': '1.1',
             'method': method, 'scheme': 'https', 'path': unquote(path), 'raw_path': path.encode(),
             'query_string': query.encode(), 'root_path': '', 'headers': raw,
             'client': ('127.0.0.1', 0), 'server': ('127.0.0.1', 443)}
    sent, finished, status, out, chunks = False, asyncio.Event(), 500, [], []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {'type': 'http.request', 'body': bytes(body.to_py()), 'more_body': False}
        await finished.wait()
        return {'type': 'http.disconnect'}

    async def send(message):
        nonlocal status, out
        if message['type'] == 'http.response.start':
            status, out = message['status'], [(k.decode(), v.decode('latin-1')) for k, v in message['headers']]
        else:
            chunks.append(message.get('body', b''))
            if not message.get('more_body'):
                finished.set()

    try:
        await payroll.app(scope, receive, send)
    except Exception:   # the 500 answer has already been sent; keep the details in the console
        traceback.print_exc()
    return status, [h for h in out if h[0].lower() != 'set-cookie'], b''.join(chunks), state() != before


def empty_workspace():
    # Only pristine databases without user records can be initialized automatically.
    if any((DATA / 'attachments').iterdir()):
        return False
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(DATA / 'payroll.sqlite3')) as c:
        setup = {'users', 'app_settings', 'salary_policies', 'salary_policy_rates', 'sources', 'sqlite_sequence'}
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'researchers', 'projects', 'plans'} <= tables:
            return False
        for name in tables - setup:
            if not name.isidentifier() or c.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone():
                return False
        return True
