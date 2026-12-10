import json
import os
import base64
import uuid
import urllib.parse
import urllib.request
import math
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")

inspections = dynamodb.Table(os.environ["INSPECTIONS_TABLE"])
segments = dynamodb.Table(os.environ["SEGMENTS_TABLE"])
cleaning_events = dynamodb.Table(os.environ["CLEANING_EVENTS_TABLE"])
photo_bucket = os.environ["PHOTO_BUCKET"]
upload_url_expires = int(os.environ.get("UPLOAD_URL_EXPIRES", "900"))

ALLOWED_FILE_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
VALID_CLEANING_METHODS = {"MANUAL", "MECHANICAL"}
INSPECTOR_GROUPS = {"inspectors", "supervisors", "admins"}
SUPERVISOR_GROUPS = {"supervisors", "admins"}
DEFAULT_PAGE_LIMIT = 25
MAX_PAGE_LIMIT = 100
DEFAULT_DYNAMIC_WARD = "GPS-DETECTED"
ROAD_SEARCH_RADII_METERS = [500]
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
NOMINATIM_ENDPOINT = "https://nominatim.openstreetmap.org/reverse"
OSM_USER_AGENT = "DustTrack/1.0 municipal road dust MVP"


def decimal_default(value):
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    raise TypeError(f"Unsupported type: {type(value).__name__}")


def to_dynamo(value):
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, list):
        return [to_dynamo(item) for item in value]
    if isinstance(value, dict):
        return {key: to_dynamo(item) for key, item in value.items() if item is not None}
    return value


def number_or_none(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def point_distance_meters(lat1, lon1, lat2, lon2):
    radius = 6371000
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    d_phi = math.radians(float(lat2) - float(lat1))
    d_lambda = math.radians(float(lon2) - float(lon1))
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def response(status_code, payload):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "content-type,authorization",
            "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        },
        "body": json.dumps(payload, default=decimal_default),
    }


def error(status_code, code, message):
    return response(status_code, {"error": {"code": code, "message": message}})


def parse_body(event):
    try:
        return json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return None


def claims_from_event(event):
    return (
        event.get("requestContext", {})
        .get("authorizer", {})
        .get("jwt", {})
        .get("claims", {})
    )


def groups_from_event(event):
    groups = claims_from_event(event).get("cognito:groups", [])
    if isinstance(groups, str):
        try:
            parsed = json.loads(groups)
            if isinstance(parsed, list):
                return {str(group).strip() for group in parsed if str(group).strip()}
        except json.JSONDecodeError:
            pass
        normalized = groups.replace("[", "").replace("]", "").replace('"', "").replace("'", "")
        separators = normalized.replace(",", " ").split()
        return {group.strip() for group in separators if group.strip()}
    if isinstance(groups, list):
        return set(groups)
    return set()


def require_group(event, allowed_groups):
    groups = groups_from_event(event)
    if groups.intersection(allowed_groups):
        return None
    return error(403, "FORBIDDEN", "Your account is not allowed to perform this action")


def page_limit(event):
    params = event.get("queryStringParameters") or {}
    try:
        return max(1, min(MAX_PAGE_LIMIT, int(params.get("limit", DEFAULT_PAGE_LIMIT))))
    except (TypeError, ValueError):
        return DEFAULT_PAGE_LIMIT


