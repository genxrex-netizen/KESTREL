from functools import wraps
from flask import session, request, abort

TIERS = ("private", "trusted", "guest")


def current_tier():
    # Private: nginx basic auth already gated the request before it reached Flask —
    # if request.headers has the basic-auth remote_user, tier is private.
    if request.environ.get("REMOTE_USER"):
        return "private"
    if session.get("trusted_code_valid"):
        return "trusted"
    return "guest"


def require_tier(*allowed):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if current_tier() not in allowed:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco
