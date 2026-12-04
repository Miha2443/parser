"""Classify server actions without recording passwords, tokens or request data."""
PAGE_PATHS = frozenset({"/", "/home", "/moscow-property", "/demo", "/updates", "/tdm", "/map", "/apartments", "/apartments/developer",
    "/construction", "/construction/domrf", "/construction/permits", "/construction/tree", "/sales",
    "/commissioning/annual", "/commissioning/operational", "/commissioning/linear", "/commissioning/weekly",
    "/economics/salary", "/economics/ipc", "/economics/accounts", "/economics/mortgage", "/economics/preferential-mortgage",
    "/service/constant-prices", "/service/audit"})


def action(method, path, status):
    if path.startswith("/api/v1/auth/"):
        return None
    if status in {401, 403}:
        return "access_denied"
    if path in {"/api/v1/health", "/api/v1/availability", "/api/v1/audit/navigation"}:
        return None
    if path == "/api/v1/audit/events":
        return "audit_view"
    if "/export" in path:
        return "export" if status < 300 else "export_failed"
    if method not in {"GET", "HEAD", "OPTIONS"}:
        return "operation" if status < 400 else "operation_failed"
    return "data_read" if status < 400 else "request_failed"
