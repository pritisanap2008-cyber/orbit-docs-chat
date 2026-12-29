import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

from app import ratelimit
from app.auth import check_login, create_token, create_user, get_current_user

router = APIRouter()

SIGNUP_PER_IP = 5
SIGNUP_GLOBAL = 40
LOGIN_PER_IP = 30
LOGIN_GLOBAL = 300


class SignupRequest(BaseModel):
    username: str
    password: str


@router.post("/signup")
def signup(req: SignupRequest, request: Request):
    if os.environ.get("ALLOW_SIGNUP", "true").strip().lower() in ("false", "0", "no"):
        raise HTTPException(status_code=403, detail="Sign-ups are closed.")
    username = req.username.strip().lower()
    if len(username) < 3 or len(username) > 64:
        raise HTTPException(status_code=400, detail="Username must be 3 to 64 characters")
    if len(req.password) < 8 or len(req.password) > 200:
        raise HTTPException(status_code=400, detail="Password must be 8 to 200 characters")

    ip = ratelimit.client_ip(request)
    ratelimit.check(ip, "signup", SIGNUP_PER_IP, 3600, "Too many accounts were created from this connection.")
    ratelimit.check("all", "signup", SIGNUP_GLOBAL, 3600, "Sign-ups are very busy right now.")

    if not create_user(username, req.password):
        raise HTTPException(status_code=400, detail="Username already taken")
    return {"message": "Account created"}


@router.post("/login")
def login(request: Request, form: OAuth2PasswordRequestForm = Depends()):
    ip = ratelimit.client_ip(request)
    ratelimit.check(ip, "login", LOGIN_PER_IP, 600, "Too many sign-in attempts from this connection.")
    ratelimit.check("all", "login", LOGIN_GLOBAL, 600, "Sign-in is very busy right now.")

    user_id = check_login(form.username.strip().lower(), form.password)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Wrong username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {"access_token": create_token(user_id), "token_type": "bearer"}


@router.get("/me")
def me(user_id: int = Depends(get_current_user)):
    return {"user_id": user_id}
