from __future__ import annotations

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from products.models import Product
from products.pricing import convert_from_npr, currency_symbol

from recommendations.signals import log_signal

from .models import Order, OrderItem, OrderStatus
from .context_processors import cart_summary


def _session_cart(request: HttpRequest) -> dict[str, int]:
    cart = request.session.get("nw_cart")
    if not isinstance(cart, dict):
        cart = {}
    # ensure ints
    clean: dict[str, int] = {}
    for k, v in cart.items():
        try:
            clean[str(int(k))] = max(1, int(v))
        except Exception:
            continue
    request.session["nw_cart"] = clean
    return clean


def _currency(request: HttpRequest) -> str:
    if request.user.is_authenticated:
        return (request.user.preferred_currency or "NPR").upper()
    return (request.GET.get("currency") or "NPR").upper()


def _get_or_create_cart_order(user) -> Order:
    order, _ = Order.objects.get_or_create(user=user, status=OrderStatus.CART, defaults={"currency": user.preferred_currency})
    return order


def cart_view(request: HttpRequest) -> HttpResponse:
    currency = _currency(request)
    if request.user.is_authenticated:
        order = _get_or_create_cart_order(request.user)
        items = list(order.items.select_related("product").prefetch_related("product__images"))
        order.recalc_totals(save=True)
        return render(
            request,
            "orders/cart.html",
            {"order": order, "items": items, "currency": currency, "currency_symbol": currency_symbol(currency)},
        )

    cart = _session_cart(request)
    products = Product.objects.filter(id__in=[int(pid) for pid in cart.keys()], is_active=True).prefetch_related("images")
    rows = []
    total_npr = Decimal("0.00")
    total = Decimal("0.00")
    for p in products:
        qty = cart.get(str(p.id), 1)
        line_npr = (p.base_price_npr or Decimal("0.00")) * qty
        line = convert_from_npr(line_npr, currency)
        rows.append({"product": p, "quantity": qty, "line_total_npr": line_npr, "line_total": line})
        total_npr += line_npr
        total += line
    return render(
        request,
        "orders/cart.html",
        {
            "order": None,
            "items": rows,
            "total_price_npr": total_npr,
            "total_price": total,
            "currency": currency,
            "currency_symbol": currency_symbol(currency),
        },
    )


def add_to_cart(request: HttpRequest, product_id: int) -> HttpResponse:
    product = get_object_or_404(Product, pk=product_id, is_active=True)
    qty = int(request.POST.get("quantity") or 1)
    qty = max(1, min(qty, 99))
    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or None

    if request.user.is_authenticated:
        order = _get_or_create_cart_order(request.user)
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
        log_signal(request.user, product, kind="cart")
        messages.success(request, f"Added {product.name} to cart.")
        return redirect(next_url or "orders:cart")

    cart = _session_cart(request)
    pid = str(product.id)
    cart[pid] = min(99, cart.get(pid, 0) + qty)
    request.session.modified = True
    messages.success(request, f"Added {product.name} to cart.")
    return redirect(next_url or "orders:cart")


def update_cart_item(request: HttpRequest, product_id: int) -> HttpResponse:
    qty = int(request.POST.get("quantity") or 1)
    qty = max(0, min(qty, 99))
    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or None

    if request.user.is_authenticated:
        order = _get_or_create_cart_order(request.user)
        item = get_object_or_404(OrderItem, order=order, product_id=product_id)
        if qty == 0:
            item.delete()
        else:
            item.quantity = qty
            item.save(update_fields=["quantity"])
        order.recalc_totals(save=True)
        return redirect(next_url or "orders:cart")

    cart = _session_cart(request)
    pid = str(int(product_id))
    if qty == 0:
        cart.pop(pid, None)
    else:
        cart[pid] = qty
    request.session.modified = True
    return redirect(next_url or "orders:cart")


def cart_offcanvas_fragment(request: HttpRequest) -> HttpResponse:
    """
    Returns just the offcanvas cart HTML fragment (used by fetch/AJAX refresh).
    """
    ctx = cart_summary(request)
    return render(request, "orders/partials/cart_offcanvas.html", ctx)


def update_cart_item_offcanvas(request: HttpRequest, product_id: int) -> HttpResponse:
    """
    Updates a cart item and returns the refreshed offcanvas fragment.
    """
    if request.method != "POST":
        ctx = cart_summary(request)
        return render(request, "orders/partials/cart_offcanvas.html", ctx)

    qty = int(request.POST.get("quantity") or 1)
    qty = max(0, min(qty, 99))

    if request.user.is_authenticated:
        order = _get_or_create_cart_order(request.user)
        item = get_object_or_404(OrderItem, order=order, product_id=product_id)
        if qty == 0:
            item.delete()
        else:
            item.quantity = qty
            item.save(update_fields=["quantity"])
        order.recalc_totals(save=True)
    else:
        cart = _session_cart(request)
        pid = str(int(product_id))
        if qty == 0:
            cart.pop(pid, None)
        else:
            cart[pid] = qty
        request.session.modified = True

    ctx = cart_summary(request)
    return render(request, "orders/partials/cart_offcanvas.html", ctx)


def checkout(request: HttpRequest) -> HttpResponse:
    """
    Skeleton checkout:
    - Forces login
    - Marks cart as placed and sets order_date
    """
    if not request.user.is_authenticated:
        return redirect(f"{reverse('users:login')}?next={reverse('orders:checkout')}")

    order = _get_or_create_cart_order(request.user)
    if order.items.count() == 0:
        messages.info(request, "Your cart is empty.")
        return redirect("orders:cart")

    # Stock check (simple placeholder)
    for item in order.items.select_related("product"):
        if item.product.stock_quantity < item.quantity:
            messages.error(request, f"Not enough stock for {item.product.name}.")
            return redirect("orders:cart")

    # Deduct stock and place the order
    for item in order.items.select_related("product"):
        p = item.product
        p.stock_quantity = max(0, p.stock_quantity - item.quantity)
        p.refresh_availability(save=False)
        p.save(update_fields=["stock_quantity", "is_active", "updated_at"])
        log_signal(request.user, p, kind="purchase")

    order.status = OrderStatus.PLACED
    order.order_date = timezone.now()
    order.currency = (request.user.preferred_currency or order.currency or "NPR").upper()
    order.recalc_totals(save=False)
    order.save(update_fields=["status", "order_date", "currency", "total_price", "total_price_npr", "updated_at"])

    messages.success(request, "Order placed! (Payment/shipping flow is a placeholder.)")
    return render(request, "orders/order_confirmation.html", {"order": order})
