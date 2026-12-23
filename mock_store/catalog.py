"""Seed data for the mock storefront: 25 products listed over 3 pages."""

from copy import deepcopy
from typing import TypedDict


class Product(TypedDict):
    sku: str
    title: str
    spec: str
    drawing: str
    price: float
    in_stock: bool


_ROWS = [
    ("No. 4 Smoothing Plane", "Ductile iron, 50 mm blade", "plane", 148.00, True),
    ("Bevel-Edge Chisel, 25 mm", "O1 steel, ash handle", "chisel", 64.00, True),
    ("Dovetail Saw, 15 tpi", "Brass back, 240 mm plate", "saw", 119.00, True),
    ("Joiner's Mallet", "Beech head, 620 g", "mallet", 42.50, True),
    ("Try Square, 150 mm", "Hardened blade, rosewood stock", "square", 58.00, True),
    ("Sharpening Stone, 1000 grit", "Ceramic, 210 x 70 mm", "stone", 47.00, True),
    ("Low-Angle Block Plane", "Bronze body, 35 mm blade", "plane", 132.00, False),
    ("Mortise Chisel, 10 mm", "A2 steel, hooped handle", "chisel", 71.00, True),
    ("Tenon Saw, 11 tpi", "Brass back, 350 mm plate", "saw", 154.00, True),
    ("Carver's Mallet", "Lignum vitae, 480 g", "mallet", 56.00, True),
    ("Double Square, 100 mm", "Satin chrome, sliding blade", "square", 88.00, True),
    ("Sharpening Stone, 6000 grit", "Ceramic, 210 x 70 mm", "stone", 79.00, True),
    ("No. 5 Jack Plane", "Ductile iron, 50 mm blade", "plane", 176.00, True),
    ("Paring Chisel, 19 mm", "O1 steel, long pattern", "chisel", 82.00, True),
    ("Carcass Saw, 14 tpi", "Brass back, 280 mm plate", "saw", 138.00, True),
    ("Dead-Blow Mallet", "Shot-filled, 900 g", "mallet", 39.00, True),
    ("Engineer's Square, 75 mm", "Hardened steel, grade B", "square", 34.50, True),
    ("Diamond Plate, 400 grit", "Steel core, 200 x 75 mm", "stone", 96.00, False),
    ("No. 7 Jointer Plane", "Ductile iron, 60 mm blade", "plane", 1249.00, True),
    ("Skew Chisel Pair, 12 mm", "O1 steel, left and right", "chisel", 94.00, True),
    ("Rip Panel Saw, 7 tpi", "Taper-ground, 560 mm plate", "saw", 187.00, True),
    ("Brass Adjusting Hammer", "Turned head, 110 g", "mallet", 36.00, True),
    ("Mitre Square, 200 mm", "Fixed 45 degrees, rosewood", "square", 67.00, True),
    ("Leather Strop, Two-Sided", "Oak board, compound included", "stone", 29.00, True),
    ("Shoulder Plane, 19 mm", "Bronze body, A2 blade", "plane", 214.00, True),
]

_SEED: list[Product] = [
    {
        "sku": f"SKU-{number:03d}",
        "title": title,
        "spec": spec,
        "drawing": drawing,
        "price": price,
        "in_stock": in_stock,
    }
    for number, (title, spec, drawing, price, in_stock) in enumerate(_ROWS, start=1)
]

# SKU-009 closes page 1 and opens page 2. Live stores do this whenever the listing
# shifts between two page requests, so the crawler has to cope with it.
PAGES: list[list[str]] = [
    [f"SKU-{n:03d}" for n in range(1, 10)],
    [f"SKU-{n:03d}" for n in range(9, 18)],
    [f"SKU-{n:03d}" for n in range(18, 26)],
]


def fresh_catalog() -> dict[str, Product]:
    """Return an independent copy of the seed catalog, keyed by SKU."""
    return {product["sku"]: deepcopy(product) for product in _SEED}
