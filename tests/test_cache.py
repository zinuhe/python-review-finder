import os
import time
from datetime import timedelta
from pathlib import Path

from app.cache import FileCache, product_key
from app.models import Circle, Product, Review, SourceResult


def _product(identifiers: dict[str, str], url: str = "https://shop.example/p/1") -> Product:
    return Product(
        url=url, title="Kettle", brand=None, identifiers=identifiers, identified_by="title"
    )


def _result(error: str | None = None, source: str = "amazon") -> SourceResult:
    reviews = (
        []
        if error
        else [
            Review(
                id=f"{source}:1",
                source=source,
                circle=Circle.CANADA,
                rating=4.5,
                title="Good",
                body="Works well",
                language="en",
                author_country="CA",
                date=None,
                verified=True,
                photo_urls=[],
                url=None,
            )
        ]
    )
    return SourceResult(source=source, circle=Circle.CANADA, reviews=reviews, error=error)


def test_round_trip(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    result = _result()
    cache.put("k", result)
    assert cache.get("k", Circle.CANADA, "amazon") == result
    assert (tmp_path / "k" / "canada" / "amazon.json").is_file()


def test_missing_entry_returns_none(tmp_path: Path) -> None:
    assert FileCache(tmp_path).get("k", Circle.USA, "amazon") is None


def test_error_result_is_not_cached(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    cache.put("k", _result(error="boom"))
    assert cache.get("k", Circle.CANADA, "amazon") is None
    assert not (tmp_path / "k").exists()


def test_corrupt_json_returns_none(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    cache.put("k", _result())
    (tmp_path / "k" / "canada" / "amazon.json").write_text("{not json")
    assert cache.get("k", Circle.CANADA, "amazon") is None


def test_invalid_schema_returns_none(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    cache.put("k", _result())
    (tmp_path / "k" / "canada" / "amazon.json").write_text('{"source": "amazon"}')
    assert cache.get("k", Circle.CANADA, "amazon") is None


def test_put_overwrites_and_leaves_no_temp_files(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    cache.put("k", _result())
    cache.put("k", _result())
    assert [p.name for p in (tmp_path / "k" / "canada").iterdir()] == ["amazon.json"]


def test_product_key_prefers_gtin_then_asin_then_sku() -> None:
    both = _product({"sku": "S1", "asin": "B0ABC", "gtin13": "0123456789012"})
    assert product_key(both) == "gtin-0123456789012"
    assert product_key(_product({"sku": "S1", "asin": "B0ABC"})) == "asin-b0abc"
    assert product_key(_product({"sku": "Z9", "sku2": "A1"})) == "sku-shop-example-a1"


def test_product_key_slugifies() -> None:
    assert product_key(_product({"sku": "AB 12/x!"})) == "sku-shop-example-ab-12-x"


def test_sku_key_includes_store_host_so_stores_do_not_collide() -> None:
    a = _product({"sku": "100"}, url="https://www.shop-a.ca/products/x")
    b = _product({"sku": "100"}, url="https://shop-b.com/products/y")
    assert product_key(a) == "sku-www-shop-a-ca-100"
    assert product_key(b) == "sku-shop-b-com-100"
    gtin = _product({"gtin13": "123", "sku": "100"}, url="https://shop-b.com/p")
    assert product_key(gtin) == "gtin-123"


def test_product_key_falls_back_to_url_hash() -> None:
    key = product_key(_product({}))
    assert key.startswith("url-")
    assert len(key) == len("url-") + 16
    assert key == product_key(_product({}))
    assert key != product_key(_product({}, url="https://shop.example/p/2"))


def test_result_without_reviews_is_not_cached(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    cache.put("k", SourceResult(source="amazon", circle=Circle.CANADA, reviews=[], error=None))
    assert cache.get("k", Circle.CANADA, "amazon") is None
    assert not (tmp_path / "k").exists()


def test_entry_older_than_ttl_is_ignored(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    cache.put("k", _result())
    path = tmp_path / "k" / "canada" / "amazon.json"
    eight_days_ago = time.time() - 8 * 24 * 3600
    os.utime(path, (eight_days_ago, eight_days_ago))
    assert cache.get("k", Circle.CANADA, "amazon") is None


def test_entry_within_default_ttl_is_used(tmp_path: Path) -> None:
    cache = FileCache(tmp_path)
    cache.put("k", _result())
    path = tmp_path / "k" / "canada" / "amazon.json"
    six_days_ago = time.time() - 6 * 24 * 3600
    os.utime(path, (six_days_ago, six_days_ago))
    assert cache.get("k", Circle.CANADA, "amazon") == _result()


def test_ttl_is_settable(tmp_path: Path) -> None:
    cache = FileCache(tmp_path, ttl=timedelta(hours=1))
    cache.put("k", _result())
    path = tmp_path / "k" / "canada" / "amazon.json"
    two_hours_ago = time.time() - 2 * 3600
    os.utime(path, (two_hours_ago, two_hours_ago))
    assert cache.get("k", Circle.CANADA, "amazon") is None
