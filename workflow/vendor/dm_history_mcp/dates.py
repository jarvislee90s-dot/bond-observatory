"""解析平台显示的本地业务日期，保留日期精度。"""

from datetime import datetime


def parse_trade_time(value):
    if not isinstance(value, str):
        raise ValueError("invalid trade time")
    date_only = len(value) == 10
    fmt = "%Y-%m-%d" if date_only else "%Y-%m-%d %H:%M:%S"
    parsed = datetime.strptime(value, fmt)
    if parsed.strftime(fmt) != value:
        raise ValueError("invalid trade time")
    return parsed, date_only
