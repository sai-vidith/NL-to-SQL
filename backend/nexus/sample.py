"""A sample shop database, so the app has something to answer about on first start.

Made up, and the same every time it is built. The data has the usual traps on purpose: refunded
payments, cancelled orders that still have a payment, products nobody bought and a missing city.
"""

from __future__ import annotations

import datetime as dt
import random
import sqlite3
from pathlib import Path

_SQL = """
CREATE TABLE customers (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT, state TEXT, segment TEXT NOT NULL, joined_on DATE NOT NULL);
CREATE TABLE products (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, brand TEXT NOT NULL,
  list_price REAL NOT NULL, cost REAL NOT NULL);
CREATE TABLE orders (
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
  ordered_on DATE NOT NULL, delivered_on DATE, status TEXT NOT NULL);
CREATE TABLE order_items (
  order_id INTEGER NOT NULL REFERENCES orders(id), product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL, unit_price REAL NOT NULL, discount_percent REAL NOT NULL,
  PRIMARY KEY (order_id, product_id));
CREATE TABLE payments (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), method TEXT NOT NULL,
  amount REAL NOT NULL, status TEXT NOT NULL, paid_on DATE);
CREATE TABLE reviews (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id),
  product_id INTEGER NOT NULL REFERENCES products(id), rating INTEGER NOT NULL, comment TEXT);
CREATE INDEX orders_customer ON orders(customer_id);
CREATE INDEX items_product ON order_items(product_id);
"""

_CITIES = [("Hyderabad", "Telangana"), ("Warangal", "Telangana"), ("Bengaluru", "Karnataka"), ("Mysuru", "Karnataka"),
           ("Mumbai", "Maharashtra"), ("Pune", "Maharashtra"), ("Chennai", "Tamil Nadu"), ("Delhi", "Delhi"),
           ("Ahmedabad", "Gujarat"), ("Kolkata", "West Bengal")]  # fmt: skip
_FIRST = "Aarav Ananya Arjun Bhavya Charan Deepika Farhan Gayatri Harsha Ishita Karthik Lavanya Manoj Nandini Omkar Pooja Rahul Sana Tejas Vaishnavi".split()
_LAST = "Reddy Sharma Patel Iyer Khan Nair Rao Gupta Das Joshi Menon Singh".split()
_GOODS = {
    "Electronics": [("Wireless Headphones", "Sonix", 4999), ("Smart Watch", "Pulse", 7499), ("27 inch Monitor", "Clario", 18999), ("Bluetooth Speaker", "Sonix", 2999), ("Mechanical Keyboard", "Keyra", 5499), ("Webcam", "Clario", 3299)],
    "Kitchen": [("Espresso Machine", "Brewly", 15999), ("Mixer Grinder", "Annapurna", 4299), ("Steel Cookware Set", "Annapurna", 3899), ("Electric Kettle", "Brewly", 1499)],
    "Clothing": [("Cotton Shirt", "Weave", 1299), ("Running Shoes", "Strider", 3499), ("Rain Jacket", "Strider", 2799), ("Silk Saree", "Weave", 6999)],
    "Books": [("Clean Architecture", "Pageturn", 799), ("Data Systems", "Pageturn", 1199), ("Telugu Short Stories", "Akshara", 349)],
    "Home": [("Memory Foam Pillow", "Restwell", 1999), ("Desk Lamp", "Lumo", 1299), ("Standing Desk", "Restwell", 21999)],
}  # fmt: skip
_COMMENTS = {5: "Exactly what I wanted", 4: "Good, delivery took a while", 3: "It is okay", 2: "Not as described", 1: "Stopped working in a week"}


def build(path: Path, orders: int = 2400) -> Path:
    rng = random.Random(7)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.executescript(_SQL)
    start, end = dt.date(2025, 1, 1), dt.date(2026, 11, 30)

    customers = []
    for i in range(1, 321):
        city, state = rng.choices(_CITIES, weights=[9, 3, 8, 2, 8, 5, 6, 7, 4, 4])[0]
        if rng.random() < 0.03:
            city = None
        joined = start + dt.timedelta(days=int(rng.random() ** 1.4 * 640))
        segment = rng.choices(["Consumer", "Business"], weights=[4, 1])[0]
        customers.append((i, f"{rng.choice(_FIRST)} {rng.choice(_LAST)}", city, state, segment, joined.isoformat()))
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?)", customers)

    products = []
    for category, goods in _GOODS.items():
        for name, brand, price in goods:
            products.append((len(products) + 1, name, category, brand, price, round(price * rng.uniform(0.5, 0.75), 2)))
    con.executemany("INSERT INTO products VALUES (?,?,?,?,?,?)", products)
    sellable = [p for p in products if p[1] != "Webcam"]  # never ordered
    popularity = [rng.uniform(0.3, 2.0) for _ in sellable]

    items, payments, reviews, order_rows = [], [], [], []
    for oid in range(1, orders + 1):
        c = rng.choice(customers)
        joined = dt.date.fromisoformat(c[5])
        day = joined + dt.timedelta(days=rng.randint(0, (end - joined).days))
        if day.month not in (10, 11) and rng.random() < 0.25:  # a festive season bump
            day = dt.date(day.year, rng.choice((10, 11)), rng.randint(1, 30))
            day = max(day, joined)
        age = (end - day).days
        status = rng.choices(["Delivered", "Cancelled", "Returned"], weights=[86, 8, 6])[0]
        if age < 6 and status != "Cancelled":
            status = rng.choice(["Pending", "Shipped"])
        delivered = (day + dt.timedelta(days=rng.randint(1, 6))).isoformat() if status in ("Delivered", "Returned") else None
        order_rows.append((oid, c[0], day.isoformat(), delivered, status))
        total = 0.0
        picked = {p[0]: p for p in rng.choices(sellable, weights=popularity, k=rng.choices([1, 2, 3], weights=[6, 3, 1])[0])}
        for p in picked.values():
            qty = rng.choices([1, 2, 5], weights=[8, 2, 1 if c[4] == "Consumer" else 5])[0]
            off = rng.choice([0, 0, 0, 5, 10, 20])
            items.append((oid, p[0], qty, p[4], off))
            total += qty * p[4] * (1 - off / 100)
            if status == "Delivered" and rng.random() < 0.3:
                stars = rng.choices([5, 4, 3, 2, 1], weights=[45, 30, 12, 7, 6])[0]
                reviews.append((len(reviews) + 1, oid, p[0], stars, _COMMENTS[stars] if rng.random() < 0.7 else None))
        method = rng.choices(["UPI", "Card", "Net Banking", "Cash on Delivery"], weights=[50, 28, 8, 14])[0]
        pay = {"Cancelled": "Refunded", "Returned": "Refunded", "Pending": "Pending"}.get(status, "Completed")
        if pay == "Completed" and rng.random() < 0.05:  # a failed try before the one that worked
            payments.append((len(payments) + 1, oid, method, round(total, 2), "Failed", day.isoformat()))
        payments.append((len(payments) + 1, oid, method, round(total, 2), pay, None if pay == "Pending" else day.isoformat()))
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", order_rows)
    con.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", items)
    con.executemany("INSERT INTO payments VALUES (?,?,?,?,?,?)", payments)
    con.executemany("INSERT INTO reviews VALUES (?,?,?,?,?)", reviews)
    con.commit()
    con.close()
    return path
