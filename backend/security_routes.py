"""Bounded MFA verification and audit access; no secrets enter event metadata."""
import json
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from backend.mail_otp import MailDeliveryError, MailLimited, mask_email


def password_setup_response(store, challenge):
    response = JSONResponse({"passwordChangeRequired": True, "csrfToken": challenge.csrf, "expiresIn": 600})
    response.set_cookie(store.settings.password_cookie, challenge.token, max_age=600,
                        secure=store.settings.secure_cookie, httponly=True, samesite="strict", path="/")
    response.delete_cookie(store.settings.cookie_name, secure=store.settings.secure_cookie, httponly=True, samesite="lax", path="/")
    response.delete_cookie(store.settings.challenge_cookie, secure=store.settings.secure_cookie, httponly=True, samesite="strict", path="/")
    return response


async def email_challenge_response(store, challenge, address):
    try:
        await run_in_threadpool(store.deliver_email, challenge, address)
    except MailDeliveryError:
        raise HTTPException(503, "Could not send login email. Try again later.") from None
    response = JSONResponse({"mfaRequired": True, "method": "email", "csrfToken": challenge.csrf,
                             "emailMasked": mask_email(challenge.recipient), "expiresIn": 300, "resendAfter": 60})
    response.set_cookie(store.settings.challenge_cookie, challenge.token, max_age=300,
                        secure=store.settings.secure_cookie, httponly=True, samesite="strict", path="/")
    response.delete_cookie(store.settings.cookie_name, secure=store.settings.secure_cookie, httponly=True, samesite="lax", path="/")
    return response


async def json_body(request, limit=2048):
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "JSON is required")
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > limit:
            raise HTTPException(413, "Request is too large")
    try:
        result = json.loads(content)
        if not isinstance(result, dict):
            raise ValueError()
        return result
    except (ValueError, TypeError):
        raise HTTPException(400, "Invalid request") from None


