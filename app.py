"""The backend entry point. Vercel looks for the variable called `app` in this file.

Layout:
  app.py             this file: creates the app and plugs in the features
  backend/           one module per feature, plus shared helpers (gemini.py, regions.py)
  public/            the website itself; Vercel serves it directly, so Python never touches it
"""

import os

from fastapi import FastAPI, Request

from backend import access, accounts, gemini, regions
from backend.accounts import router as accounts_router
from backend.common import error
from backend.find import router as find_router
from backend.plan import router as plan_router
from backend.recipe import router as recipe_router
from backend.shopping import router as shopping_router
from backend.swap import router as swap_router
from backend.week import router as week_router

# The automatic /docs pages are switched off so the public link only exposes what the app needs.
app = FastAPI(title="What's Cooking?", docs_url=None, redoc_url=None, openapi_url=None)


# These work without being logged in (they are how a person logs in). Everything else under /api needs a login.
OPEN_PATHS = {"/api/health", "/api/signup", "/api/login", "/api/recover"}


@app.middleware("http")
async def login_gate(request: Request, call_next):
    """Every other /api request needs a valid login token ("Authorization: Bearer ..."), unless the app is open."""
    path = request.url.path
    if path.startswith("/api/") and path not in OPEN_PATHS:
        user = None
        if access.mode() != "open":
            try:
                user = accounts.authenticate(request.headers.get("Authorization"))
            except access.Denied as denied:
                return error(denied.message, denied.status, denied.reason)
        access.current_user.set(user)  # read later, when the request reaches Gemini (backend/gemini.py)
    return await call_next(request)


app.include_router(accounts_router)
app.include_router(recipe_router)
app.include_router(find_router)
app.include_router(plan_router)
app.include_router(week_router)
app.include_router(shopping_router)
app.include_router(swap_router)
# Adding a feature = create backend/<feature>.py with a router, then add one line here.


@app.get("/api/health")
def health():
    """Open /api/health after deploying to check the setup. It never shows the key itself."""
    try:
        states = regions.state_count()
    except (OSError, ValueError, KeyError):
        states = None  # regions.json was not packaged with the function
    return {
        "ok": states is not None and bool(os.environ.get("GEMINI_API_KEY")) and access.mode() != "closed",
        "regions_loaded": states is not None,
        "api_key_set": bool(os.environ.get("GEMINI_API_KEY")),
        "model": gemini.model_name(),
        "access": access.status(),
    }
