from __future__ import annotations

from collections import Counter

from django.db.models import Count, Q

from orders.models import OrderStatus
from products.models import Product, TagKind
from recommendations.association import recommend_by_association
from recommendations.festival import get_upcoming_festival
from recommendations.models import SignalKind, UserProductSignal
from recommendations.similarity import cosine_similarity_binary_weighted
from users.models import WishlistItem


def recommend_for_user(user, *, limit: int = 12):
    """
    Placeholder recommendation engine.

    Current logic:
    - If user is anonymous: return trending products (by sales count).
    - If user has purchases: boost products sharing tags with purchased items.

    You can later plug in:
    - viewed history
    - association/bundle dataset
    - country/location priors
    """
    qs = Product.objects.filter(is_active=True).prefetch_related("tags")
    upcoming = get_upcoming_festival()
    upcoming_slug = upcoming.slug if upcoming else None

    if user is None or not getattr(user, "is_authenticated", False):
        return (
            qs.annotate(sales=Count("order_items"))
            .order_by("-sales", "-created_at")[:limit]
        )

    # Build a weighted tag profile from:
    # - signals (view/cart/purchase)
    # - wishlist
    # - cart contents
    # - order history
    # - user profile (gender + age_group)
    weights = {SignalKind.VIEW: 2, SignalKind.CART: 4, SignalKind.PURCHASE: 6}
    signals = (
        UserProductSignal.objects.filter(user=user)
        .select_related("product")
        .order_by("-created_at")[:200]
    )

    tag_counter: Counter[int] = Counter()
    # Collect product ids from multiple sources, then pull tag ids per product to avoid N+1.
    product_ids: list[int] = [s.product_id for s in signals]

    # Wishlist: strong signal of intent
    wishlist_product_ids = list(
        WishlistItem.objects.filter(user=user).values_list("product_id", flat=True)[:200]
    )
    product_ids.extend([int(pid) for pid in wishlist_product_ids if pid])

    # Cart contents: current buying intent
    cart_product_ids = list(
        Product.objects.filter(
            order_items__order__user=user,
            order_items__order__status=OrderStatus.CART,
        )
        .values_list("id", flat=True)
        .distinct()[:200]
    )
    product_ids.extend([int(pid) for pid in cart_product_ids if pid])

    # Order history: past purchases
    ordered_product_ids = list(
        Product.objects.filter(
            order_items__order__user=user,
            order_items__order__status__in=[OrderStatus.PLACED, OrderStatus.PAID, OrderStatus.SHIPPED],
        )
        .values_list("id", flat=True)
        .distinct()[:500]
    )
    product_ids.extend([int(pid) for pid in ordered_product_ids if pid])

    product_ids = list(dict.fromkeys(product_ids))  # de-dupe preserve order
    product_tags = (
        Product.objects.filter(id__in=product_ids)
        .values_list("id", "tags__id")
    )
    tags_by_product: dict[int, list[int]] = {}
    for pid, tid in product_tags:
        if tid is None:
            continue
        tags_by_product.setdefault(pid, []).append(tid)

    for s in signals:
        w = weights.get(s.kind, 1)
        for tid in tags_by_product.get(s.product_id, []):
            tag_counter[tid] += w

    # Recency boost: strongly bias toward the most recently viewed product's tags
    if signals:
        last = signals[0]
        for tid in tags_by_product.get(last.product_id, []):
            tag_counter[int(tid)] += 3

    # Add wishlist/cart/order weights (non-signal sources)
    for pid in wishlist_product_ids:
        for tid in tags_by_product.get(int(pid), []):
            tag_counter[tid] += 4
    for pid in cart_product_ids:
        for tid in tags_by_product.get(int(pid), []):
            tag_counter[tid] += 3
    for pid in ordered_product_ids:
        for tid in tags_by_product.get(int(pid), []):
            tag_counter[tid] += 5

    # Add light profile priors
    if getattr(user, "gender", "") in {"men", "women"}:
        # Prefer products matching user gender
        gender_slug = user.gender
        for tid in (
            qs.filter(tags__kind=TagKind.GENDER, tags__slug=gender_slug)
            .values_list("tags__id", flat=True)[:10]
        ):
            if tid:
                tag_counter[int(tid)] += 2

    if getattr(user, "age", None):
        age = user.age
        age_group = "adult"
        if age is not None and age < 15:
            age_group = "kids"
        elif age is not None and age < 20:
            age_group = "teen"
        for tid in (
            qs.filter(tags__kind=TagKind.AGE_GROUP, tags__slug=age_group)
            .values_list("tags__id", flat=True)[:10]
        ):
            if tid:
                tag_counter[int(tid)] += 2

    # Determine a preferred gender to avoid cross-gender noise.
    preferred_gender: str | None = None
    if getattr(user, "gender", "") in {"men", "women"}:
        preferred_gender = user.gender
    else:
        recent_pids = [s.product_id for s in signals[:40]]
        recent_pids.extend([int(x) for x in wishlist_product_ids[:40]])
        recent_pids.extend([int(x) for x in cart_product_ids[:40]])
        recent_pids = list(dict.fromkeys([int(x) for x in recent_pids if x]))
        if recent_pids:
            slugs = list(
                Product.objects.filter(id__in=recent_pids, tags__kind=TagKind.GENDER)
                .values_list("tags__slug", flat=True)
            )
            # Ignore non-informative slugs
            slugs = [s for s in slugs if s in {"men", "women", "kids"}]
            c = Counter(slugs)
            # Only lock when there's a clear preference
            if c.get("women", 0) >= c.get("men", 0) + 1 and c.get("women", 0) >= 2:
                preferred_gender = "women"
            elif c.get("men", 0) >= c.get("women", 0) + 1 and c.get("men", 0) >= 2:
                preferred_gender = "men"
            elif c.get("kids", 0) >= 2:
                preferred_gender = "kids"

            # Still add soft boosts from inferred gender tags
            if preferred_gender in {"men", "women", "kids"}:
                for tid in (
                    qs.filter(tags__kind=TagKind.GENDER, tags__slug=preferred_gender)
                    .values_list("tags__id", flat=True)[:10]
                ):
                    if tid:
                        tag_counter[int(tid)] += 4

    top_tag_ids = [tid for tid, _ in tag_counter.most_common(25)]

    purchased_ids = set(
        Product.objects.filter(
            order_items__order__user=user,
            order_items__order__status__in=[OrderStatus.PLACED, OrderStatus.PAID, OrderStatus.SHIPPED],
        ).values_list("id", flat=True)
    )

    recs = qs.exclude(id__in=purchased_ids)
    if preferred_gender in {"men", "women", "kids"}:
        # Keep same-gender plus unisex/all items.
        recs = recs.filter(
            Q(tags__kind=TagKind.GENDER, tags__slug=preferred_gender)
            | Q(tags__kind=TagKind.GENDER, tags__slug="all")
        ).distinct()
    # Association-based (Apriori): use user's basket as seeds.
    assoc_seed_ids = list(dict.fromkeys([*wishlist_product_ids, *cart_product_ids, *ordered_product_ids]))
    assoc_ids = recommend_by_association(
        seed_product_ids=assoc_seed_ids,
        exclude_product_ids=set(purchased_ids),
        limit=max(0, min(6, limit)),
    )

    # Content-based (cosine): score products by cosine(user_tag_weights, product_tag_vector).
    cosine_ranked_ids: list[int] = []
    if tag_counter:
        # Evaluate a manageable candidate pool (recent + tag-matching).
        candidates = (
            recs.filter(tags__id__in=top_tag_ids).distinct().order_by("-created_at")[:400]
            if top_tag_ids
            else recs.order_by("-created_at")[:400]
        )
        scored = []
        for p in candidates:
            ptags = list(p.tags.values_list("id", flat=True))
            score = cosine_similarity_binary_weighted(product_tag_ids=ptags, user_tag_weights=tag_counter)
            if score > 0:
                scored.append((p.id, score))
        scored.sort(key=lambda x: x[1], reverse=True)
        cosine_ranked_ids = [pid for pid, _ in scored[: max(0, min(12, limit * 2))]]

    # Fallback overlap-based ranking (existing behavior)
    if top_tag_ids:
        recs_ranked = (
            recs.filter(tags__id__in=top_tag_ids)
            .annotate(overlap=Count("tags", filter=Q(tags__id__in=top_tag_ids), distinct=True))
            .order_by("-overlap", "-created_at")
            .distinct()
        )
    else:
        recs_ranked = recs.annotate(sales=Count("order_items")).order_by("-sales", "-created_at")

    # If an upcoming festival exists, try to surface matching items first.
    # This works as long as your product dataset uses the same slug convention.
    if upcoming_slug:
        fest_boost_qs = qs.filter(tags__kind=TagKind.FESTIVAL, tags__slug=upcoming_slug).exclude(
            id__in=purchased_ids
        )
        if preferred_gender in {"men", "women", "kids"}:
            fest_boost_qs = fest_boost_qs.filter(
                Q(tags__kind=TagKind.GENDER, tags__slug=preferred_gender)
                | Q(tags__kind=TagKind.GENDER, tags__slug="all")
            ).distinct()
        fest_boost = fest_boost_qs.order_by("-created_at")[: max(0, min(6, limit))]
        # Merge while preserving order.
        merged = []
        seen = set()
        assoc_qs = qs.filter(id__in=assoc_ids) if assoc_ids else qs.none()
        cosine_qs = qs.filter(id__in=cosine_ranked_ids) if cosine_ranked_ids else qs.none()
        if preferred_gender in {"men", "women", "kids"}:
            assoc_qs = assoc_qs.filter(
                Q(tags__kind=TagKind.GENDER, tags__slug=preferred_gender)
                | Q(tags__kind=TagKind.GENDER, tags__slug="all")
            ).distinct()
            cosine_qs = cosine_qs.filter(
                Q(tags__kind=TagKind.GENDER, tags__slug=preferred_gender)
                | Q(tags__kind=TagKind.GENDER, tags__slug="all")
            ).distinct()
        assoc_products = list(assoc_qs)
        cosine_products = list(cosine_qs)
        for p in list(fest_boost) + assoc_products + cosine_products + list(recs_ranked):
            if p.id in seen:
                continue
            seen.add(p.id)
            merged.append(p)
            if len(merged) >= limit:
                break
        return merged

    # No upcoming festival: merge association + cosine + ranked.
    merged = []
    seen = set()
    assoc_qs = qs.filter(id__in=assoc_ids) if assoc_ids else qs.none()
    cosine_qs = qs.filter(id__in=cosine_ranked_ids) if cosine_ranked_ids else qs.none()
    if preferred_gender in {"men", "women", "kids"}:
        assoc_qs = assoc_qs.filter(
            Q(tags__kind=TagKind.GENDER, tags__slug=preferred_gender)
            | Q(tags__kind=TagKind.GENDER, tags__slug="all")
        ).distinct()
        cosine_qs = cosine_qs.filter(
            Q(tags__kind=TagKind.GENDER, tags__slug=preferred_gender)
            | Q(tags__kind=TagKind.GENDER, tags__slug="all")
        ).distinct()
    assoc_products = list(assoc_qs)
    cosine_products = list(cosine_qs)
    for p in assoc_products + cosine_products + list(recs_ranked):
        if p.id in seen:
            continue
        seen.add(p.id)
        merged.append(p)
        if len(merged) >= limit:
            break
    return merged


def similar_products(product: Product, *, limit: int = 8):
    """
    Placeholder "similar items" based on overlapping tags.
    """
    tag_ids = list(product.tags.values_list("id", flat=True))
    if not tag_ids:
        return Product.objects.filter(is_active=True).exclude(id=product.id).order_by("-created_at")[:limit]

    return (
        Product.objects.filter(is_active=True)
        .exclude(id=product.id)
        .filter(tags__id__in=tag_ids)
        .annotate(overlap=Count("tags", filter=Q(tags__id__in=tag_ids), distinct=True))
        .order_by("-overlap", "-created_at")
        .distinct()[:limit]
    )

