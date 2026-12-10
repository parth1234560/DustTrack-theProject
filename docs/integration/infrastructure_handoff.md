# DustTrack — Infrastructure Handoff

**Environment:** dev
**AWS Region:** `ap-south-1`
**Purpose:** Shared infrastructure and integration contract for backend and frontend development.

## 1. Existing Infrastructure

| Resource                     | Identifier                                                |
| ---------------------------- | --------------------------------------------------------- |
| Photo bucket                 | `dusttrack-dev-photos-parth-2026`                         |
| Inspections table            | `dusttrack-dev-inspections`                               |
| Segments table               | `dusttrack-dev-segments`                                  |
| Cleaning events table        | `dusttrack-dev-cleaning-events`                           |
| Image hashes table           | `dusttrack-dev-image-hashes`                              |
| API Lambda                   | `dusttrack-dev-api`                                       |
| Step Functions state machine | `dusttrack-dev-photo-processing`                          |
| API base URL                 | `https://4e7bzdbb6g.execute-api.ap-south-1.amazonaws.com` |
| Hosted frontend              | `https://main.d2tb3ol8v641qt.amplifyapp.com`                  |
| Legacy S3 frontend           | `http://dusttrack-dev-frontend-parth-2026.s3-website.ap-south-1.amazonaws.com` |
| Cognito user pool ID         | `ap-south-1_e7NPcfGE0`                                    |
| Cognito app client ID        | `5ppg0e92dkbp6bbblsos3g312f`                              |

## 2. Current API Routes

All configured application routes use Cognito JWT authorization.
Inspector routes require `inspectors`, `supervisors` or `admins`; supervisor worklist and cleaning routes require `supervisors` or `admins`.

* `GET /v1/segments` — list road segments.
* `GET /v1/segments/{id}` — retrieve a segment.
* `POST /v1/segments/{id}/cleaned` — mark a segment as cleaned and record a cleaning event.
* `GET /v1/worklist` — retrieve segments requiring cleaning.
* `POST /v1/inspections` — create an inspection.
* `GET /v1/inspections/{id}` — retrieve an inspection.

## 3. Abdul — Backend Integration

Current API Lambda source for the MVP is `backend/abc.py`. Terraform packages this file into `dusttrack-dev-api`.

Please update this document or the linked GitHub issue with:

* Actual workflow Lambda function names.
* Environment variable **names** required by each handler.
* Expected S3 object key and input event structure.
* Step Functions input/output contract.
* Validation, AI/weather/scoring integration status.
* The logic that updates inspection status to `COMPLETED` or an appropriate failure state.
* How segment priority and cleaning events are updated.
* Any IAM permissions required by the handlers.

**Current known behavior:** Creating an inspection stores a `PENDING` record and returns a presigned S3 `PUT` upload URL. Uploading to that object key triggers EventBridge and Step Functions. The current workflow validates S3 object size/type, reserves the photo SHA-256 hash in `dusttrack-dev-image-hashes` for concurrency-safe duplicate rejection, checks GPS distance from the selected segment geometry, fetches Open-Meteo weather when available, calculates an MVP priority score, updates the inspection to `COMPLETED` or `REJECTED`, and updates the segment worklist. Image inference uses Bedrock only through `BEDROCK_MODEL_ID`; inspector rating remains the final no-provider fallback.

## 4. Yavar — Frontend Integration

* API base URL: `https://4e7bzdbb6g.execute-api.ap-south-1.amazonaws.com`
* Region: `ap-south-1`
* Cognito user pool ID: `ap-south-1_e7NPcfGE0`
* Cognito app client ID: `5ppg0e92dkbp6bbblsos3g312f`
* JWT authorization: `Authorization: Bearer <IdToken>`
* Routes: see Section 2.
* Frontend origins allowed by API Gateway and S3 CORS: `http://localhost:3000`, `http://dusttrack-dev-frontend-parth-2026.s3-website.ap-south-1.amazonaws.com`, and `https://main.d2tb3ol8v641qt.amplifyapp.com`.
* Hosted Amplify frontend origin: `https://main.d2tb3ol8v641qt.amplifyapp.com`.
* Judge/demo access: the hosted React build includes a one-click judge login button backed by a Cognito demo user in both `inspectors` and `supervisors` groups. Rotate or remove this account after judging.
* Upload method: call `POST /v1/inspections`, then upload the selected image bytes with HTTP `PUT` to `response.upload.url` using the exact `response.upload.contentType`.

