import hashlib
import base64
import json
import math
import os
import random
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")
bedrock = boto3.client("bedrock-runtime")

inspections = dynamodb.Table(os.environ["INSPECTIONS_TABLE"])
segments = dynamodb.Table(os.environ["SEGMENTS_TABLE"])
image_hashes = dynamodb.Table(os.environ["IMAGE_HASHES_TABLE"])
photo_bucket = os.environ["PHOTO_BUCKET"]
step_name = os.environ.get("STEP_NAME", "unknown")
bedrock_model_id = os.environ.get("BEDROCK_MODEL_ID", "apac.amazon.nova-lite-v1:0")

MAX_PHOTO_BYTES = 8 * 1024 * 1024
GPS_TOLERANCE_METERS = 1200
BEDROCK_MAX_IMAGE_BYTES = 3_750_000


def now_utc():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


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


def inspection_id_from_event(event):
    validation = event.get("validation") or {}
    if validation.get("inspectionId"):
        return validation["inspectionId"], validation.get("photoKey")

    detail = event.get("detail") or {}
    encoded_key = ((detail.get("object") or {}).get("key")) or ""
    photo_key = urllib.parse.unquote_plus(encoded_key)
    parts = photo_key.split("/")
    if len(parts) >= 3 and parts[0] == "inspections":
        return parts[1], photo_key

    return None, photo_key


def get_inspection(inspection_id):
    return inspections.get_item(Key={"inspectionId": inspection_id}).get("Item")


def get_segment(segment_id):
    return segments.get_item(Key={"segmentId": segment_id}).get("Item")


def reject_inspection(inspection_id, code, message):
    inspections.update_item(
        Key={"inspectionId": inspection_id},
        UpdateExpression=(
            "SET #status = :status, rejectedAt = :now, "
            "failureReason = :reason, rejectionCode = :code"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "REJECTED",
            ":now": now_utc(),
            ":reason": message,
            ":code": code,
        },
    )
    return {
        "step": step_name,
        "accepted": False,
        "inspectionId": inspection_id,
        "status": "REJECTED",
        "code": code,
        "message": message,
    }


def fail_inspection(event):
    inspection_id, _photo_key = inspection_id_from_event(event)
    if inspection_id:
        inspections.update_item(
            Key={"inspectionId": inspection_id},
            UpdateExpression="SET #status = :status, failedAt = :now, failureReason = :reason",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":status": "FAILED",
                ":now": now_utc(),
                ":reason": "Workflow task failed after retries. Check Step Functions execution history and Lambda logs.",
            },
        )

    return {
        "step": step_name,
        "inspectionId": inspection_id,
        "status": "FAILED",
    }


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


def min_distance_to_geometry(latitude, longitude, geometry):
    coordinates = (geometry or {}).get("coordinates") or []
    distances = [
        point_distance_meters(latitude, longitude, point[1], point[0])
        for point in coordinates
        if isinstance(point, list) and len(point) >= 2
    ]
    return min(distances) if distances else None


