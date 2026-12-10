> **Archived.** This was the root README of the serverless AWS hackathon MVP (Lambda, Step Functions, DynamoDB, S3, Cognito). It was moved here unchanged when the Phase 1 containerised rebuild became the main application. The infrastructure it describes still lives in `infra/terraform`, `backend/` and `frontend/`.


# DustTrack

DustTrack helps inspectors upload road dust observations and helps supervisors see which road segments need cleaning first.

This repo currently contains the AWS infrastructure, API contract, backend handlers, workflow processor, and integration handoff notes for the hackathon MVP.
It also includes a static frontend demo at `frontend/abc.html` and the API Lambda source at `backend/abc.py`.
The repo now also includes a Next.js frontend source under `frontend/app`.

## Current Dev Environment

```text
AWS region: ap-south-1
API base URL: https://4e7bzdbb6g.execute-api.ap-south-1.amazonaws.com
Cognito user pool ID: ap-south-1_e7NPcfGE0
Cognito app client ID: 5ppg0e92dkbp6bbblsos3g312f
Photo bucket: dusttrack-dev-photos-parth-2026
Inspections table: dusttrack-dev-inspections
Segments table: dusttrack-dev-segments
Cleaning events table: dusttrack-dev-cleaning-events
Image hashes table: dusttrack-dev-image-hashes
Step Functions: dusttrack-dev-photo-processing
Hosted frontend: http://dusttrack-dev-frontend-parth-2026.s3-website.ap-south-1.amazonaws.com
```

All application routes require:

```text
Authorization: Bearer <Cognito IdToken>
Content-Type: application/json
```

Inspector routes require a Cognito group of `inspectors`, `supervisors`, or `admins`.
Supervisor routes require `supervisors` or `admins`.

## Routes

```text
GET  /v1/segments
GET  /v1/segments/{id}
GET  /v1/worklist
POST /v1/inspections
GET  /v1/inspections/{id}
POST /v1/segments/{id}/cleaned
```

## Photo Upload Flow

The frontend does not send image bytes to the API.

1. Call `POST /v1/inspections`.
2. API creates a `PENDING` inspection.
3. API returns a presigned S3 upload URL.
4. Frontend uploads the image with `PUT`.
5. S3 triggers EventBridge.
6. EventBridge starts Step Functions.
7. MVP workflow marks the inspection `PROCESSING`, then `COMPLETED`.

Example request:

```json
{
  "segmentId": "SEG-001",
  "latitude": 28.61,
  "longitude": 77.2,
  "dustRating": 2,
  "fileType": "image/jpeg"
}
```

Example response:

```json
{
  "inspectionId": "...",
  "status": "PENDING",
  "upload": {
    "url": "presigned-s3-put-url",
    "method": "PUT",
    "contentType": "image/jpeg",
    "expiresIn": 900
  }
}
```

Then upload:

```ts
await fetch(upload.url, {
  method: upload.method,
  headers: { "Content-Type": upload.contentType },
  body: selectedImageFile
});
```

## For Yavar

Use these frontend env values:

```text
NEXT_PUBLIC_AWS_REGION=ap-south-1
NEXT_PUBLIC_API_BASE_URL=https://4e7bzdbb6g.execute-api.ap-south-1.amazonaws.com
NEXT_PUBLIC_COGNITO_USER_POOL_ID=ap-south-1_e7NPcfGE0
NEXT_PUBLIC_COGNITO_APP_CLIENT_ID=5ppg0e92dkbp6bbblsos3g312f
NEXT_PUBLIC_FRONTEND_URL=http://dusttrack-dev-frontend-parth-2026.s3-website.ap-south-1.amazonaws.com
```

Useful test data:

```text
segmentId: SEG-001
```

Important frontend behavior:

- Use the Cognito IdToken in `Authorization`.
- Upload photos directly to the returned S3 URL.
- Poll `GET /v1/inspections/{id}` until status is final.
- Treat `PENDING` and `PROCESSING` as not done yet.

## For Abdul

Current API Lambda:

```text
dusttrack-dev-api
```

Current workflow Lambda names:

```text
dusttrack-dev-validate-input
dusttrack-dev-analyse-image
dusttrack-dev-fetch-weather
dusttrack-dev-update-cadence
dusttrack-dev-score-segment
dusttrack-dev-publish-work-list
```

Current workflow is a working MVP processor. It validates the uploaded S3 object, checks actual type/size, hashes the image for exact duplicate rejection, checks GPS proximity to the selected road geometry, fetches current Open-Meteo weather when available, calculates a transparent priority score and updates the segment worklist. Bedrock image analysis is wired through `BEDROCK_MODEL_ID`; if Bedrock is throttled or unavailable, the MVP records the Bedrock error and uses the inspector rating as the authoritative fallback signal in `aiAnalysis`.

Duplicate prevention is backed by `dusttrack-dev-image-hashes`, which reserves each SHA-256 image hash with a conditional write. Image inference uses Bedrock only; no Gemini API key is required for the active MVP workflow.

Expected S3 object key format:

```text
inspections/{inspectionId}/photo.{jpg|png|webp}
```

Seeded demo segments:

```text
SEG-001 DTU Main Gate Road
SEG-002 Library Approach
SEG-003 Workshop Lane
```

## Verified

Parth verified the MVP pipeline end to end:

```text
API create inspection -> presigned upload -> S3 object -> EventBridge -> Step Functions -> DynamoDB COMPLETED
```

Latest test inspection:

```text
8f5f2b3a-b90d-45a9-b0e9-db0791e751cf
```

Terraform drift check:

```text
No changes. Infrastructure matches configuration.
```

## Still To Do

- Confirm final frontend origin and CORS.
- Rerun one photo inspection after Bedrock quota/access is available to confirm `bedrock:<model-id>`.
- Run `npm install` and `npm run build` for the Next.js app once npm registry access is available in the shell.
- Keep real passwords, JWTs, AWS keys, and test credentials out of git.

## More Detail

- API contract: `docs/api-contract.md`
- Infra handoff: `docs/integration/infrastructure_handoff.md`
- Frontend env example: `frontend/.env.example`
- Static frontend demo: `http://localhost:3000/abc.html` when served from `frontend/`
- Hosted frontend demo: `http://dusttrack-dev-frontend-parth-2026.s3-website.ap-south-1.amazonaws.com`
- Next.js frontend source: `frontend/app`
- Terraform root: `infra/terraform`
