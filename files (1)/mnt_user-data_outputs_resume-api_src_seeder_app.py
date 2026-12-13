"""CloudFormation custom resource: loads the bundled resume.json into DynamoDB.

resume.json is the single source of truth. On Create/Update the table is synced to it
(items are upserted and items no longer in the file are removed). On Delete nothing is
done, because the table is removed by the stack itself.
"""
import json
import logging
import os
import re
import urllib.request
from decimal import Decimal
from pathlib import Path

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
DATA_FILE = Path(__file__).with_name("resume.json")
PHYSICAL_ID = "resume-data-seed"


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def load_resume():
    # parse_float=Decimal because the DynamoDB resource API rejects Python floats
    with DATA_FILE.open(encoding="utf-8") as handle:
        return json.load(handle, parse_float=Decimal)


def build_items(resume):
    """Map resume.json onto DynamoDB items: partition key 'section', sort key 'sk'."""
    items = [{"section": "personal", "sk": "profile", **resume["personal"]}]
    items += [
        {"section": "experience", "sk": f"{job['startDate']}#{slug(job['company'])}", **job}
        for job in resume["experience"]
    ]
    items += [
        {"section": "education", "sk": f"{edu['startYear']}#{slug(edu['institution'])}", **edu}
        for edu in resume["education"]
    ]
    items += [{"section": "skills", "sk": skill["category"], **skill} for skill in resume["skills"]]
    return items


def existing_keys():
    kwargs = {"ProjectionExpression": "#s, sk", "ExpressionAttributeNames": {"#s": "section"}}  # 'section' is reserved
    keys = []
    while True:
        page = table.scan(**kwargs)
        keys.extend((item["section"], item["sk"]) for item in page["Items"])
        if "LastEvaluatedKey" not in page:
            return keys
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def sync_table(items):
    """Upsert every item, then delete stale ones, so readers never see an empty table."""
    stale = set(existing_keys()) - {(item["section"], item["sk"]) for item in items}
    with table.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=item)
        for section, sk in stale:
            batch.delete_item(Key={"section": section, "sk": sk})


def send_response(event, context, status, reason="", data=None):
    body = json.dumps(
        {
            "Status": status,
            "Reason": reason or f"See CloudWatch log stream {context.log_stream_name}",
            "PhysicalResourceId": event.get("PhysicalResourceId") or PHYSICAL_ID,
            "StackId": event["StackId"],
            "RequestId": event["RequestId"],
            "LogicalResourceId": event["LogicalResourceId"],
            "Data": data or {},
        }
    ).encode()
    request = urllib.request.Request(
        event["ResponseURL"], data=body, method="PUT", headers={"Content-Type": ""}
    )
    urllib.request.urlopen(request, timeout=10)  # noqa: S310 - URL is a CloudFormation pre-signed URL


def handler(event, context):
    logger.info("Request type: %s", event["RequestType"])
    try:
        item_count = 0
        if event["RequestType"] in ("Create", "Update"):
            items = build_items(load_resume())
            sync_table(items)
            item_count = len(items)
        send_response(event, context, "SUCCESS", data={"ItemCount": item_count})
    except Exception as exc:  # always answer CloudFormation, or the stack hangs for an hour
        logger.exception("Seeding failed")
        send_response(event, context, "FAILED", str(exc))
