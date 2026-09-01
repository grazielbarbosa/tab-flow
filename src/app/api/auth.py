from fastapi import APIRouter, HTTPException, Query

from app.services.google_workspace import build_oauth_flow, exchange_google_code

router = APIRouter()


@router.get("/google")
def google_auth():
    flow = build_oauth_flow()
    authorization_url, state = flow.authorization_url(access_type="offline", prompt="consent")
    return {"authorization_url": authorization_url, "state": state}


@router.get("/google/callback")
def google_callback(code: str = Query(...), state: str | None = None):
    try:
        credentials = exchange_google_code(code, state)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Google OAuth failed: {exc}") from exc
    return {"authenticated": credentials.valid}
