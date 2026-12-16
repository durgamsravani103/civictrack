import os

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import (
    COOKIE_NAME,
    create_access_token,
    get_optional_user,
    hash_password,
    verify_password,
)
from ..database import get_db
from ..models import User
from ..schemas import UserCreate


router = APIRouter()


def form_errors(error: ValidationError) -> list[str]:
    return [str(item["msg"]).replace("Value error, ", "") for item in error.errors()]


@router.get("/signup")
def signup_page(request: Request, db: Session = Depends(get_db)):
    user = get_optional_user(request, db)
    if user:
        return RedirectResponse("/", status_code=303)
    from ..main import templates

    return templates.TemplateResponse(
        request=request, name="signup.html", context={"user": None, "errors": []}
    )


@router.post("/signup")
def signup(
    request: Request,
    name: str = Form(),
    email: str = Form(),
    password: str = Form(),
    db: Session = Depends(get_db),
):
    from ..main import templates

    try:
        data = UserCreate(name=name, email=email, password=password)
    except ValidationError as error:
        return templates.TemplateResponse(
            request=request,
            name="signup.html",
            context={"user": None, "errors": form_errors(error), "name": name, "email": email},
            status_code=422,
        )

    user = User(name=data.name, email=str(data.email).lower(), password_hash=hash_password(data.password))
    db.add(user)
    try:
        db.commit()
        db.refresh(user)
    except IntegrityError:
        db.rollback()
        return templates.TemplateResponse(
            request=request,
            name="signup.html",
            context={
                "user": None,
                "errors": ["An account with that email address already exists."],
                "name": name,
                "email": email,
            },
            status_code=409,
        )

    response = RedirectResponse("/my-issues", status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        create_access_token(user.id),
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "false").lower() == "true",
        samesite="lax",
        max_age=int(os.getenv("ACCESS_TOKEN_MINUTES", "1440")) * 60,
        path="/",
    )
    return response


@router.get("/login")
def login_page(request: Request, db: Session = Depends(get_db)):
    user = get_optional_user(request, db)
    if user:
        return RedirectResponse("/", status_code=303)
    from ..main import templates

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"user": None, "error": request.query_params.get("error")},
    )


@router.post("/login")
def login(
    request: Request,
    email: str = Form(),
    password: str = Form(),
    db: Session = Depends(get_db),
):
    from ..main import templates

    normalized_email = email.strip().lower()
    user = db.query(User).filter(User.email == normalized_email).first()
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"user": None, "error": "Invalid email or password.", "email": email},
            status_code=401,
        )

    response = RedirectResponse("/admin" if user.role == "admin" else "/my-issues", status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        create_access_token(user.id),
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "false").lower() == "true",
        samesite="lax",
        max_age=int(os.getenv("ACCESS_TOKEN_MINUTES", "1440")) * 60,
        path="/",
    )
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax")
    return response
