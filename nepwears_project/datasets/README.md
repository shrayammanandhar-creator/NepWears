## NepWears datasets (placeholders)

Drop your datasets in this folder. The project reads these files via `settings.NW_DATA_DIR` (defaults to this folder).

### `events_ad.json`

Used to compute the nearest upcoming festival/occasion/event for the homepage banner.

Expected structure:

```json
[
  {"name": "Dashain", "kind": "festival", "date_ad": "2026-10-19"},
  {"name": "Bratabandha", "kind": "event", "date_ad": "2026-05-14"}
]
```

### `products.json`

Imported into the database using:

```bash
python manage.py import_products
```

Expected structure:

```json
[
  {
    "name": "Daura Suruwal",
    "type": "single",
    "base_price_npr": 5500,
    "stock_quantity": 10,
    "tags": {
      "gender": ["men"],
      "region": ["hilly"],
      "festival": ["dashain", "tihar"],
      "caste": ["bahun-chettri"]
    },
    "images": ["daura1.jpg", "daura2.jpg"]
  }
]
```

### `bundles.json`

Reserved for your future association dataset (packages like Daura Suruwal + Dhaka Topi).

