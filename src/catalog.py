import json
import xml.etree.ElementTree as ET
from urllib.parse import urlencode
from urllib.request import urlopen

from src.config.settings import ASSET_ROOT
from src.portable_store import village_key

SERVICE = 'https://bhulekh.ori.nic.in/bhulekhservice.asmx/KhatiyanUnicode'


class Catalog:
    def __init__(self, path=None):
        self.data = json.loads((path or ASSET_ROOT / 'data' / 'odisha_catalog.json').read_text(encoding='utf-8'))
        self.by_key = {village_key(v): v for v in self.data['villages']}

    def villages(self, district, tahasil):
        return [v for v in self.data['villages'] if v['district_code'] == district and v['tahasil_code'] == tahasil]

    def select(self, keys):
        if not keys or len(keys) != len(set(keys)):
            raise ValueError('Select at least one distinct village')
        try:
            return [self.by_key[k] for k in keys]
        except KeyError:
            raise ValueError('Unknown village code')


def parse_khatas(raw):
    root = ET.fromstring(raw)
    if root.tag.rsplit('}', 1)[-1] != 'DataSet':
        raise ValueError('XML response is not a Bhulekh DataSet')
    values = [e.text or '' for e in root.iter() if e.tag.rsplit('}', 1)[-1] == 'okhata_no']
    normalized = [v.strip() for v in values]
    if any(not v for v in normalized) or len(set(normalized)) != len(normalized):
        raise ValueError('Empty or conflicting khata identifiers')
    return values


def fetch_khatas(village, timeout=15):
    url = SERVICE + '?' + urlencode({'dCode': village['district_code'], 'tCode': village['tahasil_code'], 'vCode': village['village_code']})
    with urlopen(url, timeout=timeout) as response:
        raw = response.read(16_000_001)
    if len(raw) > 16_000_000:
        raise ValueError('Khata response exceeded safe XML size')
    return parse_khatas(raw)
