# Serverless Resume API on AWS

**Author:** Arbaj Akbar Shaikh, Roll No. 94

A serverless REST API that serves resume data. Built with Amazon API Gateway, AWS Lambda (Python 3.12),
Amazon DynamoDB and AWS SAM. Access requires an API key, and a usage plan throttles requests.

## Architecture

```
 client ──(x-api-key)──> API Gateway ──> Lambda (src/api) ──> DynamoDB (ResumeTable)
                          │  usage plan:                           ▲
                          │  rate / burst / daily quota            │ loaded at deploy time
                                                                   │
 resume.json ──(bundled in)──> Lambda (src/seeder, custom resource)┘
```

* **`src/seeder/resume.json`** is the single source of truth for the resume content.
* The **seeder Lambda** reads that JSON file and syncs it into DynamoDB during deployment (a CloudFormation custom resource).
* The **API Lambda** reads from DynamoDB and returns JSON.

## Endpoints

All requests are `GET` and need the header `x-api-key: <key>`.

| Path | Returns |
|---|---|
| `/resume` | Everything: personal, experience, education, skills |
| `/resume/personal` | Personal information (object) |
| `/resume/experience` | Work experience, newest first (list) |
| `/resume/education` | Education, newest first (list) |
| `/resume/skills` | Skills grouped by category (list) |

Responses: `200` JSON, `404` no data or unknown route, `500` generic error, `403` missing or invalid API key, `429` throttled or quota exceeded
(the last two are returned by API Gateway itself).

## DynamoDB design

| Attribute | Role | Example |
|---|---|---|
| `section` | Partition key | `experience` |
| `sk` | Sort key | `2024-01#sample-company-a` |

* Each section is one partition, so one `Query` returns a whole section.
* Experience and education sort keys start with the start date, so a reverse-order query returns the newest entry first without extra sorting code.
* The table uses on-demand billing, encryption at rest and point-in-time recovery.

## Security and throttling

* **API key required** on every method (`ApiKeyRequired: true`).
* **Usage plan** attached to the stage: 5 requests/second, burst 10, 1000 requests/day (parameters in the template).
* **Least privilege IAM:** the API function has read-only access to this table; the seeder has CRUD on this table only.
* Errors never expose internals (a generic 500 is returned, details go to CloudWatch Logs).
* An API key identifies a client and limits usage, but it is not strong authentication. For private data use IAM, Cognito or a Lambda authorizer.

## Prerequisites

AWS account and credentials configured, [AWS CLI](https://aws.amazon.com/cli/), [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), Python 3.12.

## 1. Edit your data

Replace the sample values (marked `SAMPLE`) in `src/seeder/resume.json`.
Keep the structure: `personal` (object), and `experience`, `education`, `skills` (lists).
`experience` items need `company` and `startDate` (`YYYY-MM`); `education` items need `institution` and `startYear`; `skills` items need `category`.

## 2. Test locally (no AWS needed)

```bash
python -m unittest discover tests -v
```

## 3. Build and deploy

```bash
sam validate
sam build
sam deploy --guided      # stack name e.g. resume-api, accept the defaults, allow IAM role creation
```

## 4. Call the API

```bash
STACK=resume-api
URL=$(aws cloudformation describe-stacks --stack-name $STACK \
  --query "Stacks[0].Outputs[?OutputKey=='ResumeUrl'].OutputValue" --output text)
KEY_ID=$(aws cloudformation describe-stacks --stack-name $STACK \
  --query "Stacks[0].Outputs[?OutputKey=='ApiKeyId'].OutputValue" --output text)
KEY=$(aws apigateway get-api-key --api-key $KEY_ID --include-value --query value --output text)

curl -s -H "x-api-key: $KEY" "$URL"                 | python -m json.tool
curl -s -H "x-api-key: $KEY" "$URL/personal"        | python -m json.tool
curl -s -H "x-api-key: $KEY" "$URL/experience"      | python -m json.tool
curl -s -H "x-api-key: $KEY" "$URL/education"       | python -m json.tool
curl -s -H "x-api-key: $KEY" "$URL/skills"          | python -m json.tool
```

**Check the security controls**

```bash
curl -i "$URL"                                      # no key      -> 403 Forbidden
curl -i -H "x-api-key: wrong" "$URL"                # bad key     -> 403 Forbidden
for i in $(seq 1 40); do curl -s -o /dev/null -w "%{http_code} " -H "x-api-key: $KEY" "$URL"; done
# a burst beyond the usage plan returns some 429 (Too Many Requests)
```

## 5. Update the resume later

Edit `resume.json`, then redeploy with a new data version so the seeder runs again:

```bash
sam build && sam deploy --parameter-overrides ResumeDataVersion=2
```

## 6. Clean up

```bash
sam delete --stack-name resume-api
```

## Project structure

```
resume-api/
├── template.yaml              # SAM template: table, API, functions, API key, usage plan, custom resource
├── README.md
├── src/
│   ├── api/app.py             # API Lambda (reads DynamoDB)
│   └── seeder/
│       ├── app.py             # custom resource Lambda (reads resume.json, writes DynamoDB)
│       └── resume.json        # resume data (edit this)
└── tests/test_functions.py    # offline unit tests
```

## Design decisions

* **One API function, one route table** instead of five near-identical functions: less duplication and fewer cold starts.
* **Seeding at deploy time** keeps the JSON file as the editable source while DynamoDB serves reads, and removes manual `put-item` steps.
* **arm64 and 128 MB** keep cost low for a read-only API.
* The seeder syncs by upserting first and deleting stale items afterwards, so the API never serves an empty table during an update.
