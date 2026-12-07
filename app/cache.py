import hashlib
import os
import re
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import ValidationError

from app.models import Circle, Product, SourceResult

_PREFERRED_KINDS = ("gtin", "asin", "sku")


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def product_key(product: Product) -> str:
    """Stable cache key: best identifier (gtin*, asin, sku) slugified, else a hash of the URL.

    A sku is only unique within its store, so its key also carries the store host.
    """
    for kind in _PREFERRED_KINDS:
        slugs = sorted(
            slug
            for name, value in product.identifiers.items()
            if name.lower().startswith(kind) and (slug := _slugify(value))
        )
        if slugs and kind == "sku":
            host = _slugify(urlsplit(product.url).hostname or "")
            return f"sku-{host}-{slugs[0]}"
        if slugs:
            return f"{kind}-{slugs[0]}"
    return "url-" + hashlib.sha256(product.url.encode()).hexdigest()[:16]


DEFAULT_TTL = timedelta(days=7)


class FileCache:
    """JSON files under root/<product_key>/<circle>/<source>.json.

    An entry older than ``ttl`` (by file mtime) is ignored. Results with an error or without
    reviews are never stored, so a transient failure or a parser regression is not cached.
    """

    def __init__(self, root: Path, ttl: timedelta = DEFAULT_TTL) -> None:
        self._root = root
        self._ttl = ttl

    def _path(self, key: str, circle: Circle, source: str) -> Path:
        return self._root / key / circle.value / f"{source}.json"

    def get(self, key: str, circle: Circle, source: str) -> SourceResult | None:
        path = self._path(key, circle, source)
        try:
            if time.time() - path.stat().st_mtime > self._ttl.total_seconds():
                return None
            return SourceResult.model_validate_json(path.read_text(encoding="utf-8"))
        except OSError, ValidationError, ValueError:
            return None

    def put(self, key: str, result: SourceResult) -> None:
        if result.error is not None or not result.reviews:
            return
        path = self._path(key, result.circle, result.source)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp:
                tmp.write(result.model_dump_json())
            Path(tmp_name).replace(path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