def encode_cursor(key):
    if not key:
        return None
    raw = json.dumps(key, default=decimal_default, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(event):
    cursor = (event.get("queryStringParameters") or {}).get("cursor")
    if not cursor:
        return None
    try:
        padded = cursor + ("=" * (-len(cursor) % 4))
        return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        raise ValueError("Invalid pagination cursor")


def scan_page(table, event):
    args = {"Limit": page_limit(event)}
    cursor = decode_cursor(event)
    if cursor:
        args["ExclusiveStartKey"] = cursor
    result = table.scan(**args)
    return result.get("Items", []), encode_cursor(result.get("LastEvaluatedKey"))


def query_by_ward(table, ward_id, event):
    args = {
        "IndexName": "ward-priority-index",
        "KeyConditionExpression": Key("wardId").eq(ward_id),
        "ScanIndexForward": False,
        "Limit": page_limit(event),
    }
    cursor = decode_cursor(event)
    if cursor:
        args["ExclusiveStartKey"] = cursor

    result = table.query(**args)
    return result.get("Items", []), encode_cursor(result.get("LastEvaluatedKey"))


def priority_level(score):
    score = Decimal(str(score or 0))
    if score >= Decimal("0.75"):
        return "HIGH"
    if score >= Decimal("0.4"):
        return "MEDIUM"
    return "LOW"


def now_utc():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_dynamic_segment(segment):
    if not isinstance(segment, dict):
        return None

    segment_id = segment.get("segmentId")
    road_name = segment.get("roadName")
    geometry = segment.get("geometry") or {}
    coordinates = geometry.get("coordinates")

    if not isinstance(segment_id, str) or not segment_id.startswith("osm-way-"):
        return None
    if not isinstance(road_name, str) or not road_name.strip():
        return None
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        return None

    clean_coordinates = []
    for point in coordinates[:80]:
        if not isinstance(point, list) or len(point) < 2:
            continue
        longitude = number_or_none(point[0])
        latitude = number_or_none(point[1])
        if longitude is None or latitude is None:
            continue
        if latitude < -90 or latitude > 90 or longitude < -180 or longitude > 180:
            continue
        clean_coordinates.append([longitude, latitude])

    if len(clean_coordinates) < 2:
        return None

    now = now_utc()
    return {
        "segmentId": segment_id.strip(),
        "roadName": road_name.strip()[:160],
        "wardId": str(segment.get("wardId") or DEFAULT_DYNAMIC_WARD)[:80],
        "geometry": {"type": "LineString", "coordinates": clean_coordinates},
        "priorityScore": Decimal("0"),
        "priorityLevel": "LOW",
        "cleaningStatus": "UNASSESSED",
        "source": str(segment.get("source") or "openstreetmap")[:40],
        "osmWayId": str(segment.get("osmWayId") or segment_id.replace("osm-way-", ""))[:80],
        "createdAt": now,
        "updatedAt": now,
    }


def generate_download_url(item):
    photo_key = item.get("photoKey")
    if not photo_key:
        return None

    return s3.generate_presigned_url(
        ClientMethod="get_object",
        Params={"Bucket": photo_bucket, "Key": photo_key},
        ExpiresIn=upload_url_expires,
    )


def normalize_segment(item):
    if "priorityLevel" not in item:
        item["priorityLevel"] = priority_level(item.get("priorityScore", 0))
    return item


def fetch_json_url(url, timeout=4):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": OSM_USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as result:
        return json.loads(result.read().decode("utf-8"))


def osm_road_name(tags, osm_id):
    return (
        tags.get("name")
        or tags.get("ref")
        or tags.get("addr:street")
        or f"{tags.get('highway', 'Road')} {osm_id}"
    )


def normalize_osm_way(element, latitude, longitude):
    coordinates = []
    for point in element.get("geometry") or []:
        lat = number_or_none(point.get("lat"))
        lon = number_or_none(point.get("lon"))
        if lat is not None and lon is not None:
            coordinates.append([lon, lat])

    if len(coordinates) < 2:
        return None

    osm_id = str(element.get("id"))
    tags = element.get("tags") or {}
    distance = min(
        point_distance_meters(latitude, longitude, point[1], point[0])
        for point in coordinates
    )
    return {
        "segmentId": f"osm-way-{osm_id}",
        "roadName": osm_road_name(tags, osm_id),
        "wardId": DEFAULT_DYNAMIC_WARD,
        "osmWayId": osm_id,
        "source": "openstreetmap",
        "geometry": {"type": "LineString", "coordinates": coordinates[:80]},
        "distanceMeters": round(distance, 2),
    }


def reverse_road(latitude, longitude):
    query = urllib.parse.urlencode(
        {
            "format": "jsonv2",
            "lat": latitude,
            "lon": longitude,
            "zoom": 18,
            "addressdetails": 1,
        }
    )
    data = fetch_json_url(f"{NOMINATIM_ENDPOINT}?{query}")
    address = data.get("address") or {}
    road_name = (
        address.get("road")
        or address.get("pedestrian")
        or address.get("neighbourhood")
        or address.get("suburb")
        or data.get("name")
        or (data.get("display_name") or "Detected road").split(",")[0]
    )
    osm_id = str(data.get("osm_id") or f"{latitude:.5f}-{longitude:.5f}").replace(".", "")
    delta = Decimal("0.00022")
    lat = Decimal(str(latitude))
    lon = Decimal(str(longitude))
    return {
        "segmentId": f"osm-way-reverse-{osm_id}",
        "roadName": road_name,
        "wardId": DEFAULT_DYNAMIC_WARD,
        "osmWayId": osm_id,
        "source": "openstreetmap-reverse",
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [float(lon - delta), float(lat - delta)],
                [float(lon + delta), float(lat + delta)],
            ],
        },
        "distanceMeters": 0,
    }


