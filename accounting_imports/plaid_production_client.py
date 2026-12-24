"""Production API transport, separately gated from Sandbox.

No public route invokes this module yet. Enabling it does not establish an Item.
"""
import json
import os
import re
from decimal import Decimal
from urllib.parse import urlsplit
from urllib.request import Request,build_opener
from urllib.error import HTTPError,URLError
from cryptography.fernet import Fernet,InvalidToken
from .plaid_client import PlaidError,NoRedirect

ALLOWED={"/link/token/create","/item/public_token/exchange","/item/get","/accounts/get","/transactions/sync"}

def credentials():
    if os.environ.get("PLAID_PRODUCTION_ENABLED")!="yes":
        raise PlaidError("Production access is disabled.")
    client=os.environ.get("PLAID_CLIENT_ID","").strip()
    secret=os.environ.get("PLAID_PRODUCTION_SECRET","").strip()
    key=os.environ.get("PLAID_PRODUCTION_ENCRYPTION_KEY","").strip()
    redirect=os.environ.get("PLAID_PRODUCTION_REDIRECT_URI","").strip()
    if not all((client,secret,key,redirect)):
        raise PlaidError("Production configuration is incomplete.")
    if secret==os.environ.get("PLAID_SANDBOX_SECRET","").strip():
        raise PlaidError("Production and Sandbox secrets must differ.")
    if key==os.environ.get("PLAID_TOKEN_ENCRYPTION_KEY","").strip():
        raise PlaidError("Use a separate Production encryption key.")
    try:
        u=urlsplit(redirect)
        if u.scheme!="https" or not u.hostname or u.username or u.password or u.fragment or u.query or "*" in redirect:
            raise ValueError()
        if u.hostname in ("localhost","127.0.0.1","::1") or not u.path.startswith("/"):
            raise ValueError()
        cipher=Fernet(key.encode("ascii"))
    except (ValueError,UnicodeError):
        raise PlaidError("Production requires a valid encryption key and HTTPS callback.") from None
    return client,secret,cipher,redirect

def configured():
    try:credentials()
    except PlaidError:return False
    return True

def encrypt(token):
    if not isinstance(token,str) or not token.startswith("access-production-"):
        raise PlaidError("Expected a Production access token.")
    return credentials()[2].encrypt(token.encode()).decode("ascii")

def decrypt(token):
    try:value=credentials()[2].decrypt(token.encode("ascii")).decode()
    except (InvalidToken,ValueError,UnicodeError):
        raise PlaidError("Production token could not be decrypted.") from None
    if not value.startswith("access-production-"):raise PlaidError("Unexpected token environment.")
    return value

def call(path,**payload):
    if path not in ALLOWED:raise PlaidError("Unsupported Production endpoint.")
    for name,prefix in (("access_token","access-production-"),("public_token","public-production-")):
        if name in payload and not str(payload[name]).startswith(prefix):
            raise PlaidError("Token belongs to the wrong environment.")
    client,secret,_,_=credentials()
    body=json.dumps({**payload,"client_id":client,"secret":secret}).encode()
    req=Request("https://production.plaid.com"+path,data=body,headers={"Content-Type":"application/json","Plaid-Version":"2020-09-14"},method="POST")
    try:
        with build_opener(NoRedirect()).open(req,timeout=25) as response:
            raw=response.read(8_000_001)
            if len(raw)>8_000_000:raise PlaidError("Response exceeds supported size.")
            data=json.loads(raw,parse_float=Decimal)
    except HTTPError as exc:
        try:code=json.loads(exc.read(100000)).get("error_code","API_ERROR")
        except (ValueError,OSError,AttributeError):code="API_ERROR"
        if not isinstance(code,str) or not re.fullmatch(r"[A-Z0-9_]{1,80}",code):code="API_ERROR"
        raise PlaidError(code) from None
    except (URLError,OSError,ValueError):
        raise PlaidError("Production request failed.") from None
    if not isinstance(data,dict):raise PlaidError("Invalid response.")
    return data

def create_link(user_id,access_token=None):
    redirect=credentials()[3]
    payload=dict(client_name="P. Forbes Books",language="en",country_codes=["US"],user={"client_user_id":str(user_id)},redirect_uri=redirect)
    if access_token:payload["access_token"]=access_token
    else:payload.update(products=["transactions"],transactions={"days_requested":90})
    return call("/link/token/create",**payload)["link_token"]
