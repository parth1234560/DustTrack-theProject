from collections import defaultdict

from fastapi import APIRouter, Depends

from ..core.container import Container
from ..core.deps import get_container, require_any_user
from ..core.errors import AppError
from ..models.domain import Role, User
from ..schemas.api import ErrorResponse, SegmentListResponse, SegmentOut
from ..services.presenters import segment_out

router = APIRouter(prefix="/segments", tags=["segments"])


def _visible_inspections(container: Container, user: User, segment_id: str | None = None):
    inspector_id = user.id if user.role == Role.INSPECTOR else None
    return container.inspections.list(inspector_id=inspector_id, segment_id=segment_id)


@router.get("", response_model=SegmentListResponse, summary="List road segments with latest inspection summary")
def list_segments(user: User = Depends(require_any_user), container: Container = Depends(get_container)):
    by_segment = defaultdict(list)
    for inspection in _visible_inspections(container, user):
        by_segment[inspection.segment_id].append(inspection)
    items = [segment_out(s, by_segment.get(s.id, [])) for s in container.segments.list()]
    return SegmentListResponse(items=items, total=len(items))


@router.get("/{segment_id}", response_model=SegmentOut, responses={404: {"model": ErrorResponse}})
def get_segment(segment_id: str, user: User = Depends(require_any_user), container: Container = Depends(get_container)):
    segment = container.segments.get(segment_id)
    if not segment:
        raise AppError(404, "SEGMENT_NOT_FOUND", "Road segment not found")
    return segment_out(segment, _visible_inspections(container, user, segment_id))
