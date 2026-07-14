# ANSWERS.md — Architecture Answers

---

## Question A: How would you optimise a Django admin changelist that is slow because of N+1 queries and large related dropdowns?

The Django admin changelist becomes slow for two reasons: N+1 queries when
displaying related columns, and huge `<select>` widgets rendering every
related object. Both are addressed with built-in admin hooks.

For N+1 queries, set `list_select_related` on the `ModelAdmin`. This tells
Django to call `select_related()` on the changelist queryset, producing a
single JOINed query instead of one query per row per relation. For example,
`list_select_related = ("customer",)` JOINs the customer table so
`customer.name` in `list_display` no longer fires a query per row. For
reverse or many-to-many relations, override `get_queryset()` and add
`prefetch_related` so the secondary query is shared across all rows.

For large related dropdowns, use `raw_id_fields` or `autocomplete_fields`.
`raw_id_fields` replaces the `<select>` with a small text input showing the
foreign key ID plus a lookup popup, so the page never loads thousands of
options. `autocomplete_fields` goes further: it renders a Select2 widget
backed by the related model's admin `search_fields`, fetching options lazily
via an AJAX endpoint. This requires the target `ModelAdmin` to define
`search_fields`, which powers the autocomplete query. Both approaches keep the
page HTML small and the initial query count low.

For pagination, Django's `Paginator` is the default, but for very large
tables a `PageNumberPagination`-style offset becomes slow because the
database still scans to the offset. In DRF, `CursorPagination` is superior:
it uses an indexed cursor (typically the primary key or a timestamp) so the
database seeks directly to the next page without counting skipped rows,
giving O(1) per-page cost. `LimitOffsetPagination` is simpler but suffers
the same offset-scan problem as `Paginator`. For the admin, the built-in
`Paginator` is usually fine, but for API endpoints serving millions of rows,
`CursorPagination` is the right choice. Combining `list_select_related`,
`autocomplete_fields`, and cursor-based pagination eliminates both the query
explosion and the rendering bottleneck.

---

## Question B: How would you securely handle large file uploads in Django, from the HTTP layer through validation and storage?

Large file uploads require care at every layer to avoid memory exhaustion,
security holes, and denial of service. Django provides several mechanisms
that, combined, form a defence-in-depth strategy.

At the HTTP layer, configure `FILE_UPLOAD_MAX_MEMORY_SIZE` so files above
the threshold are streamed to disk via `TemporaryUploadedFile` instead of
being buffered in memory by `MemoryFileUploadHandler`. Django's default
`MemoryFileUploadHandler` keeps small files in RAM for speed, but
`TemporaryFileUploadHandler` spills large uploads to a temporary file,
preventing a single request from consuming all server memory. Setting
`DATA_UPLOAD_MAX_MEMORY_SIZE` and `FILE_UPLOAD_MAX_MEMORY_SIZE` appropriately
ensures the handler switches to disk for big payloads.

For validation, never trust the client-supplied filename or `Content-Type`.
Use `FileExtensionValidator` to enforce an allow-list of extensions, but
treat this as a first line of defence only — extensions are trivially
spoofed. Perform **magic number validation** by reading the first few bytes
of the file and comparing against known signatures (e.g. `\x89PNG` for PNG,
`%PDF` for PDF) using a library like `python-magic`. This confirms the actual
file type regardless of the extension. Additionally, run **virus scanning**
on the saved file (e.g. with ClamAV via `clamd` or a background Celery task)
before making it available to users, because uploaded files are a classic
malware vector.

For storage, use Django's **Storage API** abstraction so the backend is
swappable. `FileSystemStorage` is fine for local development, but production
should use a dedicated object store (S3, GCS) via `django-storages`, which
streams directly to the cloud and keeps the web tier stateless. Always serve
user-uploaded files from a separate domain or with `Content-Disposition:
attachment` to prevent stored XSS, and never serve uploads from the same
origin as the application. Finally, enforce size limits at the reverse proxy
(e.g. Nginx `client_max_body_size`) so oversized requests are rejected before
they reach Django, and use signed URLs with short TTLs for download access
control.

---

## Summary

| Question | Key Django mechanisms mentioned |
|----------|--------------------------------|
| A | `list_select_related`, `raw_id_fields`, `autocomplete_fields`, `search_fields`, `Paginator`, `CursorPagination`, `LimitOffsetPagination`, `prefetch_related` |
| B | `TemporaryUploadedFile`, `MemoryFileUploadHandler`, `FILE_UPLOAD_MAX_MEMORY_SIZE`, `FileExtensionValidator`, magic number validation, virus scanning, Storage API, `FileSystemStorage` |
