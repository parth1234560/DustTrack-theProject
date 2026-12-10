from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from ..core.container import Container
from ..core.deps import get_container, require_any_user, require_inspector, require_supervisor
from ..core.errors import AppError
from ..models.domain import InspectionStatus, Severity, User
from ..schemas.api import (
    DashboardStats,
    ErrorResponse,
    InspectionCreate,
    InspectionListResponse,
    InspectionOut,
    ReviewRequest,
    UploadCompleteResponse,
    UploadUrlRequest,
    UploadUrlResponse,
)
from ..services.dashboard_service import dashboard_stats
from ..services.presenters import inspection_out

router = APIRouter()
ERRORS = {code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 409, 413, 415)}


def _out(container: Container, inspection) -> InspectionOut:
    return inspection_out(inspection, container.segments.get(inspection.segment_id))


# ---------- upload ----------


@router.post("/inspections/upload-url", response_model=UploadUrlResponse, status_code=201, tags=["inspections"],
             responses=ERRORS, summary="Prepare an image upload (returns where to PUT the image)")
def create_upload_url(body: UploadUrlRequest, user: User = Depends(require_inspector),
                      container: Container = Depends(get_container)):
    upload = container.inspection_service.create_upload(user, body.content_type)
    return UploadUrlResponse(
        upload_id=upload.id,
        # Local storage adapter: the backend itself receives the PUT.
        # An S3 adapter would return a presigned absolute URL here instead.
        upload_url=f"/uploads/{upload.id}",
        content_type=upload.content_type,
        max_bytes=container.settings.max_upload_bytes,
        expires_at=upload.expires_at,
        storage=container.settings.storage_backend,
    )


@router.put("/uploads/{upload_id}", response_model=UploadCompleteResponse, tags=["inspections"], responses=ERRORS,
            summary="Upload image bytes (local storage adapter; raw body, not multipart)")
async def put_upload(upload_id: str, request: Request, user: User = Depends(require_inspector),
                     container: Container = Depends(get_container)):
    limit = container.settings.max_upload_bytes
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise AppError(413, "FILE_TOO_LARGE", f"Image must be at most {limit} bytes")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise AppError(413, "FILE_TOO_LARGE", f"Image must be at most {limit} bytes")
        chunks.append(chunk)
    upload = await run_in_threadpool(container.inspection_service.receive_upload, user, upload_id, b"".join(chunks),
                                     request.headers.get("content-type"))
    return UploadCompleteResponse(upload_id=upload.id, status=upload.status.value, size_bytes=upload.size_bytes)


# ---------- inspections ----------


@router.post("/inspections", response_model=InspectionOut, status_code=202, tags=["inspections"], responses=ERRORS,
             summary="Submit an inspection; AI assessment runs asynchronously (poll GET /inspections/{id})")
def create_inspection(body: InspectionCreate, background: BackgroundTasks, user: User = Depends(require_inspector),
                      container: Container = Depends(get_container)):
    service = container.inspection_service
    inspection = service.create_inspection(user, **body.model_dump())
    background.add_task(service.process, inspection.id)
    return _out(container, inspection)


@router.get("/inspections", response_model=InspectionListResponse, tags=["inspections"], responses=ERRORS,
            summary="List inspections (inspectors see only their own)")
def list_inspections(
    user: User = Depends(require_any_user),
    container: Container = Depends(get_container),
    severity: Severity | None = None,
    status: InspectionStatus | None = None,
    segment_id: str | None = None,
    priority_category: Literal["LOW", "MEDIUM", "HIGH"] | None = None,
    sort: Literal["newest", "priority"] = "newest",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    records = container.inspection_service.list_for_user(user, segment_id=segment_id, status=status,
                                                         severity=severity)
    segments = {s.id: s for s in container.segments.list()}
    items = [inspection_out(i, segments.get(i.segment_id)) for i in records]
    if priority_category:
        items = [i for i in items if i.priority and i.priority.category == priority_category]
    if sort == "priority":
        items.sort(key=lambda i: i.priority.score if i.priority else -1, reverse=True)
    return InspectionListResponse(items=items[offset:offset + limit], total=len(items), limit=limit, offset=offset)


@router.get("/inspections/{inspection_id}", response_model=InspectionOut, tags=["inspections"], responses=ERRORS)
def get_inspection(inspection_id: str, user: User = Depends(require_any_user),
                   container: Container = Depends(get_container)):
    return _out(container, container.inspection_service.get_for_user(user, inspection_id))


@router.get("/inspections/{inspection_id}/image", tags=["inspections"], responses=ERRORS,
            response_class=Response, summary="Inspection photograph (authorised)")
def get_inspection_image(inspection_id: str, user: User = Depends(require_any_user),
                         container: Container = Depends(get_container)):
    data, content_type = container.inspection_service.read_image(user, inspection_id)
    return Response(content=data, media_type=content_type,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})


@router.post("/inspections/{inspection_id}/retry", response_model=InspectionOut, status_code=202,
             tags=["inspections"], responses=ERRORS, summary="Re-run AI assessment for a FAILED inspection")
def retry_inspection(inspection_id: str, background: BackgroundTasks, user: User = Depends(require_any_user),
                     container: Container = Depends(get_container)):
    service = container.inspection_service
    inspection = service.retry(user, inspection_id)
    background.add_task(service.process, inspection.id)
    return _out(container, inspection)


@router.post("/inspections/{inspection_id}/review", response_model=InspectionOut, tags=["inspections"],
             responses=ERRORS, summary="Supervisor confirms or overrides the AI severity")
def review_inspection(inspection_id: str, body: ReviewRequest, user: User = Depends(require_supervisor),
                      container: Container = Depends(get_container)):
    inspection = container.inspection_service.review(user, inspection_id, body.severity, body.notes)
    return _out(container, inspection)


# ---------- dashboard ----------


@router.get("/dashboard/stats", response_model=DashboardStats, tags=["dashboard"], responses=ERRORS)
def get_dashboard_stats(user: User = Depends(require_supervisor), container: Container = Depends(get_container)):
    return dashboard_stats(container.inspections, container.segments)
