#!/usr/bin/env python3
"""Download pinned build inputs, verifying SHA256; not used by operators."""
from pathlib import Path
import hashlib
import json
from urllib.request import urlopen
ROOT=Path(__file__).resolve().parents[1]
def main():
    lock=json.loads((ROOT/'web/calibrator/vendor.lock.json').read_text())
    folder=ROOT/f"outputs/web_vendor/mediapipe-{lock['version']}";folder.mkdir(parents=True,exist_ok=True)
    for name,spec in lock['files'].items():
        path=folder/name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest()==spec['sha256']:continue
        with urlopen(spec['url'],timeout=60) as response:raw=response.read()
        if len(raw)!=spec['bytes'] or hashlib.sha256(raw).hexdigest()!=spec['sha256']:raise ValueError(f'{name}: hash mismatch')
        path.write_bytes(raw)
    print(folder)
if __name__=='__main__':main()
