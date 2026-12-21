import os

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

from app.auth import check_login, create_token, create_user, get_current_user

router = APIRouter()


class SignupRequest(BaseModel):
    username: str
    password: str


@router.post("/signup")
def signup(req: SignupRequest):
    if os.environ.get("ALLOW_SIGNUP", "true").strip().lower() in ("false", "0", "no"):
        raise HTTPException(status_code=403, detail="Sign-ups are closed.")
    username = req.username.strip().lower()
    if len(username) < 3 or len(username) > 64:
        raise HTTPException(status_code=400, detail="Username must be 3 to 64 characters")
    if len(req.password) < 8 or len(req.password) > 200:
        raise HTTPException(status_code=400, detail="Password must be 8 to 200 characters")
    if not create_user(username, req.password):
        raise HTTPException(status_code=400, detail="Username already taken")
    return {"message": "Account created"}


@router.post("/login")
def login(form: OAuth2PasswordRequestForm = Depends()):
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