def reserve_image_hash(image_hash, inspection_id):
    try:
        image_hashes.put_item(
            Item={
                "imageHash": image_hash,
                "inspectionId": inspection_id,
                "createdAt": now_utc(),
            },
            ConditionExpression="attribute_not_exists(imageHash)",
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def parse_json_text(text):
    text = text.strip().strip("`")
    if text.lower().startswith("json\n"):
        text = text[5:]
    return json.loads(text)


def is_bedrock_throttle(exc):
    if not isinstance(exc, ClientError):
        return False
    error = exc.response.get("Error", {})
    code = error.get("Code", "")
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status == 429 or code in {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceQuotaExceededException",
    }


def invoke_bedrock_with_backoff(body):
    last_error = None
    for attempt in range(3):
        try:
            return bedrock.invoke_model(
                modelId=bedrock_model_id,
                body=json.dumps(body),
                contentType="application/json",
                accept="application/json",
            )
        except ClientError as exc:
            last_error = exc
            if attempt == 2 or not is_bedrock_throttle(exc):
                raise
            delay = min(2**attempt, 8) + random.uniform(0, 0.5)
            time.sleep(delay)
    raise last_error


def validate_input(event):
    inspection_id, photo_key = inspection_id_from_event(event)
    if not inspection_id or not photo_key:
        raise ValueError("Could not derive inspection ID and photo key from event")

    inspection = get_inspection(inspection_id)
    if not inspection:
        raise ValueError(f"Inspection {inspection_id} not found")

    if inspection.get("status") in {"COMPLETED", "REJECTED"}:
        return {
            "step": step_name,
            "accepted": inspection.get("status") == "COMPLETED",
            "inspectionId": inspection_id,
            "photoKey": photo_key,
            "status": inspection.get("status"),
        }

    if inspection.get("photoKey") != photo_key:
        return reject_inspection(
            inspection_id,
            "PHOTO_KEY_MISMATCH",
            "Uploaded object key does not match the inspection record",
        )

    head = s3.head_object(Bucket=photo_bucket, Key=photo_key)
    size = int(head.get("ContentLength", 0))
    actual_type = (head.get("ContentType") or "").split(";")[0]
    expected_type = inspection.get("fileType")

    if size <= 0 or size > MAX_PHOTO_BYTES:
        return reject_inspection(
            inspection_id,
            "INVALID_PHOTO_SIZE",
            "Photo must be greater than 0 bytes and no larger than 8 MB",
        )

    if actual_type != expected_type:
        return reject_inspection(
            inspection_id,
            "INVALID_PHOTO_TYPE",
            f"Uploaded photo type {actual_type} does not match {expected_type}",
        )

    body = s3.get_object(Bucket=photo_bucket, Key=photo_key)["Body"].read()
    image_hash = hashlib.sha256(body).hexdigest()
    if not reserve_image_hash(image_hash, inspection_id):
        return reject_inspection(
            inspection_id,
            "DUPLICATE_PHOTO",
            "This exact photo has already been submitted",
        )

    segment = get_segment(inspection.get("segmentId"))
    if not segment:
        return reject_inspection(inspection_id, "SEGMENT_NOT_FOUND", "Road segment not found")

    distance = min_distance_to_geometry(
        inspection.get("latitude"),
        inspection.get("longitude"),
        segment.get("geometry"),
    )
    if distance is not None and distance > GPS_TOLERANCE_METERS:
        return reject_inspection(
            inspection_id,
            "INVALID_GPS",
            "Inspection location is too far from the selected road",
        )

    inspections.update_item(
        Key={"inspectionId": inspection_id},
        UpdateExpression=(
            "SET #status = :status, processingStartedAt = :now, imageHash = :hash, "
            "objectSizeBytes = :size, actualContentType = :actual, gpsDistanceMeters = :distance"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "PROCESSING",
            ":now": now_utc(),
            ":hash": image_hash,
            ":size": size,
            ":actual": actual_type,
            ":distance": Decimal(str(round(distance or 0, 2))),
        },
    )

    return {
        "step": step_name,
        "accepted": True,
        "inspectionId": inspection_id,
        "photoKey": photo_key,
        "segmentId": inspection.get("segmentId"),
        "latitude": decimal_default(inspection.get("latitude")),
        "longitude": decimal_default(inspection.get("longitude")),
        "inspectorDustRating": int(inspection.get("inspectorDustRating", 0)),
        "objectSizeBytes": size,
        "actualContentType": actual_type,
        "imageHash": image_hash,
        "gpsDistanceMeters": round(distance or 0, 2),
    }


def analyse_image(event):
    validation = event.get("validation") or {}
    rating = int(validation.get("inspectorDustRating", 0))
    photo_key = validation.get("photoKey")
    fallback = {
        "step": step_name,
        "inspectionId": validation.get("inspectionId"),
        "dustRating": rating,
        "debrisDetected": rating >= 2,
        "confidence": float(min(Decimal("0.62") + (Decimal(str(rating)) * Decimal("0.08")), Decimal("0.86"))),
        "method": "inspector_rating_fallback",
        "notes": "Bedrock was unavailable, so MVP used inspector rating as authoritative.",
    }

    if not photo_key or int(validation.get("objectSizeBytes", 0)) > BEDROCK_MAX_IMAGE_BYTES:
        fallback["notes"] = "Image missing or larger than MVP Bedrock inline-image limit."
        return fallback

    image_bytes = s3.get_object(Bucket=photo_bucket, Key=photo_key)["Body"].read()
    media_type = validation.get("actualContentType") or "image/jpeg"

    try:
        prompt = (
            "You are helping a municipal road-cleaning MVP rank road dust photos. "
            "Inspect the image and return only valid JSON with keys: "
            "dustRating integer 0-3, debrisDetected boolean, confidence number 0-1, notes string. "
            "0 means clean, 1 light dust, 2 medium dust, 3 heavy dust. "
            "If uncertain, keep the inspector rating as the dustRating. "
            f"The inspector rating is {rating}."
        )
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "image": {
                                "format": media_type.split("/")[-1],
                                "source": {"bytes": base64.b64encode(image_bytes).decode("ascii")},
                            }
                        },
                        {"text": prompt},
                    ],
                }
            ],
            "inferenceConfig": {
                "max_new_tokens": 220,
                "temperature": 0.1,
                "top_p": 0.9,
            },
        }
        response = invoke_bedrock_with_backoff(body)
        payload = json.loads(response["body"].read().decode("utf-8"))
        text = ""
        for item in (payload.get("output") or {}).get("message", {}).get("content", []):
            text += item.get("text", "")
        parsed = json.loads(text.strip().strip("`").replace("json\n", "", 1))

        bedrock_rating = int(parsed.get("dustRating", rating))
        bedrock_rating = max(0, min(3, bedrock_rating))
        return {
            "step": step_name,
            "inspectionId": validation.get("inspectionId"),
            "dustRating": bedrock_rating,
            "debrisDetected": bool(parsed.get("debrisDetected", bedrock_rating >= 2)),
            "confidence": float(parsed.get("confidence", 0.7)),
            "method": f"bedrock:{bedrock_model_id}",
            "notes": str(parsed.get("notes", ""))[:500],
        }
    except Exception as exc:
        fallback["bedrockError"] = str(exc)[:500]
        return fallback


