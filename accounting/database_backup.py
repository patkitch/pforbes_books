"""Dedicated accounting database backup, verified before private object upload."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from django.conf import settings
from django.db import connection
from django.utils import timezone

PREFIX="accounting-backups/"
DATABASE="pforbes_accounting_rehearsal"
BUCKET="pforbesbooks-reports"
REGION="nyc3"
MAX_BYTES=500*1024*1024
KEY_PATTERN=re.compile(r"accounting-backups/pforbes_accounting_rehearsal-\d{8}T\d{6}Z-[a-f0-9]{12}\.backup")

class BackupError(Exception):
    pass

def storage():
    if os.environ.get("ACCOUNTING_BACKUP_ENABLED")!="yes":
        raise BackupError("Database backups are not enabled.")
    if os.environ.get("DO_SPACES_BUCKET")!=BUCKET or os.environ.get("DO_SPACES_REGION")!=REGION:
        raise BackupError("Dedicated backup bucket configuration is required.")
    key=os.environ.get("DO_SPACES_KEY","")
    secret=os.environ.get("DO_SPACES_SECRET","")
    if not key or not secret:raise BackupError("Backup storage credentials are missing.")
    import boto3
    from botocore.config import Config
    return boto3.client("s3",region_name=REGION,endpoint_url=f"https://{REGION}.digitaloceanspaces.com",
        aws_access_key_id=key,aws_secret_access_key=secret,config=Config(signature_version="s3v4",connect_timeout=10,read_timeout=30,retries={"max_attempts":2}))

def database_env():
    db=connection.settings_dict
    if db["ENGINE"]!="django.db.backends.postgresql" or db["NAME"]!=DATABASE or db["USER"]!=DATABASE or not db.get("HOST") or db["HOST"] in ("localhost","127.0.0.1","::1"):
        raise BackupError("Only the dedicated hosted accounting database can be backed up.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user")
        if tuple(cursor.fetchone())!=(DATABASE,DATABASE):
            raise BackupError("Database identity verification failed.")
    env={k:v for k,v in os.environ.items() if k in ("PATH","HOME","LANG","LC_ALL","SYSTEMROOT","WINDIR","TMP","TEMP","TMPDIR","LD_LIBRARY_PATH")}
    env.update(PGHOST=str(db["HOST"]),PGPORT=str(db.get("PORT") or 5432),PGDATABASE=DATABASE,PGUSER=DATABASE,
        PGPASSWORD=str(db["PASSWORD"]),PGSSLMODE="require",PGCONNECT_TIMEOUT="10")
    return env

def run_tool(args,env,timeout=180):
    try:
        subprocess.run(args,env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=timeout)
    except (OSError,subprocess.SubprocessError) as exc:
        raise BackupError("PostgreSQL archive creation or verification failed.") from exc

def digest(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
    return h.hexdigest()

def valid_key(key):
    return isinstance(key,str) and KEY_PATTERN.fullmatch(key) is not None

def create_backup(actor, *, daily=False, retention=False):
    # Advisory lock is shared by all web workers and scheduled jobs.
    database_env()
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s)',[731920061])
        acquired=cursor.fetchone()[0]
    if not acquired: raise BackupError('Another backup is currently running.')
    try:
        if retention and not daily:
            raise BackupError("Retention is restricted to scheduled backups.")
        if daily:
            from .backup_retention import LOCAL
            today=timezone.now().astimezone(LOCAL).date()
            for row in list_backups():
                if row['verified'] and row['kind']=='scheduled' and row['created'].astimezone(LOCAL).date()==today:
                    return None
        key = _create_backup(actor, kind="scheduled" if daily else "manual")
        if retention:
            apply_retention(key)
        return key
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_unlock(%s)',[731920061])


def _create_backup(actor, *, kind="manual"):
    from datetime import timezone as utc
    client=storage()
    env=database_env()
    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        raise BackupError("PostgreSQL backup tools are unavailable.")
    key=PREFIX+DATABASE+"-"+timezone.now().astimezone(utc.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid.uuid4().hex[:12]+".backup"
    with tempfile.TemporaryDirectory(prefix="accounting-backup-") as tmp:
        archive=Path(tmp)/"ledger.backup"
        run_tool(["pg_dump","--format=custom","--no-owner","--no-privileges","--no-password","--file",str(archive)],env)
        size=archive.stat().st_size
        if not 0<size<=MAX_BYTES:raise BackupError("Archive exceeds configured size limit or is empty.")
        # Read the entire archive, not merely its table of contents.
        run_tool(["pg_restore","--file",os.devnull,str(archive)],env)
        checksum=digest(archive)
        client.upload_file(str(archive),BUCKET,key,ExtraArgs={"ACL":"private","ContentType":"application/octet-stream",
            "Metadata":{"sha256":checksum,"database":DATABASE,"actor":str(actor)[:120],"verification":"archive-read","kind":kind}})
        info=client.head_object(Bucket=BUCKET,Key=key)
        if info["ContentLength"]!=size or info.get("Metadata",{}).get("sha256")!=checksum:
            raise BackupError("Uploaded backup metadata does not match the archive.")
        # Verify the bytes actually stored remotely.
        remote=Path(tmp)/"remote.backup"
        client.download_file(BUCKET,key,str(remote))
        if remote.stat().st_size!=size or digest(remote)!=checksum:
            raise BackupError("Remote backup checksum verification failed.")
        # Verified marker is written only after read-back succeeds.
        client.put_object(Bucket=BUCKET,Key=key+".verified",Body=checksum.encode("ascii"),ACL="private",
            ContentType="text/plain")
    return key

def list_backups(*, limit=100):
    client=storage()
    result=[]
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=BUCKET,Prefix=PREFIX):
        for obj in page.get("Contents",[]):
            if valid_key(obj["Key"]):result.append(obj)
    rows=[]
    for obj in sorted(result,key=lambda x:x["LastModified"],reverse=True)[:limit]:
        key=obj["Key"]
        meta=client.head_object(Bucket=BUCKET,Key=key).get("Metadata",{})
        from botocore.exceptions import ClientError
        try:
            marker=client.get_object(Bucket=BUCKET,Key=key+".verified")["Body"]
            try:verified=marker.read(65).decode("ascii")==meta.get("sha256") and bool(re.fullmatch(r"[a-f0-9]{64}",meta.get("sha256","")))
            finally:marker.close()
        except ClientError as exc:
            if exc.response.get("Error",{}).get("Code") not in ("NoSuchKey","404","NotFound"):raise
            verified=False
        rows.append(dict(key=key,name=key.rsplit("/",1)[-1],size=obj["Size"],created=obj["LastModified"],verified=verified,actor=meta.get("actor",""),kind=meta.get("kind","unknown") if meta.get("database")==DATABASE else "unknown"))
    return rows

def apply_retention(new_key):
    """Called only under the backup lock after a new archive passes read-back."""
    import logging
    from .backup_retention import LOCAL, retention_plan
    logger = logging.getLogger(__name__)
    rows = list_backups(limit=None)
    if not any(r["key"] == new_key and r["verified"] and r["kind"] == "scheduled" for r in rows):
        raise BackupError("New scheduled backup is not verified; retention skipped.")
    candidates = [k for k in retention_plan(rows, timezone.now().astimezone(LOCAL).date()) if k != new_key]
    enabled = os.environ.get("ACCOUNTING_BACKUP_RETENTION_ENABLED") == "yes"
    logger.warning("Accounting retention %s: %s", "apply" if enabled else "preview", candidates)
    if not enabled:
        return
    client = storage()
    for key in candidates:
        if not valid_key(key):
            raise BackupError("Unexpected retention key; cleanup stopped.")
        # Recheck explicit ownership/classification immediately before deletion.
        meta = client.head_object(Bucket=BUCKET, Key=key).get("Metadata", {})
        if meta.get("database") != DATABASE or meta.get("kind") != "scheduled":
            raise BackupError("Retention classification changed; cleanup stopped.")
        client.delete_object(Bucket=BUCKET, Key=key)
        client.delete_object(Bucket=BUCKET, Key=key+".verified")
        logger.warning("Accounting scheduled backup expired: %s", key)
