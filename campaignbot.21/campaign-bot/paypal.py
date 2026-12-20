"""Sends creator payouts through the PayPal Payouts API.

Needs a PayPal Business account with Payouts enabled, plus a REST app's
Client ID and Secret (developer.paypal.com → Apps & Credentials).
PAYPAL_MODE=sandbox sends fake money for testing; switch to live when ready.
"""
import base64
import logging
import time

import aiohttp

log = logging.getLogger("paypal")

BASE_URLS = {
    "sandbox": "https://api-m.sandbox.paypal.com",
    "live": "https://api-m.paypal.com",
}


class PayPalError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status

    @property
    def definitely_not_sent(self) -> bool:
        """PayPal answered with a clear 'no' (4xx). A 5xx or a timeout might still have gone through."""
        return 400 <= self.status < 500


class PayPalClient:
    def __init__(self, session: aiohttp.ClientSession, client_id: str, secret: str, mode: str = "sandbox"):
        if mode not in BASE_URLS:
            raise ValueError("PAYPAL_MODE must be 'sandbox' or 'live'")
        self.session = session
        self.client_id = client_id
        self.secret = secret
        self.mode = mode
        self.base = BASE_URLS[mode]
        self._token = None
        self._token_expires = 0.0
        self.timeout = aiohttp.ClientTimeout(total=30)

    async def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        auth = base64.b64encode(f"{self.client_id}:{self.secret}".encode()).decode()
        async with self.session.post(
            f"{self.base}/v1/oauth2/token",
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {auth}", "Accept": "application/json"},
            timeout=self.timeout,
        ) as r:
            js = await r.json(content_type=None)
            if r.status != 200:
                raise PayPalError(f"PayPal login failed ({r.status}): {js.get('error_description') or js}", 400)
        self._token = js["access_token"]
        self._token_expires = time.time() + int(js.get("expires_in", 3000))
        return self._token

    async def _request(self, method: str, path: str, **kw) -> dict:
        token = await self._get_token()
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        async with self.session.request(method, f"{self.base}{path}", headers=headers, timeout=self.timeout, **kw) as r:
            js = await r.json(content_type=None)
            if r.status >= 300:
                details = js.get("message") or js.get("name") or js
                if js.get("details"):
                    details = f"{details}: " + "; ".join(d.get("issue", "") for d in js["details"])
                raise PayPalError(f"PayPal said no ({r.status}): {details}", r.status)
            return js

    async def send_payout(self, batch_id: str, items: list[dict], currency: str,
                          subject: str, message: str) -> dict:
        """items: [{"email", "amount", "note", "item_id"}]. Returns PayPal's batch_header."""
        body = {
            "sender_batch_header": {
                # PayPal refuses a second batch with the same ID, which also blocks accidental double payouts.
                "sender_batch_id": batch_id,
                "email_subject": subject,
                "email_message": message,
            },
            "items": [
                {
                    "recipient_type": "EMAIL",
                    "amount": {"value": f"{it['amount']:.2f}", "currency": currency},
                    "receiver": it["email"],
                    "note": it["note"][:4000],
                    "sender_item_id": it["item_id"],
                }
                for it in items
            ],
        }
        js = await self._request("POST", "/v1/payments/payouts", json=body)
        return js["batch_header"]

    async def batch_status(self, paypal_batch_id: str) -> dict:
        js = await self._request("GET", f"/v1/payments/payouts/{paypal_batch_id}")
        return js
