## NepWears (Django e-commerce skeleton)

### Quick start (Windows / PowerShell)

From the `nepwears_project/` folder:

```powershell
..\nepwears-env\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open:
- Site: `http://127.0.0.1:8000/`
- Admin: `http://127.0.0.1:8000/admin/`

### Datasets

Place datasets in `datasets/`:
- `datasets/events_ad.json`: upcoming festival/occasion/event (AD dates)
- `datasets/products.json`: products to import into DB
- `datasets/bundles.json`: reserved for future bundle associations

Import products:

```powershell
python manage.py import_products
```

### Apps

- `products`: catalog, tags, filtering, search suggestions
- `orders`: cart + checkout skeleton, order analytics placeholders
- `users`: custom user profile fields (location, preferred currency)
- `recommendations`: recommendation placeholders + upcoming festival loader + viewed-product tracking