def security_router(store):
    from backend.auth import client_address, same_origin, session_payload
    router = APIRouter(prefix="/api/v1")

    @router.post("/auth/password/setup")
    async def password_setup(request: Request):
        from backend.auth import LoginLimited
        from backend.mail_otp import EmailChallenge
        if not store.settings.enabled:
            raise HTTPException(409, "Authentication is disabled")
        if not same_origin(request):
            raise HTTPException(403, "Untrusted request origin")
        if store.settings.secure_cookie and not request.headers.get("origin", "").startswith("https://"):
            raise HTTPException(426, "HTTPS is required")
        body = await json_body(request, limit=16384)
        password, confirmation = body.get("password"), body.get("confirmation")
        try:
            valid = isinstance(password, str) and isinstance(confirmation, str) and password == confirmation and len(password.encode("utf-8")) <= 1024
        except UnicodeError:
            valid = False
        if not valid:
            raise HTTPException(422, "Passwords must match and be at most 1024 UTF-8 bytes")
        address = await run_in_threadpool(client_address, request, store.settings)
        try:
            result = await run_in_threadpool(store.finish_password_setup, request.cookies.get(store.settings.password_cookie, ""),
                                             request.headers.get("x-csrf-token", ""), password, address)
        except ValueError as exc:
            await run_in_threadpool(store.audit_event, "password_setup_rejected", address=address, detail={"reason": "password_policy"})
            raise HTTPException(422, str(exc)) from None
        except (LoginLimited, MailLimited):
            raise HTTPException(429, "Too many requests. Try again later.", headers={"Retry-After": "900"}) from None
        except MailDeliveryError:
            raise HTTPException(503, "Login email is not configured") from None
        if result is None:
            raise HTTPException(401, "Password setup expired or cancelled; sign in again")
        if isinstance(result, EmailChallenge):
            response = await email_challenge_response(store, result, address)
        elif result is True:
            response = JSONResponse({"passwordChanged": True})
        else:
            response = JSONResponse({"mfaRequired": True, "csrfToken": result.csrf, "enrollment": result.enrollment})
            response.set_cookie(store.settings.challenge_cookie, result.token, max_age=600,
                                secure=store.settings.secure_cookie, httponly=True, samesite="strict", path="/")
        response.delete_cookie(store.settings.password_cookie, secure=store.settings.secure_cookie, httponly=True, samesite="strict", path="/")
        return response

    @router.post("/auth/mfa/resend")
    async def resend(request: Request):
        if not store.settings.enabled or store.settings.mfa_method != "email":
            raise HTTPException(409, "Email login is not enabled")
        if not same_origin(request):
            raise HTTPException(403, "Untrusted request origin")
        if store.settings.secure_cookie and not request.headers.get("origin", "").startswith("https://"):
            raise HTTPException(426, "HTTPS is required")
        address = await run_in_threadpool(client_address, request, store.settings)
        try:
            challenge = await run_in_threadpool(store.resend_email, request.cookies.get(store.settings.challenge_cookie, ""), request.headers.get("x-csrf-token", ""), address)
        except MailLimited as exc:
            await run_in_threadpool(store.audit_event, "email_send_limited", address=address)
            raise HTTPException(429, "Too many email requests", headers={"Retry-After": str(exc.retry_after)}) from None
        if not challenge:
            raise HTTPException(401, "Login expired or cancelled")
        return await email_challenge_response(store, challenge, address)

    @router.post("/auth/mfa/verify")
    async def verify(request: Request):
        if not store.settings.enabled:
            raise HTTPException(409, "Authentication is disabled")
        if not same_origin(request):
            raise HTTPException(403, "Untrusted request origin")
        if store.settings.secure_cookie and not request.headers.get("origin", "").startswith("https://"):
            raise HTTPException(426, "HTTPS is required")
        body = await json_body(request)
        code = body.get("code")
        if not isinstance(code, str) or len(code) > 80:
            raise HTTPException(400, "Invalid verification code")
        address = await run_in_threadpool(client_address, request, store.settings)
        result = await run_in_threadpool(store.verify_mfa, request.cookies.get(store.settings.challenge_cookie, ""),
                                         request.headers.get("x-csrf-token", ""), code.strip(), address,
                                         request.cookies.get(store.settings.cookie_name))
        if result is False:
            raise HTTPException(429, "Too many verification attempts. Try again in 15 minutes.", headers={"Retry-After": "900"})
        if not result:
            raise HTTPException(401, "Invalid, reused or expired code; retry or sign in again")
        token, principal, codes = result
        response = JSONResponse({**session_payload(store, principal), **({"recoveryCodes": codes} if codes else {})})
        response.set_cookie(store.settings.cookie_name, token, max_age=store.settings.session_seconds,
                            secure=store.settings.secure_cookie, httponly=True, samesite="lax", path="/")
        response.delete_cookie(store.settings.challenge_cookie, secure=store.settings.secure_cookie, httponly=True, samesite="strict", path="/")
        return response

    @router.get("/audit/events")
    async def events(request: Request, before: int | None = Query(default=None, gt=0, le=2**63 - 1), username: str | None = Query(default=None, max_length=254), limit: int = Query(default=100, ge=1, le=500)):
        if not store.settings.audit_enabled:
            raise HTTPException(404, "Audit is disabled")
        principal = getattr(request.state, "principal", None)
        if not principal or not principal.can_audit:
            raise HTTPException(403, "Audit administrator access required")
        rows = await run_in_threadpool(store.read_audit, before=before, username=username, limit=limit)
        return {"events": rows, "nextBefore": rows[-1]["id"] if len(rows) == limit else None, "retentionDays": store.settings.audit_days}

    @router.post("/audit/navigation")
    async def navigation(request: Request):
        if not store.settings.audit_enabled:
            raise HTTPException(404, "Audit is disabled")
        principal = getattr(request.state, "principal", None)
        if not principal:
            raise HTTPException(401, "Authentication required")
        body = await json_body(request)
        path = body.get("path")
        # No query strings, hashes or arbitrary URLs in navigation events.
        from backend.audit_metadata import PAGE_PATHS
        if not isinstance(path, str) or path not in PAGE_PATHS:
            raise HTTPException(400, "Unknown page")
        if path in {"/updates", "/tdm", "/service/constant-prices"} and principal.role != "analyst" or path == "/service/audit" and not principal.can_audit:
            raise HTTPException(403, "Page access denied")
        address = await run_in_threadpool(client_address, request, store.settings)
        await run_in_threadpool(store.audit_event, "page_view", principal.username, address=address, path=path, status=200)
        return {"ok": True}

    return router
