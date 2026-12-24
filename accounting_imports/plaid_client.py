"""Minimal server-side Plaid Sandbox transport; no production URL is available."""
import json
import os
import re
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from cryptography.fernet import Fernet, InvalidToken

class PlaidError(Exception):
    pass

def credentials():
    if os.environ.get("PLAID_ENV","sandbox")!="sandbox":
        raise PlaidError("Release 3A permits Sandbox only.")
    client=os.environ.get("PLAID_CLIENT_ID","").strip()
    secret=os.environ.get("PLAID_SANDBOX_SECRET","").strip()
    key=os.environ.get("PLAID_TOKEN_ENCRYPTION_KEY","").strip()
    if not all((client,secret,key)):
        raise PlaidError("Configure Sandbox credentials and a token encryption key in .env.")
    try: cipher=Fernet(key.encode("ascii"))
    except (ValueError,UnicodeError):raise PlaidError("Invalid token encryption key.") from None
    return client,secret,cipher

def configured():
    try:credentials()
    except PlaidError:return False
    return True

def encrypt(token):
    if not isinstance(token,str) or not token.startswith("access-sandbox-"):
        raise PlaidError("Expected a Sandbox access token.")
    return credentials()[2].encrypt(token.encode()).decode("ascii")

def decrypt(token):
    try: value=credentials()[2].decrypt(token.encode("ascii")).decode()
    except (InvalidToken,ValueError,UnicodeError):raise PlaidError("Saved token cannot be decrypted. Check the encryption key.") from None
    if not value.startswith("access-sandbox-"):raise PlaidError("Not a Sandbox token.")
    return value

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

ALLOWED={"/link/token/create","/item/public_token/exchange","/accounts/get","/transactions/sync","/sandbox/public_token/create","/item/remove"}

def call(path,**payload):
    if path not in ALLOWED:raise PlaidError("Unsupported Sandbox request.")
    if "access_token" in payload and not str(payload["access_token"]).startswith("access-sandbox-"):
        raise PlaidError("Only Sandbox access tokens are accepted.")
    if "public_token" in payload and not str(payload["public_token"]).startswith("public-sandbox-"):
        raise PlaidError("Only Sandbox public tokens are accepted.")
    client,secret,_=credentials()
    body=json.dumps({**payload,"client_id":client,"secret":secret}).encode()
    request=Request("https://sandbox.plaid.com"+path,data=body,headers={"Content-Type":"application/json","Plaid-Version":"2020-09-14"},method="POST")
    try:
        with build_opener(NoRedirect()).open(request,timeout=25) as response:
            raw=response.read(8_000_001)
            if len(raw)>8_000_000:raise PlaidError("Sandbox response exceeds the supported size.")
            data=json.loads(raw,parse_float=__import__("decimal").Decimal)
    except HTTPError as exc:
        try: code=json.loads(exc.read(100000)).get("error_code","API_ERROR")
        except (ValueError,OSError,AttributeError):code="API_ERROR"
        if not isinstance(code,str) or not re.fullmatch(r"[A-Z0-9_]{1,80}",code):code="API_ERROR"
        raise PlaidError(code) from None
    except (URLError,OSError,ValueError):
        raise PlaidError("Sandbox request failed; no accounting records changed.") from None
    if not isinstance(data,dict):raise PlaidError("Invalid Sandbox response.")
    return data

def create_link(user_id):
    return call("/link/token/create",client_name="P. Forbes Books Sandbox",language="en",country_codes=["US"],user={"client_user_id":str(user_id)},products=["transactions"],transactions={"days_requested":90})["link_token"]


def create_update_link(user_id,access_token):
    """Reauthorize the existing Sandbox Item without exchanging a new token."""
    return call("/link/token/create",client_name="P. Forbes Books Sandbox",language="en",country_codes=["US"],user={"client_user_id":str(user_id)},access_token=access_token)["link_token"]
