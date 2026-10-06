from urls3.crawler import dedupe


def test_canonicalization_deduplicates_equivalent_urls():
    urls = ["HTTP://Example.COM:80/a/./b/../c?z=2&a=1#top", "http://example.com/a/c?a=1&z=2"]
    assert dedupe(urls) == ["http://example.com/a/c?a=1&z=2"]
