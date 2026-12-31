"""Páginas de una lista que ya se conoce entera, con la forma de las de la base."""

from flask_sqlalchemy.pagination import Pagination

from .query_params import page_arg


class _Pages(Pagination):
    def _query_items(self):
        items = self._query_args["items"]

        return items[self._query_offset : self._query_offset + self.per_page]

    def _query_count(self) -> int:
        return len(self._query_args["items"])


def paginate_list(items: list, per_page: int) -> Pagination:
    """La página que pide la URL, o la última si ya no existe."""
    return _Pages(
        items=items,
        page=min(page_arg(), max(1, -(-len(items) // per_page))),
        per_page=per_page,
        max_per_page=per_page,
    )
