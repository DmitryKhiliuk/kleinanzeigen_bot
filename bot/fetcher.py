from __future__ import annotations

from dataclasses import dataclass

from curl_cffi import requests as curl_requests


class FetchError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class FetchResult:
    url: str
    status_code: int
    text: str


class Fetcher:
    def __init__(self) -> None:
        self._session = curl_requests.Session(impersonate="chrome")

    def close(self) -> None:
        self._session.close()

    def fetch(self, url: str) -> FetchResult:
        try:
            response = self._session.get(
                url,
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
                    "Cache-Control": "no-cache",
                    "Pragma": "no-cache",
                },
                timeout=30,
                allow_redirects=True,
            )
        except Exception as exc:  # network / TLS
            raise FetchError(f"Сеть: {exc}") from exc

        status = response.status_code
        text = response.text or ""

        if status in (403, 429):
            raise FetchError(
                f"Сайт отклонил запрос (HTTP {status})",
                status_code=status,
            )
        if status >= 400:
            raise FetchError(
                f"Ошибка загрузки (HTTP {status})",
                status_code=status,
            )

        lowered = text.lower()
        if "cf-spinner" in lowered or "just a moment" in lowered or "challenge-platform" in lowered:
            raise FetchError(
                "Cloudflare challenge вместо страницы поиска",
                status_code=status,
            )

        return FetchResult(url=url, status_code=status, text=text)
