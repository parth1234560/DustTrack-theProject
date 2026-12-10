
resource "aws_dynamodb_table" "inspections" {
  name         = "${var.name_prefix}-inspections"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "inspectionId"

  attribute {
    name = "inspectionId"
    type = "S"
  }

  attribute {
    name = "segmentId"
    type = "S"
  }

  attribute {
    name = "createdAt"
    type = "S"
  }

  global_secondary_index {
    name            = "segment-createdAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "segmentId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "createdAt"
      key_type       = "RANGE"
    }
  }
}

resource "aws_dynamodb_table" "segments" {
  name         = "${var.name_prefix}-segments"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "segmentId"

  attribute {
    name = "segmentId"
    type = "S"
  }

  attribute {
    name = "wardId"
    type = "S"
  }

  attribute {
    name = "priorityScore"
    type = "N"
  }

  global_secondary_index {
    name            = "ward-priority-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "wardId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "priorityScore"
      key_type       = "RANGE"
    }
  }
}

resource "aws_dynamodb_table" "cleaning_events" {
  name         = "${var.name_prefix}-cleaning-events"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "eventId"

  attribute {
    name = "eventId"
    type = "S"
  }

  attribute {
    name = "segmentId"
    type = "S"
  }

  attribute {
    name = "cleanedAt"
    type = "S"
  }

  global_secondary_index {
    name            = "segment-cleanedAt-index"
    projection_type = "ALL"

    key_schema {
      attribute_name = "segmentId"
      key_type       = "HASH"
    }

    key_schema {
      attribute_name = "cleanedAt"
      key_type       = "RANGE"
    }
  }
}

resource "aws_dynamodb_table" "image_hashes" {
  name         = "${var.name_prefix}-image-hashes"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "imageHash"

  attribute {
    name = "imageHash"
    type = "S"
  }
}

resource "aws_dynamodb_table_item" "seed_segments" {
  for_each = {
    SEG-001 = {
      road_name             = "DTU Main Gate Road"
      ward_id               = "WARD-05"
      cleaning_cadence_days = 5
      priority_score        = 0.72
      priority_level        = "MEDIUM"
      dust_rating           = 2
      cleaning_status       = "NEEDS_CLEANING"
      coordinates = [
        [77.1169, 28.7501],
        [77.1188, 28.7510],
        [77.1204, 28.7518]
      ]
    }
    SEG-002 = {
      road_name             = "Library Approach"
      ward_id               = "WARD-05"
      cleaning_cadence_days = 4
      priority_score        = 0.38
      priority_level        = "LOW"
      dust_rating           = 1
      cleaning_status       = "NEEDS_CLEANING"
      coordinates = [
        [77.1148, 28.7488],
        [77.1161, 28.7495],
        [77.1176, 28.7500]
      ]
    }
    SEG-003 = {
      road_name             = "Workshop Lane"
      ward_id               = "WARD-06"
      cleaning_cadence_days = 3
      priority_score        = 0.86
      priority_level        = "HIGH"
      dust_rating           = 3
      cleaning_status       = "NEEDS_CLEANING"
      coordinates = [
        [77.1212, 28.7489],
        [77.1227, 28.7497],
        [77.1241, 28.7505]
      ]
    }
  }

  table_name = aws_dynamodb_table.segments.name
  hash_key   = aws_dynamodb_table.segments.hash_key

  item = jsonencode({
    segmentId = { S = each.key }
    roadName  = { S = each.value.road_name }
    wardId    = { S = each.value.ward_id }
    geometry = {
      M = {
        type = { S = "LineString" }
        coordinates = {
          L = [
            for point in each.value.coordinates : {
              L = [
                { N = tostring(point[0]) },
                { N = tostring(point[1]) }
              ]
            }
          ]
        }
      }
    }
    cleaningCadenceDays = { N = tostring(each.value.cleaning_cadence_days) }
    priorityScore       = { N = tostring(each.value.priority_score) }
    priorityLevel       = { S = each.value.priority_level }
    dustRating          = { N = tostring(each.value.dust_rating) }
    cleaningStatus      = { S = each.value.cleaning_status }
  })

  lifecycle {
    ignore_changes = [item]
  }
}
