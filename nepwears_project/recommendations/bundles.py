from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.conf import settings


def load_bundle_associations() -> list[dict[str, Any]]:
    """
    Placeholder loader for the future association dataset in `datasets/bundles.json`.
    """
    data_dir = Path(getattr(settings, "NW_DATA_DIR", Path(settings.BASE_DIR) / "datasets"))
    path = data_dir / "bundles.json"
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8") or "[]")
    except Exception:
        return []


def bundle_suggestions_for_product(product_id: int) -> list[dict[str, Any]]:
    """
    Placeholder: return associations involving the given product_id.
    Expected future shapes can be adapted once you provide the dataset.
    """
    bundles = load_bundle_associations()
    out = []
    for b in bundles:
        try:
            ids = set(int(x) for x in b.get("product_ids", []))
        except Exception:
            continue
        if product_id in ids:
            out.append(b)
    return out

