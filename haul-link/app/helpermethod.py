from datetime import datetime
from zoneinfo import ZoneInfo

def get_tz(dt:datetime):
    return dt.tzinfo.key if isinstance(dt.tzinfo, ZoneInfo) else "UTC"
