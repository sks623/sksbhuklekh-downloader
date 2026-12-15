"""Build a compact JSON catalog index for the Cloudflare Worker Telegram bot."""
import argparse
import gzip
import json
from pathlib import Path

from src.catalog import Catalog
from src.config.settings import ROOT_DIR
from src.english_labels import EnglishLabels


def build_index(catalog_path=None, labels_path=None):
    """Return a compact dictionary of districts, tahasils, and villages with English names."""
    catalog = Catalog(catalog_path)
    labels = EnglishLabels(labels_path)

    districts = [
        [d["code"], d["name"], labels.english(d["name"])]
        for d in catalog.data["districts"]
    ]

    tahasils = {}
    for t in catalog.data["tahasils"]:
        d_code = t["district_code"]
        tahasils.setdefault(d_code, []).append(
            [t["code"], t["name"], labels.english(t["name"])]
        )

    villages = {}
    for v in catalog.data["villages"]:
        dt_key = f"{v['district_code']}/{v['tahasil_code']}"
        villages.setdefault(dt_key, []).append(
            [v["village_code"], v["village_name"], labels.english(v["village_name"])]
        )

    return {
        "districts": districts,
        "tahasils": tahasils,
        "villages": villages,
    }


def write_index(output_path=None, catalog_path=None, labels_path=None):
    """Write minified catalog index JSON and return raw and gzipped byte sizes."""
    target = Path(output_path or (ROOT_DIR / "cloud" / "cloudflare" / "src" / "catalog_index.json"))
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_index(catalog_path, labels_path)
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    target.write_bytes(raw)
    if target.suffix == ".json":
        js_target = target.with_suffix(".js")
        js_target.write_bytes(b"export default " + raw + b";\n")
    gz_size = len(gzip.compress(raw, compresslevel=9))
    return {
        "path": str(target),
        "raw_bytes": len(raw),
        "gzip_bytes": gz_size,
        "districts": len(payload["districts"]),
        "tahasils": sum(len(rows) for rows in payload["tahasils"].values()),
        "villages": sum(len(rows) for rows in payload["villages"].values()),
    }


def main():
    parser = argparse.ArgumentParser(description="Generate compact Telegram catalog index.")
    parser.add_argument("--output", default=None, help="Output JSON path")
    args = parser.parse_args()
    stats = write_index(args.output)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
