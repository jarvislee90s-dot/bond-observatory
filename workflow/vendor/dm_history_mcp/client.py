import json
import time
import httpx
from .errors import DmError
from .signing import make_params

SEARCH_PATH = "/onshore-search-service/api/search/gathering/with-scored"


class DmApiClient:
    def __init__(self, session, timeout=30, transport=None):
        self.session = session
        if (
            not all(session.get(k) for k in ("device_id", "v"))
            or "qIntl" not in session
        ):
            raise DmError("SESSION_METADATA_MISSING")
        self.http = httpx.Client(
            base_url="https://rest.innodealing.com",
            timeout=timeout,
            transport=transport,
            cookies=session.get("cookies", {}),
            headers={
                "Accept": "application/json, text/plain, */*",
                "Referer": "https://web.innodealing.com/",
                "Origin": "https://web.innodealing.com",
            },
        )

    def close(self):
        self.http.close()

    def search(self, query, page_size=5):
        # ``page_size`` is passed through deliberately: the settings/import UI asks for up
        # to 200 hits, while the historical CLI keeps its original 5. The endpoint has no
        # pagination cursor, so callers must treat the returned count as a bounded page.
        return self.post(
            SEARCH_PATH,
            {"keyword": query, "pageSize": page_size, "searchScopes": [2, 3, 1, 8, 9]},
        )

    def post(self, path, body):
        if not path.startswith("/") or path.startswith("//"):
            raise DmError("INVALID_REQUEST")
        for attempt in range(3):
            try:
                params = make_params(
                    self.session["device_id"], self.session["v"], self.session["qIntl"]
                )
                content = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
                response = self.http.post(
                    path,
                    params=params,
                    content=content.encode("utf-8"),
                    headers={
                        "Content-Type": "application/json"
                        if path == SEARCH_PATH
                        else "text/plain"
                    },
                )
                if response.status_code in (401, 403):
                    raise DmError(
                        "AUTH_EXPIRED"
                        if response.status_code == 401
                        else "PERMISSION_DENIED"
                    )
                if response.status_code in (429, 500, 502, 503, 504):
                    if attempt < 2:
                        time.sleep(0.1 * (attempt + 1))
                        continue
                    raise DmError("API_UNAVAILABLE")
                if response.status_code != 200:
                    raise DmError("API_ERROR")
                try:
                    obj = response.json()
                except ValueError:
                    raise DmError("API_SCHEMA_ERROR") from None
                if not isinstance(obj, dict) or "code" not in obj:
                    raise DmError("API_SCHEMA_ERROR")
                if obj["code"] in (401, "401"):
                    raise DmError("AUTH_EXPIRED")
                if obj["code"] in (403, "403"):
                    raise DmError("PERMISSION_DENIED")
                if obj["code"] != 0:
                    raise DmError("API_ERROR")
                if not isinstance(obj.get("data"), dict):
                    raise DmError("API_SCHEMA_ERROR")
                return obj["data"]
            except httpx.RequestError:
                if attempt == 2:
                    raise DmError("API_UNAVAILABLE") from None
                time.sleep(0.1 * (attempt + 1))
