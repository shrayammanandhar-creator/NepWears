from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db.models import Q

from .models import Product, TagKind


def _parse_decimal(v: str | None) -> Decimal | None:
    if not v:
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def _to_npr(amount: Decimal, currency: str) -> Decimal:
    currency = (currency or "NPR").upper()
    if currency == "NPR":
        return amount
    rates = getattr(settings, "NW_CURRENCY_RATES", {"NPR": 1.0})
    rate = Decimal(str(rates.get(currency, 1.0)))
    if rate == 0:
        return amount
    # amount_currency = amount_npr * rate  => amount_npr = amount_currency / rate
    return (amount / rate)


def apply_product_filters(qs, params, *, currency: str = "NPR"):
    """
    Supported params:
    - q: search term (name + tag names)
    - type: single|package
    - gender, age_group, region, festival, event, occasion, caste: tag slugs or names
      (comma-separated allowed)
    - min_price, max_price: in selected currency (converted back to NPR for filtering)
    """
    qs = qs.filter(is_active=True).prefetch_related("tags", "images")

    q = (params.get("q") or "").strip()
    if q:
        # Prefer tag/category matches as strongly as name matches.
        # This makes searches like "newar dress" reliably return items tagged with caste/category.
        qs = qs.filter(
            Q(name__icontains=q)
            | Q(tags__name__icontains=q)
            | Q(tags__slug__icontains=q)
        ).distinct()

    ptype = (params.get("type") or "").strip().lower()
    if ptype in {"single", "package"}:
        qs = qs.filter(type=ptype)

    def _values_for(key: str) -> list[str]:
        # Support both multi-select (checkbox) and comma-separated input.
        if hasattr(params, "getlist"):
            raw_list = [v for v in params.getlist(key) if v]
        else:
            raw_list = []
        raw_single = (params.get(key) or "").strip()
        out: list[str] = []
        for v in raw_list:
            out.extend([x.strip() for x in str(v).split(",") if x.strip()])
        if raw_single:
            out.extend([x.strip() for x in raw_single.split(",") if x.strip()])
        # de-dupe preserving order
        seen = set()
        uniq = []
        for v in out:
            if v in seen:
                continue
            seen.add(v)
            uniq.append(v)
        return uniq

    for kind in [
        TagKind.GENDER,
        TagKind.AGE_GROUP,
        TagKind.REGION,
        TagKind.FESTIVAL,
        TagKind.EVENT,
        TagKind.OCCASION,
        TagKind.CASTE,
    ]:
        values = _values_for(kind)
        if not values:
            continue
        # match slug OR name for convenience
        tag_filter = Q(tags__kind=kind) & (Q(tags__slug__in=values) | Q(tags__name__in=values))
        qs = qs.filter(tag_filter).distinct()

    min_price = _parse_decimal(params.get("min_price"))
    max_price = _parse_decimal(params.get("max_price"))
    if min_price is not None:
        qs = qs.filter(base_price_npr__gte=_to_npr(min_price, currency))
    if max_price is not None:
        qs = qs.filter(base_price_npr__lte=_to_npr(max_price, currency))

    return qs