def fetch_weather(event):
    validation = event.get("validation") or {}
    latitude = validation.get("latitude")
    longitude = validation.get("longitude")
    fallback = {
        "step": step_name,
        "inspectionId": validation.get("inspectionId"),
        "available": False,
        "rainLastHourMm": 0,
        "temperatureC": None,
        "windKph": None,
    }

    if latitude is None or longitude is None:
        return fallback

    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={latitude}&longitude={longitude}"
        "&current=temperature_2m,precipitation,wind_speed_10m"
        "&timezone=UTC"
    )
    try:
        with urllib.request.urlopen(url, timeout=4) as response:
            payload = json.loads(response.read().decode("utf-8"))
        current = payload.get("current") or {}
        return {
            "step": step_name,
            "inspectionId": validation.get("inspectionId"),
            "available": True,
            "rainLastHourMm": current.get("precipitation") or 0,
            "temperatureC": current.get("temperature_2m"),
            "windKph": current.get("wind_speed_10m"),
            "source": "open-meteo",
        }
    except Exception as exc:
        fallback["error"] = str(exc)
        return fallback


def parallel_result(event, step):
    for result in event.get("parallel_results") or []:
        if isinstance(result, dict) and result.get("step") == step:
            return result
    return {}


def update_cadence(event):
    validation = event.get("validation") or {}
    segment = get_segment(validation.get("segmentId")) or {}
    rating = int(validation.get("inspectorDustRating", 0))
    current_days = int(segment.get("cleaningCadenceDays", 5))
    adjusted = max(1, min(10, current_days - 1 if rating >= 3 else current_days + 1 if rating == 0 else current_days))

    return {
        "step": step_name,
        "inspectionId": validation.get("inspectionId"),
        "segmentId": validation.get("segmentId"),
        "previousCadenceDays": current_days,
        "recommendedCadenceDays": adjusted,
    }


