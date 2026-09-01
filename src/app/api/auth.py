from fastapi import APIRouter, HTTPException, Query, Request

from app.services.google_workspace import build_oauth_flow, exchange_google_code

router = APIRouter()


@router.get("/google")
def google_auth(request: Request):
    flow = build_oauth_flow()
    authorization_url, state = flow.authorization_url(access_type="offline", prompt="consent")
    request.session["google_oauth_state"] = state
    return {"authorization_url": authorization_url, "state": state}


@router.get("/google/callback")
def google_callback(request: Request, code: str = Query(...), state: str = Query(...)):
    expected_state = request.session.pop("google_oauth_state", None)
    if not expected_state or state != expected_state:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    try:
        credentials = exchange_google_code(code, state)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Google OAuth failed") from exc
    return {"authenticated": credentials.valid}
