"""
Loader 自测：发现、按 suite/id 过滤、fixture 解析。
"""

from evals.kama_eval.loader import discover_cases, select_cases


def test_discover_finds_eight_cases():
    cases = discover_cases()
    ids = {c.case.id for c in cases}
    assert {"E01", "E02", "E03", "E04", "E05", "E06", "E07", "E08"} <= ids


def test_select_by_suite():
    smoke = select_cases(suite="smoke")
    assert smoke and all(c.case.suite == "smoke" for c in smoke)


def test_select_by_id():
    one = select_cases(case_id="E04")
    assert len(one) == 1 and one[0].case.id == "E04"


def test_fixture_dir_resolves():
    e04 = select_cases(case_id="E04")[0]
    assert e04.fixture_dir is not None and e04.fixture_dir.is_dir()
