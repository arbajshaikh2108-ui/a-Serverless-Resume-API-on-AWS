"""Resume API handler: serves resume sections stored in DynamoDB."""
import json
import logging
import os
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

logger = logging.getLogger()
logger.setLevel(logging.INFO)

table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])

# API Gateway resource path -> DynamoDB partition key value (insertion order = output order)
ROUTES = {
    "/resume/personal": "personal",
    "/resume/experience": "experience",
    "/resume/education": "education",
    "/resume/skills": "skills",
}
SINGLE_ITEM_SECTIONS = {"personal"}
NEWEST_FIRST_SECTIONS = {"experience", "education"}  # sort keys start with the start date
KEY_ATTRIBUTES = ("section", "sk")


def _json_default(value):
    """DynamoDB returns numbers as Decimal, which json cannot serialise."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    raise TypeError(f"Cannot serialise {type(value).__name__}")


def response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=_json_default),
    }


def fetch_section(section):
    """Return one resume section: a dict for single-item sections, otherwise a list."""
    query = {
        "KeyConditionExpression": Key("section").eq(section),
        "ScanIndexForward": section not in NEWEST_FIRST_SECTIONS,
    }
    items = []
    while True:
        page = table.query(**query)
        items.extend(page["Items"])
        if "LastEvaluatedKey" not in page:
            break
        query["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    items = [{k: v for k, v in item.items() if k not in KEY_ATTRIBUTES} for item in items]
    if section in SINGLE_ITEM_SECTIONS:
        return items[0] if items else None
    return items


def handler(event, context):
    route = event.get("resource")
    try:
        if route == "/resume":
            resume = {section: fetch_section(section) for section in ROUTES.values()}
            if not any(resume.values()):
                return response(404, {"message": "Resume data not found"})
            return response(200, resume)

        section = ROUTES.get(route)
        if section is None:
            return response(404, {"message": "Route not found"})

        data = fetch_section(section)
        if not data:
            return response(404, {"message": f"No {section} data found"})
        return response(200, data)
    except Exception:  # log details, but never leak them to the caller
        logger.exception("Failed to serve %s", route)
        return response(500, {"message": "Internal server error"})
