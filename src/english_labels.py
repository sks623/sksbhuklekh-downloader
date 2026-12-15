"""Display/search labels only; authoritative catalog identities stay untouched."""
import json
from src.config.settings import ASSET_ROOT


class EnglishLabels:
    def __init__(self, path=None):
        path = path or ASSET_ROOT/'data'/'english_names.json'
        self.data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'names': {}, 'complete': False}
        self.names = self.data['names']

    def english(self, name):
        return self.names.get(name, '')

    def village(self, row):
        return {**row, 'village_name_en': self.english(row['village_name'])}

    def place(self, row):
        return {**row, 'english_name': self.english(row['name'])}
