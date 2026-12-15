import csv
import re
from difflib import SequenceMatcher
from pathlib import Path


ODIA_MAP = {
    "ଅ": "a", "ଆ": "aa", "ଇ": "i", "ଈ": "i", "ଉ": "u", "ଊ": "u",
    "ଋ": "ru", "ଏ": "e", "ଐ": "ai", "ଓ": "o", "ଔ": "au",
    "କ": "ka", "ଖ": "kha", "ଗ": "ga", "ଘ": "gha", "ଙ": "nga",
    "ଚ": "cha", "ଛ": "chha", "ଜ": "ja", "ଝ": "jha", "ଞ": "nya",
    "ଟ": "ta", "ଠ": "tha", "ଡ": "da", "ଢ": "dha", "ଣ": "na",
    "ତ": "ta", "ଥ": "tha", "ଦ": "da", "ଧ": "dha", "ନ": "na",
    "ପ": "pa", "ଫ": "pha", "ବ": "ba", "ଭ": "bha", "ମ": "ma",
    "ଯ": "ya", "ୟ": "ya", "ର": "ra", "ଲ": "la", "ଳ": "la",
    "ୱ": "wa", "ଶ": "sha", "ଷ": "sha", "ସ": "sa", "ହ": "ha",
    "କ୍ଷ": "ksha", "ଜ୍ଞ": "gya",
    "ା": "a", "ି": "i", "ୀ": "i", "ୁ": "u", "ୂ": "u", "ୃ": "ru",
    "େ": "e", "ୈ": "ai", "ୋ": "o", "ୌ": "au", "ଂ": "n", "ଃ": "h",
    "ଁ": "n", "୍": "", "ଡ଼": "da", "ଢ଼": "dha", "।": " ",
}

COMMON_WORDS = {
    "ଗୁଡା": "guda", "ଗୁଡ଼ା": "guda", "ପୁର": "pur", "ପୁର୍": "pur",
    "ପଦର": "padar", "ପଡା": "pada", "ପଡ଼ା": "pada", "ମୁଣ୍ଡା": "munda",
    "ବାହାଲ": "bahal", "ଗାଁ": "gaon", "ବନ୍ଧ": "bandh", "ଖମନ": "khaman",
}


def normalize_search(text: str) -> str:
    text = (text or "").lower().strip()
    text = re.sub(r"[^a-z0-9ଁ-୿]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def compact_search(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", normalize_search(text))


def search_variants(text: str) -> list[str]:
    normalized = normalize_search(text)
    compact = compact_search(normalized)
    simplified = compact.replace("aia", "ia").replace("au", "u").replace("aa", "a").replace("oo", "u")
    consonant_soft = simplified.replace("h", "")
    vowel_soft = re.sub(r"[aeiou]+", "", consonant_soft)
    spaced_simplified = normalize_search(simplified)
    return list(dict.fromkeys([normalized, compact, simplified, consonant_soft, vowel_soft, spaced_simplified]))


def transliterate_odia(text: str) -> str:
    value = text or ""
    for odia, latin in sorted(COMMON_WORDS.items(), key=lambda item: len(item[0]), reverse=True):
        value = value.replace(odia, f" {latin} ")

    result = []
    i = 0
    while i < len(value):
        pair = value[i:i + 2]
        if pair in ODIA_MAP:
            result.append(ODIA_MAP[pair])
            i += 2
            continue
        result.append(ODIA_MAP.get(value[i], value[i]))
        i += 1

    alias = normalize_search("".join(result))
    alias = re.sub(r"aa+", "a", alias)
    return alias


def similarity(a: str, b: str) -> float:
    a_norm = normalize_search(a)
    b_norm = normalize_search(b)
    if not a_norm or not b_norm:
        return 0.0
    if a_norm in b_norm or b_norm in a_norm:
        return 1.0
    return SequenceMatcher(None, a_norm, b_norm).ratio()


def export_alias_csv(rows: list[dict], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["id", "tahasil", "name_odia", "name_alias", "manual_alias"],
        )
        writer.writeheader()
        writer.writerows(rows)


def read_alias_csv(input_path: Path) -> list[dict]:
    with input_path.open("r", newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))
