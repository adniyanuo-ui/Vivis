"""Small Chromium DevTools test driver. Never requests a serial port."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import signal
import tempfile
import time
from urllib.request import urlopen


class Browser:
    def __init__(self, folder: Path, profile: Path | None = None):
        import websocket
        self.counter = 0
        self.events = []
        self.owns_profile = profile is None
        self.profile = profile or Path(tempfile.mkdtemp(prefix='chrome-profile-', dir=folder))
        self.profile.mkdir(parents=True, exist_ok=True)
        # A reused, closed test profile still has the previous debug port file.
        (self.profile / 'DevToolsActivePort').unlink(missing_ok=True)
        self.stderr = (folder / 'chrome.log').open('w')
        binary = shutil.which('chromium') or shutil.which('google-chrome')
        if not binary:
            raise RuntimeError('Chromium not installed')
        self.process = subprocess.Popen([binary, '--headless', '--disable-gpu', '--no-sandbox',
            '--no-first-run', '--disable-background-networking', '--disable-extensions',
            '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0',
            '--remote-allow-origins=*', '--window-size=1560,1080',
            f'--user-data-dir={self.profile}', 'about:blank'], stdout=self.stderr, stderr=self.stderr, start_new_session=True)
        try:
            portfile = self.profile / 'DevToolsActivePort'
            deadline = time.monotonic() + 25
            while not portfile.exists():
                if self.process.poll() is not None:
                    raise RuntimeError('Chromium exited; inspect chrome.log')
                if time.monotonic() > deadline:
                    raise TimeoutError('Chromium startup timeout')
                time.sleep(.1)
            port = int(portfile.read_text().splitlines()[0])
            with urlopen(f'http://127.0.0.1:{port}/json/list', timeout=5) as response:
                page = next(x for x in json.load(response) if x['type'] == 'page')
            self.socket = websocket.create_connection(page['webSocketDebuggerUrl'], timeout=40, suppress_origin=True)
            self.call('Page.enable'); self.call('Runtime.enable'); self.call('Network.enable')
        except BaseException:
            self.close()
            raise

    def call(self, method, params=None):
        self.counter += 1
        request_id = self.counter
        self.socket.send(json.dumps(dict(id=request_id, method=method, params=params or {})))
        while True:
            message = json.loads(self.socket.recv())
            if message.get('id') == request_id:
                if 'error' in message:
                    raise RuntimeError(message['error'])
                return message.get('result', {})
            self.events.append(message)
            # Test navigation deliberately discards the prior test's work. A real
            # pointer gesture activates Chromium's native beforeunload dialog.
            if message.get('method') == 'Page.javascriptDialogOpening' and message.get('params', {}).get('type') == 'beforeunload':
                self.counter += 1
                self.socket.send(json.dumps(dict(id=self.counter, method='Page.handleJavaScriptDialog', params=dict(accept=True))))

    def evaluate(self, expression):
        value = self.call('Runtime.evaluate', dict(expression=expression, awaitPromise=True, returnByValue=True))
        if 'exceptionDetails' in value:
            raise AssertionError(value['exceptionDetails'])
        return value.get('result', {}).get('value')

    def open(self, url):
        # A navigation reply can precede the old page's context being replaced.
        # Never install virtual-device hooks into that old context by mistake.
        self.evaluate('delete globalThis.CalibratorApp')
        self.call('Page.navigate', dict(url=url))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.evaluate("document.readyState === 'complete' && !!globalThis.CalibratorApp && location.href === " + json.dumps(url)):
                return
            time.sleep(.05)
        raise RuntimeError('Page did not initialize')

    def close(self):
        if getattr(self, 'socket', None):
            self.socket.close()
        if getattr(self, 'process', None):
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill(); self.process.wait(timeout=5)
        if getattr(self, 'stderr', None):
            self.stderr.close()
        if getattr(self, 'profile', None) and self.owns_profile:
            shutil.rmtree(self.profile, ignore_errors=True)