def synthetic_road(latitude, longitude):
    lat = Decimal(str(latitude))
    lon = Decimal(str(longitude))
    delta = Decimal("0.00022")
    segment_id = f"osm-way-gps-{str(latitude).replace('.', '-')}-{str(longitude).replace('.', '-')}"
    return {
        "segmentId": segment_id[:90],
        "roadName": "GPS detected road",
        "wardId": DEFAULT_DYNAMIC_WARD,
        "osmWayId": segment_id[:80],
        "source": "gps-fallback",
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [float(lon - delta), float(lat - delta)],
                [float(lon + delta), float(lat + delta)],
            ],
        },
        "distanceMeters": 0,
    }


def nearby_roads(event):
    params = event.get("queryStringParameters") or {}
    try:
        latitude = float(params.get("lat"))
        longitude = float(params.get("lon"))
    except (TypeError, ValueError):
        return error(400, "INVALID_GPS", "lat and lon query parameters are required numbers")

    if latitude < -90 or latitude > 90 or longitude < -180 or longitude > 180:
        return error(400, "INVALID_GPS", "lat or lon is outside valid range")

    last_error = None
    for radius in ROAD_SEARCH_RADII_METERS:
        query = (
            f'[out:json][timeout:5];'
            f'way(around:{radius},{latitude},{longitude})["highway"]'
            f'["highway"!~"footway|path|cycleway|steps|pedestrian|track"];'
            f'out tags geom;'
        )
        for endpoint in OVERPASS_ENDPOINTS:
            try:
                data = fetch_json_url(f"{endpoint}?data={urllib.parse.quote(query)}")
                roads = {}
                for element in data.get("elements") or []:
                    road = normalize_osm_way(element, latitude, longitude)
                    if road:
                        roads[road["segmentId"]] = road
                items = sorted(roads.values(), key=lambda item: item["distanceMeters"])
                if items:
                    return response(200, {"source": "overpass", "radiusMeters": radius, "items": items[:12]})
            except Exception as exc:
                last_error = exc

    try:
        return response(200, {"source": "nominatim", "radiusMeters": 0, "items": [reverse_road(latitude, longitude)]})
    except Exception as exc:
        last_error = last_error or exc

    return response(
        200,
        {
            "source": "gps-fallback",
            "radiusMeters": 0,
            "items": [synthetic_road(latitude, longitude)],
            "warning": str(last_error) if last_error else "Road APIs returned no result",
        },
    )


def list_segments(event):
    ward_id = (event.get("queryStringParameters") or {}).get("ward")
    items, next_cursor = query_by_ward(segments, ward_id, event) if ward_id else scan_page(segments, event)
    items = [normalize_segment(item) for item in items]
    items.sort(key=lambda item: item.get("priorityScore", Decimal("0")), reverse=True)

    return response(
        200,
        {
            "wardId": ward_id,
            "items": items,
            "nextCursor": next_cursor,
        },
    )


