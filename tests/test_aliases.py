from src.aliases import compact_search, normalize_search, search_variants, similarity, transliterate_odia


def test_transliterate_odia_returns_searchable_ascii():
    alias = transliterate_odia("ଅଗାଧୁପୁର")
    assert alias
    assert "pur" in alias


def test_normalize_search_collapses_noise():
    assert normalize_search("  Upper-Padar!! ") == "upper padar"


def test_similarity_handles_partial_alias():
    assert similarity("agadhupur", "agadhupur village") == 1.0


def test_search_variants_include_compact_phonetic_form():
    variants = search_variants("agadhau pur")
    assert "agadhupur" in variants
    assert compact_search("Agadhu Pur!") == "agadhupur"
