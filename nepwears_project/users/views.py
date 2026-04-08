from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .forms import LoginForm, SignupForm
from .models import Currency, User, WishlistItem
from orders.models import Order, OrderItem, OrderStatus
from products.pricing import convert_from_npr
from products.models import Product


def _redirect_back(request, fallback="products:home"):
    return redirect(request.POST.get("next") or request.GET.get("next") or reverse(fallback))


def _strip_modal_params(url: str) -> str:
    """
    Prevent auth modals from reopening after successful actions by stripping
    modal-control query params.
    """
    try:
        parts = urlsplit(url)
        q = [(k, v) for (k, v) in parse_qsl(parts.query, keep_blank_values=True) if k not in {"auth", "login_error", "signup_success", "signup_error"}]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(q), parts.fragment))
    except Exception:
        return url


def login_modal(request):
    if request.method == "POST":
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)

            # Merge anonymous session cart into the authenticated cart.
            sess_cart = request.session.get("nw_cart")
            if isinstance(sess_cart, dict) and sess_cart:
                order, _ = Order.objects.get_or_create(
                    user=user,
                    status=OrderStatus.CART,
                    defaults={"currency": user.preferred_currency or "NPR"},
                )
                for k, v in sess_cart.items():
                    try:
                        pid = int(k)
                        qty = max(1, min(99, int(v)))
                    except Exception:
                        continue
                    try:
                        product = Product.objects.get(pk=pid, is_active=True)
                    except Product.DoesNotExist:
                        continue
                    item, created = OrderItem.objects.get_or_create(
                        order=order,
                        product=product,
                        defaults={
                            "quantity": qty,
                            "unit_price_npr": product.base_price_npr,
                            "unit_price": convert_from_npr(product.base_price_npr, order.currency),
                        },
                    )
                    if not created:
                        item.quantity = min(99, item.quantity + qty)
                        item.save(update_fields=["quantity"])
                order.recalc_totals(save=True)
                request.session["nw_cart"] = {}
                request.session.modified = True

            next_url = request.POST.get("next") or request.GET.get("next") or reverse("products:home")
            next_url = _strip_modal_params(next_url)
            # Let the UI show a small success message inline (no modal reopen).
            messages.success(request, "Sign in successful.")
            return redirect(next_url)
        # Show this error inside the login modal (not as a global flash message).
        return redirect(f"{reverse('products:home')}?auth=login&login_error=1")
    return redirect(f"{reverse('products:home')}?auth=login")


def signup_modal(request):
    if request.method == "POST":
        form = SignupForm(request.POST)
        if form.is_valid():
            form.save()
            # Show account-created message inside login modal.
            return redirect(f"{reverse('products:home')}?auth=login&signup_success=1")
        # Keep errors inside signup modal (not global flashes).
        return redirect(f"{reverse('products:home')}?auth=signup&signup_error=1")
    return redirect(f"{reverse('products:home')}?auth=signup")


def dashboard(request):
    if not request.user.is_authenticated:
        return redirect(f"{reverse('products:home')}?auth=login")

    if request.method == "POST":
        currency = (request.POST.get("preferred_currency") or "").upper()
        if currency in {"NPR", "USD", "EUR"}:
            request.user.preferred_currency = currency
            request.user.save(update_fields=["preferred_currency"])
            messages.success(request, "Profile updated.")
        return redirect("users:dashboard")

    wishlist = (
        WishlistItem.objects.filter(user=request.user)
        .select_related("product")
        .prefetch_related("product__images")[:100]
    )

    cart_order = (
        Order.objects.filter(user=request.user, status=OrderStatus.CART)
        .prefetch_related("items__product__images")
        .first()
    )
    if cart_order:
        cart_order.recalc_totals(save=True)

    orders = (
        Order.objects.filter(user=request.user)
        .exclude(status=OrderStatus.CART)
        .prefetch_related("items__product__images")[:50]
    )
    return render(
        request,
        "users/dashboard.html",
        {"wishlist": wishlist, "currencies": Currency.choices, "cart_order": cart_order, "orders": orders},
    )


def wishlist_add(request, product_id: int):
    if not request.user.is_authenticated:
        return redirect(f"{reverse('products:home')}?auth=login")
    product = get_object_or_404(Product, pk=product_id, is_active=True)
    WishlistItem.objects.get_or_create(user=request.user, product=product)
    messages.success(request, "Added to wishlist.")
    return redirect(request.POST.get("next") or reverse("products:detail", args=[product_id]))


def wishlist_remove(request, product_id: int):
    if not request.user.is_authenticated:
        return redirect(f"{reverse('products:home')}?auth=login")
    WishlistItem.objects.filter(user=request.user, product_id=product_id).delete()
    messages.success(request, "Removed from wishlist.")
    return redirect(request.POST.get("next") or reverse("users:dashboard"))
