"""Find an existing local dashboard for the same data folder, never another project."""
import hashlib
import json
import os
from pathlib import Path
from urllib.request import urlopen

APPLICATION = 'bhulekh-portable'


def folder_identity(root):
    canonical = os.path.normcase(str(Path(root).resolve()))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def find_existing(root, preferred_port=8000):
    identity = folder_identity(root)
    for port in range(preferred_port, preferred_port+20):
        url = f'http://127.0.0.1:{port}'
        try:
            with urlopen(url+'/api/ui/startup', timeout=.25) as response:
                state = json.load(response)
            if state.get('application') == APPLICATION and state.get('folder_id') == identity and state.get('ready') is True:
                return url
        except (OSError, ValueError):
            continue
    return None
