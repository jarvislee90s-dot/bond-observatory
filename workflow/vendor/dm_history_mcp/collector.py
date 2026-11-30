from datetime import date, datetime
from time import sleep
from .errors import DmError
from .dates import parse_trade_time

PATH = "/onshore-bond-price/api/mix/trade/com/detail/paging"


def validate_dates(start_date, end_date):
    try:
        if not isinstance(start_date, str) or not isinstance(end_date, str):
            raise ValueError()
        a = date.fromisoformat(start_date)
        b = date.fromisoformat(end_date)
        if a.isoformat() != start_date or b.isoformat() != end_date or a > b:
            raise ValueError()
    except ValueError:
        raise DmError("INVALID_DATE") from None
    return a, b


def collect(
    client,
    target,
    start_date,
    end_date,
    page_size=200,
    delay=0.25,
    max_pages=10000,
    progress=None,
    audit=None,
):
    """按游标采集完整明细，异常时不返回部分结果。"""
    start, end = validate_dates(start_date, end_date)
    permissions = client.session.get("brokerPermissionSet")
    if not isinstance(permissions, list):
        raise DmError("SESSION_METADATA_MISSING")
    body = {
        "startDate": start_date,
        "endDate": end_date,
        "pageSize": page_size,
        "comUniCode": target["comUniCode"],
        "brokerPermissionSet": permissions,
    }
    if target["kind"] == "bond":
        body["bondUniCode"] = target["bondUniCode"]
    rows = []
    cursors = set()
    for number in range(1, max_pages + 1):
        data = client.post(PATH, body)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("list"), list)
            or type(data.get("hasNextPage")) is not bool
            or type(data.get("hasPreviousPage")) is not bool
            or "resetPaging" not in data
        ):
            raise DmError("API_SCHEMA_ERROR")
        if data["resetPaging"] not in (None, False):
            raise DmError("PAGINATION_INCOMPLETE")
        page = data["list"]
        more = data["hasNextPage"]
        if not page and (more or number > 1):
            raise DmError("PAGINATION_INCOMPLETE")
        for item in page:
            if not isinstance(item, dict):
                raise DmError("API_SCHEMA_ERROR")
            if (
                any(
                    not isinstance(item.get(k), str) or not item[k].strip()
                    for k in ("bondCode", "bondShortName", "priceSourceDisplay")
                )
                or type(item.get("issueTime")) is not int
                or item["issueTime"] <= 0
                or "bondUniCode" not in item
            ):
                raise DmError("API_SCHEMA_ERROR")
            try:
                raw = item["issueTimeDisplay"]
                timestamp, _ = parse_trade_time(raw)
                if not start <= timestamp.date() <= end:
                    raise ValueError()
                if str(item["comUniCode"]) != str(target["comUniCode"]):
                    raise ValueError()
                if target["kind"] == "bond" and str(item["bondUniCode"]) != str(
                    target["bondUniCode"]
                ):
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                raise DmError("DATA_VALIDATION_ERROR") from None
        cursor = (data.get("startPageId"), data.get("endPageId"))
        if more or any(v is not None for v in cursor):
            if (
                any(not isinstance(v, str) or not v.isdigit() for v in cursor)
                or cursor in cursors
            ):
                raise DmError("PAGINATION_INCOMPLETE")
            cursors.add(cursor)
        if audit is not None:
            audit({"request": body.copy(), "response": data})
        rows.extend(page)
        if progress:
            progress(number, len(rows))
        if not more:
            return rows
        body.update(direction=True, startPageId=cursor[0], endPageId=cursor[1])
        if delay:
            sleep(delay)
    raise DmError("PAGINATION_INCOMPLETE")
