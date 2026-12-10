"""OpenAPI security descriptions derived from the same operation allowlist used at runtime."""

from .integrations import ROUTES
from .sessions import COOKIE


class AuthContract:
    def __init__(self, app):
        self.generate = app.openapi
        self.schema = None

    def __call__(self):
        if self.schema is not None:
            return self.schema
        spec = self.generate()
        spec.setdefault("components", {})["securitySchemes"] = {
            "BrowserSession": {"type": "apiKey", "in": "cookie", "name": COOKIE},
            "ExplicitBasic": {
                "type": "http",
                "scheme": "basic",
                "description": "Explicit HTTPS client authentication; no browser challenge.",
            },
            "IntegrationBearer": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "LedgerLens integration key",
            },
        }
        for path, methods in spec.get("paths", {}).items():
            for method, operation in methods.items():
                if method not in ("get", "post", "patch", "delete", "put"):
                    continue
                if path.startswith("/health/") or path == "/api/v1/auth/login":
                    operation["security"] = []
                    continue
                browser_only = path in {
                    "/api/v1/auth/activity",
                    "/api/v1/auth/logout",
                    "/api/v1/integrations/audit",
                    "/api/v1/evaluation/training",
                    "/api/v1/evaluation/training/download",
                } or path.startswith(("/api/v1/assistant/", "/api/v1/integrations/keys"))
                operation["security"] = (
                    [{"BrowserSession": []}]
                    if browser_only
                    else [{"BrowserSession": []}, {"ExplicitBasic": []}]
                )
                if path == "/api/v1/integrations/whoami":
                    operation["security"] = []
                route_path = path.replace("{id}", "example-id").replace("{number}", "1")
                for verb, pattern, _, scopes in ROUTES:
                    if verb == method.upper() and pattern.fullmatch(route_path):
                        operation["security"].append({"IntegrationBearer": []})
                        operation["x-integration-scopes"] = sorted(scopes)
                        break
                if method not in ("get", "head"):
                    operation["x-browser-session-csrf"] = (
                        "Exact Origin and X-CSRF-Token are required for browser session writes."
                    )
        self.schema = spec
        return spec
