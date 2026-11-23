import os

from auth_gate import PasswordGate
from scramjet_proxy import app as proxy_app, router

# The deployment entry point is app:app. Keep the underlying FastAPI application
# available as proxy_app for tests and integrations, but expose only the gate here.
app = PasswordGate(proxy_app)

__all__ = ["app", "router"]

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")), log_level="info")
