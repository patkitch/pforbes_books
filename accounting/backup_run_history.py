"""Private, bounded scheduled-run history, separate from backup retention."""
import json
import logging
import uuid
from django.utils import timezone
from .database_backup import storage, BUCKET

PREFIX = "accounting-backup-runs/"
logger = logging.getLogger(__name__)

def record_run(started, status, archive=""):
    # Never persist raw exceptions, credentials, or connection strings.
    if status not in ("verified", "skipped", "failed"):
        raise ValueError("Unknown backup run status")
    finished = timezone.now()
    event = dict(started=started.isoformat(), finished=finished.isoformat(),
                 status=status, archive=archive if status == "verified" else "")
    key = PREFIX + started.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex + ".json"
    try:
        storage().put_object(Bucket=BUCKET, Key=key,
            Body=json.dumps(event).encode("utf-8"), ACL="private",
            ContentType="application/json")
        return True
    except Exception:
        logger.error("Scheduled backup run history could not be saved; outcome=%s", status)
        return False

def list_runs(limit=30):
    client = storage()
    objects = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=PREFIX):
        objects.extend(obj for obj in page.get("Contents", [])
                       if obj["Key"].endswith(".json") and obj["Size"] <= 4096)
    rows = []
    for obj in sorted(objects, key=lambda o: o["LastModified"], reverse=True)[:limit]:
        body = client.get_object(Bucket=BUCKET, Key=obj["Key"])["Body"]
        try:
            event = json.loads(body.read(4097))
            if event.get("status") in ("verified", "skipped", "failed"):
                rows.append({k: event.get(k, "") for k in ("started", "finished", "status", "archive")})
        finally:
            body.close()
    return rows
