"""Shared DataTables paging for registries with server-rendered action buttons."""
import re

from django.db import connection
from django.db.models import Q
from django.http import JsonResponse
from django.template.loader import render_to_string


def contains(field, term):
    # SQLite LIKE игнорирует регистр только для ASCII.
    if connection.vendor == "sqlite" and not term.isascii():
        return Q(**{field + "__iregex": re.escape(term)})
    return Q(**{field + "__icontains": term})


class RegistryTableMixin:
    paginate_by = 10
    table_columns = ()
    default_column = 0
    default_desc = False
    rows_template = ""

    def get(self, request, *args, **kwargs):
        params = request.GET
        if "draw" not in params:
            return super().get(request, *args, **kwargs)

        def integer(key, fallback):
            try:
                return max(0, int(params.get(key, fallback)))
            except ValueError:
                return fallback

        qs = self.get_queryset()
        total = qs.count()
        search = params.get("search[value]", "").strip()
        if search:
            if len(search) > 512 or len(search.split()) > 32 or "\x00" in search:
                qs = qs.none()
            else:
                qs = self.filter_table(qs, search)
        filtered = qs.count() if search else total
        column = integer("order[0][column]", self.default_column)
        if column >= len(self.table_columns):
            column = self.default_column
        desc = params.get("order[0][dir]", "desc" if self.default_desc else "asc") == "desc"
        prefix = "-" if desc else ""
        start = min(integer("start", 0), filtered)
        length = max(1, min(integer("length", self.paginate_by), 100))
        rows = qs.order_by(prefix + self.table_columns[column], prefix + "pk")[start:start + length]
        html = render_to_string(self.rows_template, {self.context_object_name: rows}, request=request)
        return JsonResponse({
            "draw": integer("draw", 0), "recordsTotal": total, "recordsFiltered": filtered,
            "html": html,
        })