def create_inspection(event):
    body = parse_body(event)
    if body is None:
        return error(400, "INVALID_JSON", "Request body must be valid JSON")

    segment_id = body.get("segmentId")
    file_type = body.get("fileType")
    latitude = body.get("latitude")
    longitude = body.get("longitude")
    dust_rating = body.get("dustRating")
    dynamic_segment = normalize_dynamic_segment(body.get("dynamicSegment"))

    if not isinstance(segment_id, str) or not segment_id.strip():
        return error(400, "INVALID_SEGMENT_ID", "segmentId is required")

    segment_id = segment_id.strip()
    segment = segments.get_item(Key={"segmentId": segment_id}).get("Item")
    if not segment:
        if not dynamic_segment or dynamic_segment.get("segmentId") != segment_id:
            return error(404, "SEGMENT_NOT_FOUND", "Segment not found")
        try:
            segments.put_item(
                Item=to_dynamo(dynamic_segment),
                ConditionExpression="attribute_not_exists(segmentId)",
            )
            segment = dynamic_segment
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            segment = segments.get_item(Key={"segmentId": segment_id}).get("Item")

    if file_type not in ALLOWED_FILE_TYPES:
        return error(
            400,
            "INVALID_FILE_TYPE",
            "fileType must be image/jpeg, image/png or image/webp",
        )

    if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
        return error(400, "INVALID_GPS", "latitude and longitude are required numbers")

    if latitude < -90 or latitude > 90 or longitude < -180 or longitude > 180:
        return error(400, "INVALID_GPS", "latitude or longitude is outside valid range")

    if not isinstance(dust_rating, int) or dust_rating < 0 or dust_rating > 3:
        return error(400, "INVALID_DUST_RATING", "dustRating must be an integer from 0 to 3")

    inspection_id = str(uuid.uuid4())
    created_at = now_utc()
    photo_key = f"inspections/{inspection_id}/photo.{ALLOWED_FILE_TYPES[file_type]}"

    item = {
        "inspectionId": inspection_id,
        "segmentId": segment_id,
        "photoKey": photo_key,
        "status": "PENDING",
        "createdAt": created_at,
        "inspectedAt": created_at,
        "latitude": Decimal(str(latitude)),
        "longitude": Decimal(str(longitude)),
        "inspectorDustRating": dust_rating,
        "fileType": file_type,
    }

    inspections.put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(inspectionId)",
    )

    upload_url = s3.generate_presigned_url(
        ClientMethod="put_object",
        Params={
            "Bucket": photo_bucket,
            "Key": photo_key,
            "ContentType": file_type,
        },
        ExpiresIn=upload_url_expires,
    )

    return response(
        201,
        {
            "inspectionId": inspection_id,
            "status": "PENDING",
            "upload": {
                "url": upload_url,
                "method": "PUT",
                "contentType": file_type,
                "expiresIn": upload_url_expires,
            },
        },
    )


def get_inspection(inspection_id):
    item = inspections.get_item(Key={"inspectionId": inspection_id}).get("Item")
    if not item:
        return error(404, "INSPECTION_NOT_FOUND", "Inspection not found")

    payload = {
        "inspectionId": item["inspectionId"],
        "segmentId": item.get("segmentId"),
        "status": item.get("status"),
        "inspectorDustRating": item.get("inspectorDustRating"),
        "aiAnalysis": item.get("aiAnalysis"),
        "imageUrl": generate_download_url(item) if item.get("status") == "COMPLETED" else None,
        "inspectedAt": item.get("inspectedAt") or item.get("createdAt"),
        "latitude": item.get("latitude"),
        "longitude": item.get("longitude"),
        "workflowResult": item.get("workflowResult"),
        "failureReason": item.get("failureReason"),
        "weather": item.get("weather"),
        "cadence": item.get("cadence"),
        "priorityScore": item.get("priorityScore"),
        "priorityLevel": item.get("priorityLevel"),
        "rejectionCode": item.get("rejectionCode"),
    }
    return response(200, payload)


def get_worklist(event):
    ward_id = (event.get("queryStringParameters") or {}).get("ward")
    items, next_cursor = query_by_ward(segments, ward_id, event) if ward_id else scan_page(segments, event)

    worklist = []
    for item in items:
        if item.get("cleaningStatus", "NEEDS_CLEANING") == "CLEAN":
            continue

        normalized = normalize_segment(item)
        worklist.append(
            {
                "segmentId": normalized.get("segmentId"),
                "roadName": normalized.get("roadName"),
                "wardId": normalized.get("wardId"),
                "priorityScore": normalized.get("priorityScore", Decimal("0")),
                "priorityLevel": normalized.get("priorityLevel"),
                "dustRating": normalized.get("dustRating"),
                "lastCleanedAt": normalized.get("lastCleanedAt"),
                "geometry": normalized.get("geometry"),
            }
        )

    worklist.sort(key=lambda item: item.get("priorityScore", Decimal("0")), reverse=True)
    return response(200, {"wardId": ward_id, "items": worklist, "nextCursor": next_cursor})