Frontend environment variable names are documented in `frontend/.env.example`. Use placeholders only; never commit real credentials or tokens.

Static legacy MVP frontend demo: `frontend/abc.html`. Serve it from `http://localhost:3000/abc.html` or use the hosted S3 website URL.

React/Next.js frontend source: `frontend/app`. Build from `frontend/` with `npm.cmd run build`; the exported static app is deployed to AWS Amplify Hosting.

The hosted React frontend supports Cognito email/password login, judge demo login, direct S3 upload, inspection polling, Leaflet/OpenStreetMap worklist map, segment details and supervisor mark-cleaned action.

## 5. Upload and Processing Contract — To Be Confirmed

The intended flow is:

1. Frontend authenticates with Cognito.
2. Frontend selects a road segment and obtains GPS coordinates with user permission.
3. Frontend requests permission to upload a photo.
4. Photo is uploaded to the private S3 bucket.
5. An inspection record is created with status `PENDING`.
6. Step Functions processes the photo.
7. Validation and scoring results are stored.
8. Inspection status and segment priority are updated.
9. Supervisor reviews the ranked worklist.
10. Cleaning completion creates a record in the cleaning events table.

This full flow has been demonstrated end to end against the live dev stack.

## 6. Verification Checklist

* [x] Cognito JWT authentication works.
* [x] Segment listing works.
* [x] Inspection creation works.
* [x] Inspection retrieval works.
* [x] Marking a segment as cleaned works.
* [x] Cleaned segment disappears from the worklist.
* [x] Presigned upload flow implemented and tested.
* [x] S3 upload triggers the MVP workflow.
* [x] Real workflow handlers integrated.
* [x] Inspection reaches a final status.
* [x] MVP segment priority updates from processing results.
* [x] Frontend-to-dashboard API paths verified.
* [x] Monitoring and failure handling configured.
* [x] Role-based backend authorization implemented.
* [x] DynamoDB pagination cursors implemented for segment and worklist pages.
* [x] Concurrency-safe duplicate hash reservation implemented.
* [x] Hosted Amplify frontend origin added to API and S3 CORS.
* [x] React/Next.js production build verified.
* [x] Amplify deployment verified.
* [x] Judge demo login smoke-tested against Cognito and API.

Latest MVP upload test: inspection `8f5f2b3a-b90d-45a9-b0e9-db0791e751cf` uploaded object `inspections/8f5f2b3a-b90d-45a9-b0e9-db0791e751cf/photo.jpg`; Step Functions execution succeeded; DynamoDB inspection status became `COMPLETED`, priority score became `0.58`, and the segment stayed on the supervisor worklist as `MEDIUM`.

Supervisor loop test: `GET /v1/worklist` returned three queued segments, `POST /v1/segments/SEG-002/cleaned` created cleaning event `2c65c60a-a61b-4aea-aa64-d25492dbd306`, and `SEG-002` disappeared from the worklist.

Latest hosted frontend test: Amplify job `4` succeeded for app `d2tb3ol8v641qt`; `https://main.d2tb3ol8v641qt.amplifyapp.com` returned HTTP `200`; the judge demo account authenticated with Cognito and received HTTP `200` from both `GET /v1/segments?limit=2` and `GET /v1/worklist?limit=2`.

Known external blockers: Bedrock live inference needs model access/quota for `BEDROCK_MODEL_ID`. Throttling/HTTP 429 is retried with exponential backoff inside the image-analysis Lambda; permission or zero-quota failures still fall back to the inspector rating.

## 7. CI/CD

GitHub Actions workflow `.github/workflows/terraform.yml` runs `terraform fmt`, `terraform init -backend=false` and `terraform validate` on Terraform changes. The plan job uses GitHub OIDC when repository variable `AWS_ROLE_ARN` is configured.

## 8. Security

Never commit passwords, JWTs, AWS credentials, private keys, or secret values. Keep actual secrets in approved secret storage and share only the identifiers and configuration names teammates need.
