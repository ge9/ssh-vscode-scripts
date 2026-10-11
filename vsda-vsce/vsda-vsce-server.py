#!/usr/bin/env python3
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import time

PORT = 47001
CODE_EXE_OVERRIDE = None  # 任意: Code.exe を直接指定。None なら PATH 上の code から推測する
APP_DIR = None    # 任意: resources/app を直接指定する場合
LOG_FILE = None   # 例: os.path.expanduser('~/.vsda-server.log')
SIGN_TIMEOUT = 20
VSCE_TIMEOUT = 60
MAX_HEADER = 65536
MAX_BODY = 512 * 1024 * 1024

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vsda-vsce-helper.js')


def infer_code_exe(code_path, platform):
    bindir = os.path.dirname(os.path.realpath(code_path))
    if platform == 'win32':        # <root>\bin\code.cmd -> <root>\Code.exe
        return os.path.join(os.path.dirname(bindir), 'Code.exe')
    if platform == 'darwin':       # <App>.app/Contents/Resources/app/bin/code -> <App>.app/Contents/MacOS/Electron
        contents = os.path.dirname(os.path.dirname(os.path.dirname(bindir)))
        return os.path.join(contents, 'MacOS', 'Electron')
    return os.path.join(os.path.dirname(bindir), 'code')   # <root>/bin/code -> <root>/code


def default_code_exe():
    if sys.platform == 'win32':
        return os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Microsoft VS Code', 'Code.exe')
    if sys.platform == 'darwin':
        return '/Applications/Visual Studio Code.app/Contents/MacOS/Electron'
    return '/usr/share/code/code'


def find_code_exe():
    if CODE_EXE_OVERRIDE:
        return CODE_EXE_OVERRIDE
    code = shutil.which('code')
    if code:
        exe = infer_code_exe(code, sys.platform)
        if os.path.exists(exe):
            return exe
    return default_code_exe()


CODE_EXE = find_code_exe()

VSDA = re.compile(r'vsda ([0-9a-f]{40}) (.*)')
VSCE = re.compile(r'vsce ([0-9a-f]{40}) (\{.*\})')
TEXT = re.compile(r'[A-Za-z0-9._:=-]{1,64}')
PREFIX = re.compile(r'(--[A-Za-z0-9-]+=)?')
EXT = re.compile(r'(\.[A-Za-z0-9]{1,16})?')


def log(msg):
    line = time.strftime('%Y-%m-%dT%H:%M:%S ') + msg
    if sys.stdout:
        print(line, flush=True)
    if LOG_FILE:
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(line + '\n')


def run_helper(args, stdin, timeout):
    cmd = [CODE_EXE, HELPER]
    if APP_DIR:
        cmd += ['--app', APP_DIR]
    cmd += args
    env = dict(os.environ, ELECTRON_RUN_AS_NODE='1')
    flags = 0x08000000 if sys.platform == 'win32' else 0  # CREATE_NO_WINDOW
    return subprocess.run(cmd, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, env=env, creationflags=flags)


def copy_n(src, path, n):
    with open(path, 'wb') as f:
        while n > 0:
            chunk = src.read(min(n, 1 << 20))
            if not chunk:
                raise EOFError('short body')
            f.write(chunk)
            n -= len(chunk)


def parse_header(raw):
    line = raw.decode('utf-8')
    if '\r' in line:
        raise ValueError('bad request')

    m = VSDA.fullmatch(line)
    if m:
        return {'kind': 'sign', 'commit': m.group(1), 'data': m.group(2)}

    m = VSCE.fullmatch(line)
    if not m:
        raise ValueError('bad request')
    spec = json.loads(m.group(2))
    args, files = spec.get('args'), spec.get('files')
    if not isinstance(args, list) or not isinstance(files, list) or len(args) > 32 or len(files) > 8:
        raise ValueError('bad vsce request')
    if not args or not isinstance(args[0], dict) or args[0].get('text') != 'verify':
        raise ValueError('only verify is allowed')

    for a in args:
        if not isinstance(a, dict):
            raise ValueError('bad vsce arg')
        text, idx = a.get('text'), a.get('file')
        if isinstance(text, str) and TEXT.fullmatch(text):
            continue
        prefix = a.get('prefix') or ''
        if type(idx) is int and 0 <= idx < len(files) and isinstance(prefix, str) and PREFIX.fullmatch(prefix):
            continue
        raise ValueError('bad vsce arg')

    total = 0
    for f in files:
        if not isinstance(f, dict):
            raise ValueError('bad vsce file')
        ext = f.get('ext') or ''
        if type(f.get('size')) is not int or f['size'] < 0 or not isinstance(ext, str) or not EXT.fullmatch(ext):
            raise ValueError('bad vsce file')
        total += f['size']
    if total > MAX_BODY:
        raise ValueError('too large')
    return {'kind': 'vsce', 'commit': m.group(1), 'args': args, 'files': files}


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
        try:
            raw = self.rfile.readline(MAX_HEADER + 1)
            if not raw.endswith(b'\n') or len(raw) > MAX_HEADER:
                raise ValueError('bad header')
            req = parse_header(raw[:-1])
            if req['kind'] == 'sign':
                self.sign(req)
            else:
                self.vsce(req)
        except Exception as e:
            log('error: ' + repr(e))

    def sign(self, req):
        r = run_helper(['sign', req['commit']], req['data'].encode('utf-8'), SIGN_TIMEOUT)
        if r.returncode != 0 or not r.stdout:
            raise RuntimeError(r.stderr.decode('utf-8', 'replace').strip() or 'exit=%d' % r.returncode)
        self.wfile.write(r.stdout)
        log('sign ok ' + req['commit'][:10])

    def vsce(self, req):
        tmp = tempfile.mkdtemp(prefix='vsce-')
        try:
            paths = []
            for i, f in enumerate(req['files']):
                p = os.path.join(tmp, 'f%d%s' % (i, f.get('ext') or ''))
                copy_n(self.rfile, p, f['size'])
                paths.append(p)
            args = [
                a['text'] if isinstance(a.get('text'), str) else (a.get('prefix') or '') + paths[a['file']]
                for a in req['args']
            ]
            try:
                r = run_helper(['vsce', req['commit']] + args, b'', VSCE_TIMEOUT)
                code, out, err = r.returncode, r.stdout, r.stderr
            except (subprocess.TimeoutExpired, OSError) as e:
                code, out, err = 255, b'', str(e).encode('utf-8')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        if not 0 <= code < 256:
            code = 255
        resp = {
            'code': code,
            'stdout': out.decode('utf-8', 'replace'),
            'stderr': err.decode('utf-8', 'replace'),
        }
        self.wfile.write((json.dumps(resp) + '\n').encode('utf-8'))
        log('vsce-sign exit=%d %s' % (code, req['commit'][:10]))


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = os.name != 'nt'
    daemon_threads = True


def main():
    if not os.path.exists(CODE_EXE):
        sys.exit('Code.exe not found: ' + CODE_EXE)
    if not os.path.exists(HELPER):
        sys.exit('helper not found: ' + HELPER)
    srv = Server(('127.0.0.1', PORT), Handler)
    try:
        log('listening on 127.0.0.1:%d (code=%s)' % (PORT, CODE_EXE))
        srv.serve_forever()
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()