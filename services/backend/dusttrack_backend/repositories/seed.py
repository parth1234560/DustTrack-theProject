"""Demonstration seed data for local development.

SEG-001..SEG-003 reuse the IDs, names, wards and coordinates from the legacy
DynamoDB seed (infra/terraform/modules/database/main.tf). The remaining
segments are realistic demo roads around the DTU / Rohini area of Delhi.
Coordinates are approximate and for demonstration only.
"""

import logging

from ..core.config import Settings
from ..core.security import hash_password
from ..models.domain import RoadCategory, Role, Segment, User
from .base import SegmentRepository, UserRepository

logger = logging.getLogger(__name__)

DEMO_SEGMENTS = [
    Segment("SEG-001", "DTU Main Gate Road", "WARD-05", RoadCategory.COLLECTOR, 0.42, 28.7510, 77.1188,
            [[77.1169, 28.7501], [77.1188, 28.7510], [77.1204, 28.7518]],
            "Campus main gate approach; heavy two-wheeler and bus traffic at shift changes."),
    Segment("SEG-002", "Library Approach", "WARD-05", RoadCategory.LOCAL, 0.31, 28.7495, 77.1161,
            [[77.1148, 28.7488], [77.1161, 28.7495], [77.1176, 28.7500]],
            "Pedestrian-heavy internal road leading to the central library."),
    Segment("SEG-003", "Workshop Lane", "WARD-06", RoadCategory.LOCAL, 0.33, 28.7497, 77.1227,
            [[77.1212, 28.7489], [77.1227, 28.7497], [77.1241, 28.7505]],
            "Service lane beside workshops; construction material often stored roadside."),
    Segment("SEG-004", "Bawana Road (DTU stretch)", "WARD-05", RoadCategory.ARTERIAL, 1.8, 28.7468, 77.1135,
            [[77.1040, 28.7442], [77.1135, 28.7468], [77.1230, 28.7449]],
            "Arterial road with freight traffic to Bawana industrial area; unpaved shoulders."),
    Segment("SEG-005", "Shahbad Daulatpur Main Road", "WARD-06", RoadCategory.COLLECTOR, 0.9, 28.7556, 77.1102,
            [[77.1060, 28.7540], [77.1102, 28.7556], [77.1150, 28.7571]],
            "Village main road connecting residential lanes to Bawana Road."),
    Segment("SEG-006", "Rohini Sector 17 Market Road", "WARD-07", RoadCategory.COLLECTOR, 0.7, 28.7330, 77.1260,
            [[77.1225, 28.7318], [77.1260, 28.7330], [77.1298, 28.7342]],
            "Market frontage with roadside vending and frequent stop-start traffic."),
    Segment("SEG-007", "Outer Ring Road Service Lane", "WARD-07", RoadCategory.ARTERIAL, 2.4, 28.7205, 77.1312,
            [[77.1210, 28.7181], [77.1312, 28.7205], [77.1420, 28.7230]],
            "High-speed corridor service lane; dust resuspension from heavy vehicles."),
    Segment("SEG-008", "Hostel Block Internal Road", "WARD-05", RoadCategory.LOCAL, 0.25, 28.7532, 77.1172,
            [[77.1160, 28.7526], [77.1172, 28.7532], [77.1185, 28.7538]],
            "Low-traffic internal road between hostel blocks."),
]


def seed_demo_data(settings: Settings, segments: SegmentRepository, users: UserRepository) -> None:
    if segments.count() == 0:
        for segment in DEMO_SEGMENTS:
            segments.upsert(segment)
        logger.info("Seeded %d demo road segments", len(DEMO_SEGMENTS))

    if settings.auth_mode != "local":
        return  # users live in the identity provider (Cognito), not in the local database

    demo_users = [
        ("USR-INSPECTOR-1", "inspector1", "Demo Inspector", Role.INSPECTOR, settings.demo_inspector_password),
        ("USR-SUPERVISOR-1", "supervisor1", "Demo Supervisor", Role.SUPERVISOR, settings.demo_supervisor_password),
    ]
    for user_id, username, display_name, role, password in demo_users:
        if not password:
            logger.warning("No password configured for demo user %s; user not created", username)
            continue
        existing = users.get(user_id)
        # Re-hash only if the configured password changed, so restarts are cheap.
        if existing and _same_password(existing.password_hash, password):
            continue
        users.upsert(User(user_id, username, display_name, role, hash_password(password)))
        logger.info("Provisioned local demo user %s (%s)", username, role.value)


def _same_password(stored_hash: str, password: str) -> bool:
    from ..core.security import verify_password

    return verify_password(password, stored_hash)
