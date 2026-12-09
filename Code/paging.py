"""Small helpers shared by the tables that filter, sort and page their rows.

The view does the filtering and sorting (in SQL where the table is large, in
Python where it already has the rows), then calls ``paginate`` for the slice
the template renders. ``per_page`` only accepts the sizes the interface
offers, so a hand-edited URL cannot ask for a million rows.
"""

PER_PAGE_CHOICES = (10, 25, 50, 100)
DEFAULT_PER_PAGE = 25


def per_page(value, default=DEFAULT_PER_PAGE):
    """The requested page size, or the default when it is not one we offer."""
    try:
        size = int(value)
    except (TypeError, ValueError):
        return default
    return size if size in PER_PAGE_CHOICES else default


def page_number(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 1
    return max(1, number)


def paginate(items, page, size):
    """One page of ``items`` plus the numbers the pager prints."""
    total = len(items)
    pages = max(1, (total + size - 1) // size)
    current = min(page_number(page), pages)
    start = (current - 1) * size
    return {
        "items": items[start:start + size],
        "page": current,
        "pages": pages,
        "per_page": size,
        "total": total,
        "start": start + 1 if total else 0,
        "end": min(start + size, total),
    }


def page_info(total, page, size):
    """Pager numbers for a table whose rows were counted and sliced in SQL."""
    pages = max(1, (total + size - 1) // size)
    current = min(page_number(page), pages)
    start = (current - 1) * size
    return {
        "items": [],
        "page": current,
        "pages": pages,
        "per_page": size,
        "total": total,
        "start": start + 1 if total else 0,
        "end": min(start + size, total),
    }


def slice_for(page, size):
    """(limit, offset) for a SQL query, using the same clamping as paginate."""
    current = page_number(page)
    return size, (current - 1) * size
