import asyncio
import math
import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session, joinedload

from ..ai import analyze_issue, summarize_issues
from ..auth import get_optional_user, require_admin, require_user
from ..database import get_db
from ..models import Issue, User
from ..schemas import CATEGORIES, PRIORITIES, STATUSES, IssueCreate


router = APIRouter()
UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
STAGING_DIR = UPLOAD_DIR.parent / "staged_uploads"
MAX_PHOTO_BYTES = 5 * 1024 * 1024
STAGED_PHOTO_PATTERN = re.compile(r"^[a-f0-9]{32}\.(jpg|jpeg|png|webp)$")
ALLOWED_IMAGE_TYPES = {
    ".jpg": ("image/jpeg", lambda data: data.startswith(b"\xff\xd8\xff")),
    ".jpeg": ("image/jpeg", lambda data: data.startswith(b"\xff\xd8\xff")),
    ".png": ("image/png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    ".webp": ("image/webp", lambda data: data.startswith(b"RIFF") and data[8:12] == b"WEBP"),
}
STATUS_COLORS = {"Reported": "#ef6c43", "In Progress": "#e6a23c", "Resolved": "#23927f"}


def validation_messages(error: ValidationError) -> list[str]:
    return [str(item["msg"]).replace("Value error, ", "") for item in error.errors()]


def issue_form_context(user: User, errors=None, values=None):
    return {
        "user": user,
        "errors": errors or [],
        "values": values or {},
        "categories": CATEGORIES,
    }


async def read_photo(photo: UploadFile | None) -> tuple[bytes | None, str | None]:
    if not photo or not photo.filename:
        return None, None
    extension = Path(photo.filename).suffix.lower()
    file_type = ALLOWED_IMAGE_TYPES.get(extension)
    if file_type is None or photo.content_type != file_type[0]:
        raise ValueError("Upload a JPG, PNG, or WebP image.")

    contents = await photo.read(MAX_PHOTO_BYTES + 1)
    if len(contents) > MAX_PHOTO_BYTES:
        raise ValueError("Images must be 5 MB or smaller.")
    if not file_type[1](contents):
        raise ValueError("The uploaded file is not a valid image of the selected type.")

    return contents, extension


def save_photo(contents: bytes, extension: str) -> str:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{extension}"
    (UPLOAD_DIR / filename).write_bytes(contents)
    return filename


def stage_photo(contents: bytes, extension: str) -> str:
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    token = f"{uuid.uuid4().hex}{extension}"
    (STAGING_DIR / token).write_bytes(contents)
    return token


def read_staged_photo(token: str) -> tuple[bytes, str]:
    if not STAGED_PHOTO_PATTERN.fullmatch(token):
        raise ValueError("The saved photo could not be found. Please upload it again.")
    path = STAGING_DIR / token
    try:
        contents = path.read_bytes()
    except FileNotFoundError as error:
        raise ValueError("The saved photo could not be found. Please upload it again.") from error

    extension = path.suffix.lower()
    file_type = ALLOWED_IMAGE_TYPES[extension]
    if len(contents) > MAX_PHOTO_BYTES or not file_type[1](contents):
        raise ValueError("The saved photo is invalid. Please upload it again.")
    return contents, extension


def delete_staged_photo(token: str):
    if STAGED_PHOTO_PATTERN.fullmatch(token):
        try:
            (STAGING_DIR / token).unlink(missing_ok=True)
        except FileNotFoundError:
            pass


def cleanup_staged_photos():
    if not STAGING_DIR.exists():
        return
    cutoff = time.time() - 24 * 60 * 60
    for path in STAGING_DIR.iterdir():
        if path.is_file() and path.stat().st_mtime < cutoff:
            path.unlink()


def find_duplicate(db: Session, category: str, latitude: float, longitude: float):
    latitude_delta = 100 / 111_320
    longitude_delta = min(
        180,
        100 / (111_320 * max(abs(math.cos(math.radians(latitude))), 0.01)),
    )
    candidates = (
        db.query(Issue)
        .filter(
            Issue.category == category,
            Issue.status != "Resolved",
            Issue.latitude.between(latitude - latitude_delta, latitude + latitude_delta),
            Issue.longitude.between(longitude - longitude_delta, longitude + longitude_delta),
        )
        .all()
    )
    nearby = [
        issue
        for issue in candidates
        if distance_meters(latitude, longitude, issue.latitude, issue.longitude) <= 100
    ]
    return min(
        nearby,
        key=lambda issue: distance_meters(latitude, longitude, issue.latitude, issue.longitude),
        default=None,
    )


def distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_radius = 6_371_000
    lat1, lat2 = math.radians(lat1), math.radians(lat2)
    delta_lat = lat2 - lat1
    delta_lon = math.radians(lon2 - lon1)
    value = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return earth_radius * 2 * math.atan2(math.sqrt(value), math.sqrt(1 - value))


@router.get("/")
def public_map(request: Request, db: Session = Depends(get_db)):
    from ..main import templates

    user = get_optional_user(request, db)
    issues = (
        db.query(Issue)
        .options(joinedload(Issue.user))
        .filter(Issue.latitude.isnot(None), Issue.longitude.isnot(None))
        .order_by(Issue.created_at.desc())
        .all()
    )
    map_issues = [
        {
            "id": issue.id,
            "title": issue.title,
            "description": issue.description,
            "category": issue.category,
            "priority": issue.priority,
            "status": issue.status,
            "latitude": issue.latitude,
            "longitude": issue.longitude,
            "address": issue.address or "",
            "created_at": issue.created_at.strftime("%b %d, %Y"),
            "upvotes": issue.upvotes,
        }
        for issue in issues
    ]
    return templates.TemplateResponse(
        request=request,
        name="public_map.html",
        context={"user": user, "issues": map_issues, "status_colors": STATUS_COLORS},
    )


@router.get("/report")
def report_page(request: Request, user: User = Depends(require_user)):
    from ..main import templates

    return templates.TemplateResponse(
        request=request, name="report.html", context=issue_form_context(user)
    )


@router.post("/report")
async def create_issue(
    request: Request,
    title: str = Form(),
    description: str = Form(),
    category: str = Form(default=""),
    latitude: str = Form(default=""),
    longitude: str = Form(default=""),
    address: str = Form(default=""),
    force_submit: bool = Form(default=False),
    staged_photo: str = Form(default=""),
    photo: UploadFile | None = File(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    from ..main import templates

    cleanup_staged_photos()
    values = {
        "title": title,
        "description": description,
        "category": category,
        "latitude": latitude,
        "longitude": longitude,
        "address": address,
        "staged_photo": staged_photo,
    }
    if category and category not in CATEGORIES:
        return templates.TemplateResponse(
            request=request,
            name="report.html",
            context=issue_form_context(user, ["Choose a valid issue category."], values),
            status_code=422,
        )
    try:
        form_data = IssueCreate(
            title=title,
            description=description,
            latitude=float(latitude) if latitude.strip() else None,
            longitude=float(longitude) if longitude.strip() else None,
            address=address,
        )
    except (ValidationError, ValueError) as error:
        errors = validation_messages(error) if isinstance(error, ValidationError) else [
            "Choose a valid location on the map."
        ]
        return templates.TemplateResponse(
            request=request,
            name="report.html",
            context=issue_form_context(user, errors, values),
            status_code=422,
        )

    try:
        photo_bytes, photo_extension = await read_photo(photo)
        if photo_bytes is None and staged_photo:
            photo_bytes, photo_extension = read_staged_photo(staged_photo)
    except ValueError as error:
        return templates.TemplateResponse(
            request=request,
            name="report.html",
            context=issue_form_context(user, [str(error)], values),
            status_code=422,
        )

    analysis = await asyncio.to_thread(
        analyze_issue,
        form_data.title,
        form_data.description,
        photo_bytes,
        ALLOWED_IMAGE_TYPES[photo_extension][0] if photo_extension else None,
        category or None,
    )

    duplicate = None
    if not force_submit:
        duplicate = find_duplicate(
            db, analysis["category"], form_data.latitude, form_data.longitude
        )
    if duplicate is not None:
        staged_token = staged_photo
        if photo_bytes is not None and not staged_token:
            staged_token = stage_photo(photo_bytes, photo_extension)
        return templates.TemplateResponse(
            request=request,
            name="duplicate.html",
            context={
                "user": user,
                "duplicate": duplicate,
                "title": form_data.title,
                "description": form_data.description,
                "selected_category": category,
                "latitude": form_data.latitude,
                "longitude": form_data.longitude,
                "address": form_data.address or "",
                "staged_photo": staged_token,
            },
        )

    photo_path = save_photo(photo_bytes, photo_extension) if photo_bytes else None
    if staged_photo:
        delete_staged_photo(staged_photo)
    issue = Issue(
        title=form_data.title,
        description=form_data.description,
        description_en=analysis["description_en"],
        category=analysis["category"],
        priority=analysis["priority"],
        ai_reason=analysis["reason"],
        latitude=form_data.latitude,
        longitude=form_data.longitude,
        address=form_data.address,
        photo_path=photo_path,
        user_id=user.id,
    )
    db.add(issue)
    db.commit()
    return RedirectResponse("/my-issues?created=1", status_code=303)


@router.get("/my-issues")
def my_issues(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    from ..main import templates

    issues = (
        db.query(Issue)
        .filter(Issue.user_id == user.id)
        .order_by(Issue.created_at.desc())
        .all()
    )
    return templates.TemplateResponse(
        request=request,
        name="my_issues.html",
        context={
            "user": user,
            "issues": issues,
            "created": request.query_params.get("created"),
            "upvoted": request.query_params.get("upvoted"),
        },
    )


@router.get("/admin")
def admin_dashboard(
    request: Request,
    status: str = "",
    category: str = "",
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from ..main import templates

    query = db.query(Issue).options(joinedload(Issue.user))
    if status in STATUSES:
        query = query.filter(Issue.status == status)
    if category in CATEGORIES:
        query = query.filter(Issue.category == category)
    issues = query.order_by(Issue.created_at.desc()).all()
    total = db.query(Issue).count()
    resolved = db.query(Issue).filter(Issue.status == "Resolved").count()
    pending = db.query(Issue).filter(Issue.status != "Resolved").count()
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "user": user,
            "issues": issues,
            "statuses": STATUSES,
            "categories": CATEGORIES,
            "priorities": PRIORITIES,
            "selected_status": status,
            "selected_category": category,
            "total": total,
            "resolved": resolved,
            "pending": pending,
            "updated": request.query_params.get("updated"),
        },
    )


@router.post("/admin/issues/{issue_id}/status")
def update_issue_status(
    issue_id: int,
    status: str = Form(),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if status not in STATUSES:
        raise HTTPException(status_code=422, detail="Invalid issue status.")
    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if issue is None:
        raise HTTPException(status_code=404, detail="Issue not found.")
    issue.status = status
    db.commit()
    return RedirectResponse("/admin?updated=1", status_code=303)


@router.post("/admin/issues/{issue_id}/classification")
def update_issue_classification(
    issue_id: int,
    category: str = Form(),
    priority: str = Form(),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if category not in CATEGORIES or priority not in PRIORITIES:
        raise HTTPException(status_code=422, detail="Invalid issue category or priority.")
    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if issue is None:
        raise HTTPException(status_code=404, detail="Issue not found.")
    issue.category = category
    issue.priority = priority
    db.commit()
    return RedirectResponse("/admin?classification_updated=1", status_code=303)


@router.post("/issues/{issue_id}/upvote")
def upvote_issue(
    issue_id: int,
    staged_photo: str = Form(default=""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    if issue is None:
        raise HTTPException(status_code=404, detail="Issue not found.")
    if issue.status == "Resolved":
        raise HTTPException(status_code=409, detail="This issue has already been resolved.")
    updated = db.query(Issue).filter(
        Issue.id == issue_id, Issue.status != "Resolved"
    ).update(
        {Issue.upvotes: Issue.upvotes + 1}, synchronize_session=False
    )
    if not updated:
        raise HTTPException(status_code=409, detail="This issue has already been resolved.")
    db.commit()
    delete_staged_photo(staged_photo)
    return RedirectResponse("/my-issues?upvoted=1", status_code=303)


@router.post("/admin/insights")
async def admin_insights(
    request: Request,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from ..main import templates

    recent_issues = (
        db.query(Issue).order_by(Issue.created_at.desc()).limit(30).all()
    )
    insight_data = [
        {
            "title": issue.title,
            "description": (issue.description_en or issue.description)[:500],
            "category": issue.category,
            "priority": issue.priority,
            "status": issue.status,
            "latitude": issue.latitude,
            "longitude": issue.longitude,
            "reported": issue.created_at.strftime("%Y-%m-%d"),
        }
        for issue in recent_issues
    ]
    summary = await asyncio.to_thread(summarize_issues, insight_data)
    return templates.TemplateResponse(
        request=request,
        name="admin_insights.html",
        context={
            "user": user,
            "summary": summary,
            "issue_count": len(insight_data),
        },
    )
