
data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

data "archive_file" "placeholder" {
  type        = "zip"
  source_file = "${path.module}/../../../../backend/workflow.py"
  output_path = "${path.module}/placeholder.zip"
}

resource "aws_iam_role" "step_functions" {
  name = "${var.name_prefix}-sfn-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = {
        Service = "states.amazonaws.com"
      }
      Action = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role" "lambda" {
  name = "${var.name_prefix}-workflow-lambda-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = {
        Service = "lambda.amazonaws.com"
      }
      Action = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "lambda_logs" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

locals {
  workflow_steps = toset([
    "validate_input",
    "analyse_image",
    "fetch_weather",
    "update_cadence",
    "score_segment",
    "publish_work_list",
    "mark_failed"
  ])

  transient_lambda_errors = [
    "Lambda.ServiceException",
    "Lambda.AWSLambdaException",
    "Lambda.SdkClientException",
    "Lambda.TooManyRequestsException"
  ]

  task_error_handling = {
    Retry = [{
      ErrorEquals     = local.transient_lambda_errors
      IntervalSeconds = 2
      MaxAttempts     = 3
      BackoffRate     = 2
    }]

    Catch = [{
      ErrorEquals = ["States.ALL"]
      ResultPath  = "$.workflow_error"
      Next        = "MarkWorkflowFailed"
    }]
  }
}

resource "aws_lambda_function" "placeholder" {
  for_each = local.workflow_steps

  function_name = "${var.name_prefix}-${replace(each.key, "_", "-")}"
  role          = aws_iam_role.lambda.arn
  handler       = "workflow.lambda_handler"
  runtime       = "python3.12"
  timeout       = 20
  memory_size   = 256

  filename         = data.archive_file.placeholder.output_path
  source_code_hash = data.archive_file.placeholder.output_base64sha256

  environment {
    variables = {
      STEP_NAME          = each.key
      INSPECTIONS_TABLE  = var.inspections_table_name
      SEGMENTS_TABLE     = var.segments_table_name
      IMAGE_HASHES_TABLE = var.image_hashes_table_name
      PHOTO_BUCKET       = var.photo_bucket_name
      BEDROCK_MODEL_ID   = var.bedrock_model_id
    }
  }

  depends_on = [
    aws_iam_role_policy_attachment.lambda_logs,
    aws_iam_role_policy.lambda_dynamodb_access
  ]
}

resource "aws_iam_role_policy" "lambda_dynamodb_access" {
  name = "${var.name_prefix}-workflow-dynamodb-access"
  role = aws_iam_role.lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:Scan"
        ]
        Resource = [
          "arn:aws:dynamodb:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:table/${var.inspections_table_name}",
          "arn:aws:dynamodb:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:table/${var.segments_table_name}",
          "arn:aws:dynamodb:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:table/${var.image_hashes_table_name}"
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "s3:GetObject"
        ]
        Resource = "arn:aws:s3:::${var.photo_bucket_name}/inspections/*"
      },
      {
        Effect = "Allow"
        Action = [
          "bedrock:InvokeModel"
        ]
        Resource = "*"
      }
    ])
  })
}

resource "aws_iam_role_policy" "step_functions_invoke_lambdas" {
  name = "${var.name_prefix}-sfn-invoke-lambdas"
  role = aws_iam_role.step_functions.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["lambda:InvokeFunction"]
      Resource = [
        for fn in values(aws_lambda_function.placeholder) : fn.arn
      ]
    }]
  })
}

resource "aws_sfn_state_machine" "photo_processing" {
  name     = "${var.name_prefix}-photo-processing"
  role_arn = aws_iam_role.step_functions.arn

  definition = jsonencode({
    Comment = "DustTrack photo processing workflow"
    StartAt = "ValidateInput"

    States = {
      ValidateInput = merge({
        Type       = "Task"
        Resource   = aws_lambda_function.placeholder["validate_input"].arn
        ResultPath = "$.validation"
        Next       = "InspectionAccepted"
      }, local.task_error_handling)

      InspectionAccepted = {
        Type = "Choice"

        Choices = [{
          Variable      = "$.validation.accepted"
          BooleanEquals = false
          Next          = "InspectionRejected"
        }]

        Default = "AnalyseImageAndFetchWeather"
      }

      InspectionRejected = {
        Type = "Succeed"
      }

      AnalyseImageAndFetchWeather = merge({
        Type = "Parallel"

        Branches = [
          {
            StartAt = "AnalyseImage"
            States = {
              AnalyseImage = {
                Type       = "Task"
                Resource   = aws_lambda_function.placeholder["analyse_image"].arn
                ResultPath = "$"

                Retry = [{
                  ErrorEquals     = local.transient_lambda_errors
                  IntervalSeconds = 2
                  MaxAttempts     = 3
                  BackoffRate     = 2
                }]

                Catch = [{
                  ErrorEquals = ["States.ALL"]
                  ResultPath  = "$.branch_error"
                  Next        = "ImageBranchFailed"
                }]

                Next = "ImageBranchSucceeded"
              }

              ImageBranchSucceeded = {
                Type = "Pass"
                End  = true
              }

              ImageBranchFailed = {
                Type  = "Fail"
                Error = "ImageAnalysisFailed"
                Cause = "The image analysis branch failed."
              }
            }
          },
          {
            StartAt = "FetchWeather"
            States = {
              FetchWeather = {
                Type       = "Task"
                Resource   = aws_lambda_function.placeholder["fetch_weather"].arn
                ResultPath = "$"

                Retry = [{
                  ErrorEquals     = local.transient_lambda_errors
                  IntervalSeconds = 2
                  MaxAttempts     = 3
                  BackoffRate     = 2
                }]

                Catch = [{
                  ErrorEquals = ["States.ALL"]
                  ResultPath  = "$.branch_error"
                  Next        = "WeatherBranchFailed"
                }]

                Next = "WeatherBranchSucceeded"
              }

              WeatherBranchSucceeded = {
                Type = "Pass"
                End  = true
              }

              WeatherBranchFailed = {
                Type  = "Fail"
                Error = "WeatherFetchFailed"
                Cause = "The weather fetch branch failed."
              }
            }
          }
        ]

        ResultPath = "$.parallel_results"
        Next       = "UpdateCadence"
      }, local.task_error_handling)

      UpdateCadence = merge({
        Type       = "Task"
        Resource   = aws_lambda_function.placeholder["update_cadence"].arn
        ResultPath = "$.cadence"
        Next       = "ScoreSegment"
      }, local.task_error_handling)

      ScoreSegment = merge({
        Type       = "Task"
        Resource   = aws_lambda_function.placeholder["score_segment"].arn
        ResultPath = "$.segment_score"
        Next       = "PublishWorkList"
      }, local.task_error_handling)

      PublishWorkList = merge({
        Type       = "Task"
        Resource   = aws_lambda_function.placeholder["publish_work_list"].arn
        ResultPath = "$.work_list"
        End        = true
      }, local.task_error_handling)

      MarkWorkflowFailed = {
        Type       = "Task"
        Resource   = aws_lambda_function.placeholder["mark_failed"].arn
        ResultPath = "$.failure_record"
        Next       = "WorkflowFailed"
      }

      WorkflowFailed = {
        Type  = "Fail"
        Error = "DustTrackWorkflowFailed"
        Cause = "A workflow task failed after retries"
      }
    }
  })

  depends_on = [
    aws_iam_role_policy.step_functions_invoke_lambdas
  ]
}
