"""Shared DRF pagination.

``page_size`` is client-tunable so clients can pull whole collections (the
demo library fetches one page of 50) without paginating client-side; it is
capped so nobody can request a page of a million rows.
"""

from rest_framework.pagination import PageNumberPagination


class DefaultPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100
