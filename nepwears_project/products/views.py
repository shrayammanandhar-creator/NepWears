from __future__ import annotations

import difflib

from django.contrib import messages
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.generic import DetailView, ListView, TemplateView

from recommendations.models import ProductView
from recommendations.signals import log_signal
from recommendations.festival import get_upcoming_festival
from recommendations.services import recommend_for_user, similar_products
from .models import Product, Tag, TagKind
from .pricing import convert_from_npr, currency_symbol
from .query import apply_product_filters


def _user_currency(request) -> str:
    if request.user.is_authenticated:
        return (request.user.preferred_currency or "NPR").upper()
    return (request.GET.get("currency") or "NPR").upper()


class HomeView(TemplateView):
    template_name = "products/home.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        currency = _user_currency(self.request)
        products = Product.objects.filter(is_active=True).prefetch_related("images")[:12]
        recommended = recommend_for_user(self.request.user, limit=12)
        sale_event = get_upcoming_festival()
        discount_percent = sale_event.discount_percent if sale_event and sale_event.discount_percent is not None else 20
        sale_products = Product.objects.filter(is_active=True).prefetch_related("images", "tags")
        if sale_event:
            sale_products = sale_products.filter(tags__kind=TagKind.FESTIVAL, tags__slug=sale_event.slug).distinct()
            if sale_event.slug == "mothers-day" and not sale_products.exists():
                sale_products = Product.objects.filter(is_active=True).prefetch_related("images", "tags").filter(
                    tags__kind=TagKind.GENDER, tags__slug__in=["women", "woman"]
                ).distinct()
        sale_products = sale_products[:8]
        ctx.update(
            {
                "currency": currency,
                "currency_symbol": currency_symbol(currency),
                "products": products,
                "recommended": recommended,
                "sale_event": sale_event,
                "sale_discount_percent": discount_percent,
                "sale_products": sale_products,
            }
        )
        return ctx


class ProductListView(ListView):
    model = Product
    template_name = "products/product_list.html"
    context_object_name = "products"
    paginate_by = 24

    def get_queryset(self):
        currency = _user_currency(self.request)
        qs = Product.objects.all()
        filtered = apply_product_filters(qs, self.request.GET, currency=currency)

        # Smart fallback: Mother's Day offer should not look empty.
        festival = (self.request.GET.get("festival") or "").strip().lower()
        if festival in {"mothers-day", "mother-s-day"} and not filtered.exists():
            # Fallback: Mother's Day should show women traditional wear.
            params = self.request.GET.copy()
            try:
                params.pop("festival")
            except Exception:
                pass
            filtered = (
                apply_product_filters(qs, params, currency=currency)
                .filter(tags__kind=TagKind.GENDER, tags__slug__in=["women", "woman"])
                .filter(
                    tags__kind=TagKind.CATEGORY,
                    tags__slug__in=["saree", "kurta", "kurta-suruwal", "womenswear", "traditional", "cultural-dress"],
                )
                .distinct()
            )
        return filtered

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        currency = _user_currency(self.request)
        ctx["currency"] = currency
        ctx["currency_symbol"] = currency_symbol(currency)
        ctx["kinds"] = [k for k, _ in TagKind.choices]
        return ctx


class ProductDetailView(DetailView):
    model = Product
    template_name = "products/product_detail.html"
    context_object_name = "product"

    def get_queryset(self):
        return Product.objects.filter(is_active=True).prefetch_related("tags", "images")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        currency = _user_currency(self.request)
        ctx["currency"] = currency
        ctx["currency_symbol"] = currency_symbol(currency)
        ctx["similar"] = similar_products(self.object, limit=8)
        if self.request.user.is_authenticated:
            ProductView.objects.create(user=self.request.user, product=self.object)
            log_signal(self.request.user, self.object, kind="view")
        return ctx


def tag_browse(request, kind: str, slug: str):
    kind = (kind or "").strip().lower()
    tag = get_object_or_404(Tag, kind=kind, slug=slug)
    url = reverse("products:list")
    return redirect(f"{url}?{tag.kind}={tag.slug}")


def search_suggestions(request):
    """
    Basic auto-suggestions + typo tolerance.
    Returns { suggestions: [..] } for a query string.
    """
    q = (request.GET.get("q") or "").strip()
    if not q:
        return JsonResponse({"suggestions": []})

    names = list(
        Product.objects.filter(is_active=True)
        .filter(name__icontains=q)
        .values_list("name", flat=True)[:10]
    )

    if len(names) < 10:
        # typo tolerance fallback: close matches to known names
        universe = list(
            Product.objects.filter(is_active=True).values_list("name", flat=True)[:500]
        )
        names.extend(
            [m for m in difflib.get_close_matches(q, universe, n=10, cutoff=0.72) if m not in names]
        )

    return JsonResponse({"suggestions": names[:10]})


class ContactView(TemplateView):
    template_name = "pages/contact.html"
