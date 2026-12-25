"""The offer in words: what a template says at the live price, and which amounts a message may name."""

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from ..schemas import Product, Template

_AMOUNT = r"\d[\d,]*(?:\.\d+)?\s?k?"
_MONEY = re.compile(rf"(?:US\$|\$|USD|€|EUR)\s?({_AMOUNT})|({_AMOUNT})\s?(?:dollars?|bucks|USD|€|EUR)\b", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|per\s?cent\b)", re.I)
_FREE = re.compile(
    r"\b(?:half[- ]price|for free|free of charge|no charge|on the house)\b"
    # Their rules may waive a fee, and we may say so. Only our own waiver is a term.
    r"|\b(?:we|i|we['’]ll|i['’]ll|setup fee|pilot(?: fee| price)?|our (?:fee|price))\b[^.!?\n]{0,25}\bwaive[ds]?\b",
    re.I,
)


def usd(amount: Decimal) -> str:
    return f"${amount:,.0f}" if amount == amount.to_integral() else f"${amount:,.2f}"


def fill(
    template: Template, *, product: Product, owner_name: str, first_name: str, company: str, values: dict[str, str]
) -> tuple[str, str]:
    """The subject and body of an approved template. The registry's facts win over anything in `values`."""
    facts = {
        **values,
        "first_name": first_name,
        "company": company,
        "owner": owner_name,
        "price": usd(product.offer.price_usd),
        "unit": product.offer.unit,
    }
    if product.pilot:
        facts |= {"pilot_price": usd(product.pilot.price_usd), "pilot_terms": product.pilot.terms}
    # One pass: a brace inside a value is text, not another placeholder.
    return template.subject.format_map(facts), template.body.format_map(facts).strip()


def _amounts(text: str) -> set[Decimal]:
    found = set()
    for match in _MONEY.finditer(text):
        raw = (match[1] or match[2]).lower().replace(",", "").strip()
        thousands = raw.endswith("k")
        try:
            found.add(Decimal(raw.rstrip("k").strip()) * (1000 if thousands else 1))
        except InvalidOperation:
            continue
    return found


def _percents(text: str) -> set[Decimal]:
    return {Decimal(number) for number in _PERCENT.findall(text)}


def terms_outside_the_offer(
    text: str, product: Product, claims: list[str], others: Iterable[Product] = ()
) -> list[str]:
    """Every amount, percentage or gift in the text that the live offers, the limits and the listed claims do not
    contain.
    """
    known = " ".join([*(claim.text for claim in product.claims if claim.id in claims), *product.limits])
    prices = {
        price
        for one in (product, *others)
        for price in (one.offer.price_usd, one.pilot.price_usd if one.pilot else None)
    }
    return (
        [usd(amount) for amount in sorted(_amounts(text) - prices - _amounts(known))]
        + [f"{percent}%" for percent in sorted(_percents(text) - _percents(known))]
        + sorted({match.lower() for match in _FREE.findall(text)})
    )
