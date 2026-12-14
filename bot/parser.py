from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from bot.db import Ad

BASE_URL = "https://www.kleinanzeigen.de"
PRICE_RE = re.compile(r"€|VB|Zu verschenken", re.IGNORECASE)


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _is_top_card(card: Tag) -> bool:
    if card.select_one(".aditem-image--badges--badge-topad"):
        return True
    for badge in card.select(".bg-accent, [class*='badge'], [class*='Badge']"):
        if _clean(badge.get_text()).upper() == "TOP":
            return True
    # Текстовый признак платного размещения
    card_text = _clean(card.get_text(" ", strip=True))
    if re.search(r"\bTOP\b", card_text) and "Highlight" in card_text:
        return True
    return False


def _extract_title(card: Tag) -> str:
    for selector in ("h2 a", "h3 a", "a[href*='/s-anzeige/']"):
        el = card.select_one(selector)
        if el:
            title = _clean(el.get_text())
            if title:
                return title
    return ""


def _extract_price(card: Tag) -> str:
    preferred = card.select_one(
        "p.text-title3, p.font-strong, "
        "p.aditem-main--middle--price-shipping--price, strong"
    )
    if preferred:
        text = _clean(preferred.get_text())
        if text and PRICE_RE.search(text) and len(text) <= 40:
            return text

    candidates: list[str] = []
    for el in card.find_all(["p", "span", "strong"]):
        # Только «листья»: без вложенных таких же тегов с ценой
        if el.find(["p", "span", "strong"]):
            continue
        text = _clean(el.get_text())
        if not text or len(text) > 40:
            continue
        if PRICE_RE.search(text):
            candidates.append(text)
    if candidates:
        return min(candidates, key=len)
    return ""


def _extract_location(card: Tag) -> str:
    # Классическая вёрстка
    legacy = card.select_one(".aditem-main--top--left, .aditem-main--top")
    if legacy:
        text = _clean(legacy.get_text())
        # Часто рядом дата — берём часть до даты
        text = re.split(r"\b(Heute|Gestern|\d{2}\.\d{2}\.)", text, maxsplit=1)[0]
        text = _clean(text)
        if text:
            return text

    # Иконка локации в новой вёрстке
    icon = card.select_one('[data-title="locationOutline"], [aria-label*="Ort"]')
    if icon and icon.parent:
        text = _clean(icon.parent.get_text())
        if text:
            return text

    # PLZ + город: 5 цифр и название
    for el in card.find_all(["span", "div", "p"]):
        text = _clean(el.get_text())
        if re.match(r"^\d{5}\s+\S+", text) and len(text) < 80:
            return text
    return ""


def parse_listings(html: str) -> list[Ad]:
    soup = BeautifulSoup(html, "lxml")
    ads: list[Ad] = []
    seen: set[str] = set()

    for card in soup.select("article[data-adid]"):
        if _is_top_card(card):
            continue

        ad_id = str(card.get("data-adid") or "").strip()
        href = str(card.get("data-href") or "").strip()
        if not ad_id or ad_id in seen:
            continue
        if not href:
            link = card.select_one("a[href*='/s-anzeige/']")
            href = str(link.get("href") or "").strip() if link else ""
        if not href:
            continue

        seen.add(ad_id)
        ads.append(
            Ad(
                ad_id=ad_id,
                title=_extract_title(card) or f"Объявление {ad_id}",
                price=_extract_price(card),
                location=_extract_location(card),
                url=urljoin(BASE_URL, href),
            )
        )

    return ads


def looks_like_blocked_page(html: str, ads_count: int) -> bool:
    """Пустая выдача на странице поиска — подозрение на блокировку."""
    if ads_count > 0:
        return False
    lowered = html.lower()
    markers = (
        "cf-spinner",
        "challenge-platform",
        "just a moment",
        "access denied",
        "gesperrt",
    )
    if any(m in lowered for m in markers):
        return True
    # На реальной выдаче обычно есть маркеры результатов
    if "data-adid" not in lowered and "ergebnisse" not in lowered:
        return True
    return False
