from __future__ import annotations

import re
from urllib.parse import urlparse, urlunparse

ALLOWED_HOSTS = {"www.kleinanzeigen.de", "kleinanzeigen.de"}
SEITE_RE = re.compile(r"/seite:(\d+)", re.IGNORECASE)
SORTIERUNG_RE = re.compile(r"/sortierung:([^/]+)", re.IGNORECASE)
# Категория + фильтры в path: /c216, /c216l1234, /c216+autos.marke_s:bmw
CATEGORY_RE = re.compile(r"(/c\d+(?:l\d+)?(?:\+[^/]*)?/?)$", re.IGNORECASE)
REQUIRED_SORT = "neuste"


class UrlError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def normalize_search_url(raw: str) -> str:
    text = raw.strip()
    if not text:
        raise UrlError("Пришлите ссылку на поиск Kleinanzeigen.")

    if "://" not in text:
        text = "https://" + text

    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise UrlError("Ссылка должна вести на https://www.kleinanzeigen.de/")

    path = parsed.path or "/"
    path = SEITE_RE.sub("", path)

    match = SORTIERUNG_RE.search(path)
    if match:
        sort_value = match.group(1).lower()
        if sort_value != REQUIRED_SORT:
            raise UrlError(
                "Нужна сортировка «сначала новые» (sortierung:neuste). "
                "Откройте поиск, выберите эту сортировку и пришлите ссылку снова."
            )
    else:
        # Вставляем сортировку перед /cNNN(+фильтры) или в конец пути.
        category = CATEGORY_RE.search(path)
        insert = f"/sortierung:{REQUIRED_SORT}"
        if category:
            path = path[: category.start()] + insert + category.group(1)
        else:
            path = path.rstrip("/") + insert

    path = re.sub(r"/{2,}", "/", path)
    if not path.startswith("/"):
        path = "/" + path

    normalized = urlunparse(
        ("https", "www.kleinanzeigen.de", path.rstrip("/") or "/", "", "", "")
    )
    return normalized


def extract_category_id(url: str) -> str | None:
    """Достаёт id категории из path (.../c216+... или .../c216)."""
    path = urlparse(url).path or ""
    match = re.search(r"/c(\d+)", path, re.IGNORECASE)
    return match.group(1) if match else None


def with_page(url: str, page: int) -> str:
    if page < 1:
        raise ValueError("page must be >= 1")

    parsed = urlparse(url)
    path = SEITE_RE.sub("", parsed.path or "/")

    if page == 1:
        new_path = path
    else:
        category = CATEGORY_RE.search(path)
        insert = f"/seite:{page}"
        if category:
            # Как на сайте: .../sortierung:neuste/seite:2/c216+autos.marke_s:bmw
            new_path = path[: category.start()] + insert + category.group(1)
        else:
            new_path = path.rstrip("/") + insert

    new_path = re.sub(r"/{2,}", "/", new_path)
    return urlunparse(("https", "www.kleinanzeigen.de", new_path, "", "", ""))
