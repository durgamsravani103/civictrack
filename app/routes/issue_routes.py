import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session, joinedload

from ..auth import get_optional_user, require_admin, require_user
from ..database import get_db
from ..models import Issue, User
from ..schemas import CATEGORIES, PRIORITIES, STATUSES, IssueCreate


router = APIRouter()
UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
MAX_PHOTO_BYTES = 5 * 1024 * 1024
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
        "priorities": PRIORITIES,
    }


async def store_photo(photo: UploadFile | None) -> str | None:
    if not photo or not photo.filename:
        return None
    extension = Path(photo.filename).suffix.lower()
    file_type = ALLOWED_IMAGE_TYPES.get(extension)
    if file_type is None or photo.content_type != file_type[0]:
        raise ValueError("Upload a JPG, PNG, or WebP image.")

    contents = await photo.read(MAX_PHOTO_BYTES + 1)
    if len(contents) > MAX_PHOTO_BYTES:
        raise ValueError("Images must be 5 MB or smaller.")
    if not file_type[1](contents):
        raise ValueError("The uploaded file is not a valid image of the selected type.")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{extension}"
    destination = UPLOAD_DIR / filename
    destination.write_bytes(contents)
    return filename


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
    category: str = Form(),
    priority: str = Form(),
    latitude: str = Form(default=""),
    longitude: str = Form(default=""),
    address: str = Form(default=""),
    photo: UploadFile | None = File(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    from ..main import templates

    values = {
        "title": title,
        "description": description,
        "category": category,
        "priority": priority,
        "latitude": latitude,
        "longitude": longitude,
        "address": address,
    }
    try:
        form_data = IssueCreate(
            title=title,
            description=description,
            category=category,
            priority=priority,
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
        photo_path = await store_photo(photo)
    except ValueError as error:
        return templates.TemplateResponse(
            request=request,
            name="report.html",
            context=issue_form_context(user, [str(error)], values),
            status_code=422,
        )

    issue = Issue(
        title=form_data.title,
        description=form_data.description,
        category=form_data.category,
        priority=form_data.priority,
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
        context={"user": user, "issues": issues, "created": request.query_params.get("created")},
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