def score_segment(event):
    validation = event.get("validation") or {}
    analysis = parallel_result(event, "analyse_image")
    weather = parallel_result(event, "fetch_weather")
    cadence = event.get("cadence") or {}

    dust_rating = Decimal(str(analysis.get("dustRating", validation.get("inspectorDustRating", 0))))
    dust_component = dust_rating / Decimal("3")
    rain_penalty = Decimal("0.12") if Decimal(str(weather.get("rainLastHourMm", 0))) >= Decimal("1") else Decimal("0")
    wind_boost = Decimal("0.08") if Decimal(str(weather.get("windKph") or 0)) >= Decimal("18") else Decimal("0")
    cadence_days = Decimal(str(cadence.get("recommendedCadenceDays", 5)))
    cadence_component = max(Decimal("0"), Decimal("1") - (cadence_days / Decimal("10")))

    score = (dust_component * Decimal("0.72")) + (cadence_component * Decimal("0.2")) + wind_boost - rain_penalty
    score = max(Decimal("0"), min(Decimal("1"), score)).quantize(Decimal("0.01"))

    return {
        "step": step_name,
        "inspectionId": validation.get("inspectionId"),
        "segmentId": validation.get("segmentId"),
        "priorityScore": float(score),
        "priorityLevel": priority_level(score),
        "dustRating": int(dust_rating),
        "components": {
            "dust": float(dust_component),
            "rainPenalty": float(rain_penalty),
            "windBoost": float(wind_boost),
            "cadence": float(cadence_component),
        },
    }


def priority_level(score):
    score = Decimal(str(score))
    if score >= Decimal("0.75"):
        return "HIGH"
    if score >= Decimal("0.4"):
        return "MEDIUM"
    return "LOW"


def publish_work_list(event):
    validation = event.get("validation") or {}
    analysis = parallel_result(event, "analyse_image")
    weather = parallel_result(event, "fetch_weather")
    cadence = event.get("cadence") or {}
    score = event.get("segment_score") or {}
    inspection_id = validation.get("inspectionId")
    segment_id = validation.get("segmentId")
    now = now_utc()
    priority_score = Decimal(str(score.get("priorityScore", 0)))
    dust_rating = int(score.get("dustRating", validation.get("inspectorDustRating", 0)))

    if segment_id:
        segments.update_item(
            Key={"segmentId": segment_id},
            UpdateExpression=(
                "SET priorityScore = :score, priorityLevel = :level, dustRating = :dust, "
                "cleaningStatus = :status, latestInspectionId = :inspection, "
                "cleaningCadenceDays = :cadence, updatedAt = :now"
            ),
            ExpressionAttributeValues={
                ":score": priority_score,
                ":level": score.get("priorityLevel", priority_level(priority_score)),
                ":dust": dust_rating,
                ":status": "NEEDS_CLEANING" if priority_score > 0 else "CLEAN",
                ":inspection": inspection_id,
                ":cadence": int(cadence.get("recommendedCadenceDays", 5)),
                ":now": now,
            },
        )

    inspections.update_item(
        Key={"inspectionId": inspection_id},
        UpdateExpression=(
            "SET #status = :status, completedAt = :now, aiAnalysis = :analysis, "
            "weather = :weather, cadence = :cadence, priorityScore = :score, "
            "priorityLevel = :level, workflowResult = :result"
        ),
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":status": "COMPLETED",
            ":now": now,
            ":analysis": to_dynamo(analysis),
            ":weather": to_dynamo(weather),
            ":cadence": to_dynamo(cadence),
            ":score": priority_score,
            ":level": score.get("priorityLevel", priority_level(priority_score)),
            ":result": "MVP processing completed with validation, weather, scoring and worklist update.",
        },
    )

    return {
        "step": step_name,
        "inspectionId": inspection_id,
        "segmentId": segment_id,
        "status": "COMPLETED",
        "priorityScore": float(priority_score),
        "priorityLevel": score.get("priorityLevel", priority_level(priority_score)),
    }


def lambda_handler(event, context):
    handlers = {
        "validate_input": validate_input,
        "analyse_image": analyse_image,
        "fetch_weather": fetch_weather,
        "update_cadence": update_cadence,
        "score_segment": score_segment,
        "publish_work_list": publish_work_list,
        "mark_failed": fail_inspection,
    }
    handler = handlers.get(step_name)
    if not handler:
        raise ValueError(f"Unsupported workflow step: {step_name}")
    return handler(event)