def record_cleaning(event, segment_id):
    body = parse_body(event)
    if body is None:
        return error(400, "INVALID_JSON", "Request body must be valid JSON")

    method = body.get("method", "MANUAL")
    if method not in VALID_CLEANING_METHODS:
        return error(400, "INVALID_CLEANING_METHOD", "method must be MANUAL or MECHANICAL")

    cleaned_at = body.get("cleanedAt") or now_utc()
    event_id = str(uuid.uuid4())

    segments.update_item(
        Key={"segmentId": segment_id},
        UpdateExpression=(
            "SET cleaningStatus = :status, lastCleanedAt = :time, "
            "priorityScore = :score, priorityLevel = :level"
        ),
        ExpressionAttributeValues={
            ":status": "CLEAN",
            ":time": cleaned_at,
            ":score": Decimal("0"),
            ":level": "LOW",
        },
        ConditionExpression="attribute_exists(segmentId)",
    )

    event_item = {
        "eventId": event_id,
        "cleaningEventId": event_id,
        "segmentId": segment_id,
        "cleanedAt": cleaned_at,
        "squadId": str(body.get("squadId", "")),
        "method": method,
        "remarks": str(body.get("remarks", body.get("notes", ""))),
    }
    cleaning_events.put_item(Item=event_item)

    return response(
        201,
        {
            "cleaningEventId": event_id,
            "segmentId": segment_id,
            "status": "RECORDED",
        },
    )


def lambda_handler(event, context):
    http = event.get("requestContext", {}).get("http", {})
    method = http.get("method", "UNKNOWN")
    path = event.get("rawPath", "/")
    params = event.get("pathParameters") or {}

    try:
        if method == "OPTIONS":
            return response(204, {})

        if method == "GET" and path == "/v1/roads/nearby":
            denied = require_group(event, INSPECTOR_GROUPS)
            if denied:
                return denied
            return nearby_roads(event)

        if method == "GET" and path == "/v1/segments":
            denied = require_group(event, INSPECTOR_GROUPS)
            if denied:
                return denied
            return list_segments(event)

        if method == "GET" and path.startswith("/v1/segments/") and params.get("id"):
            denied = require_group(event, INSPECTOR_GROUPS)
            if denied:
                return denied
            item = segments.get_item(Key={"segmentId": params["id"]}).get("Item")
            if not item:
                return error(404, "SEGMENT_NOT_FOUND", "Segment not found")
            return response(200, normalize_segment(item))

        if method == "POST" and path == "/v1/inspections":
            denied = require_group(event, INSPECTOR_GROUPS)
            if denied:
                return denied
            return create_inspection(event)

        if method == "GET" and path.startswith("/v1/inspections/") and params.get("id"):
            denied = require_group(event, INSPECTOR_GROUPS)
            if denied:
                return denied
            return get_inspection(params["id"])

        if method == "GET" and path == "/v1/worklist":
            denied = require_group(event, SUPERVISOR_GROUPS)
            if denied:
                return denied
            return get_worklist(event)

        if (
            method == "POST"
            and path.startswith("/v1/segments/")
            and path.endswith("/cleaned")
            and params.get("id")
        ):
            denied = require_group(event, SUPERVISOR_GROUPS)
            if denied:
                return denied
            return record_cleaning(event, params["id"])

        return error(404, "ROUTE_NOT_FOUND", "Route not found")

    except ClientError as client_error:
        error_code = client_error.response.get("Error", {}).get("Code", "Unknown")

        if error_code == "ConditionalCheckFailedException":
            return error(404, "SEGMENT_NOT_FOUND", "Segment not found")

        print(f"AWS client error: {error_code}")
        return error(500, "AWS_CLIENT_ERROR", "AWS operation failed")

    except ValueError as value_error:
        return error(400, "INVALID_CURSOR", str(value_error))

    except Exception as unhandled:
        print(f"Unhandled API error: {unhandled}")
        return error(500, "INTERNAL_ERROR", "Internal server error")
