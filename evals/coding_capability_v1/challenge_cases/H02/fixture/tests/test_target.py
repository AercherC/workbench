from locale2.api import select_language


def test_quality_primary_and_case_insensitive_matching():
    assert select_language("fr-CA;q=0.4, EN-gb;q=0.9", ["en-US", "fr-FR"]) == "en-US"
