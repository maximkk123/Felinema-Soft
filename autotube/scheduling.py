"""Calendar slots are persisted in UTC and interpreted in the user's IANA zone."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from .config import Channel

UTC = timezone.utc


def utc_iso(value: datetime) -> str:
    if value.tzinfo is None: raise ValueError('An aware datetime is required')
    return value.astimezone(UTC).isoformat(timespec='seconds')


def future_slots(channel: Channel, timezone_name: str, now: datetime, days: int = 7, min_lead_minutes: int = 60) -> list[dict]:
    if now.tzinfo is None: raise ValueError('An aware datetime is required')
    zone=ZoneInfo(timezone_name)
    threshold=now.astimezone(UTC)+timedelta(minutes=min_lead_minutes)
    local_start=now.astimezone(zone).date()
    result=[]
    for offset in range(days+1):
        date=local_start+timedelta(days=offset)
        execution=channel.schedule_execution
        if execution and ((execution.start_date and date.isoformat()<execution.start_date) or (execution.stop_date and date.isoformat()>execution.stop_date)):continue
        for rule in channel.schedule:
            if date.weekday()!=rule.weekday: continue
            hour,minute=map(int,rule.time.split(':'))
            local=datetime(date.year,date.month,date.day,hour,minute,tzinfo=zone)
            when=local.astimezone(UTC)
            # A nonexistent spring-forward wall time is not a valid slot. One slot in a fold.
            if when.astimezone(zone).replace(tzinfo=None)!=local.replace(tzinfo=None): continue
            if when>=threshold and when<=now.astimezone(UTC)+timedelta(days=days):
                result.append({'slot':utc_iso(when),'kind':rule.kind,'local':local.isoformat()})
    return sorted(result,key=lambda item:item['slot'])


def next_available_slot(channel: Channel, timezone_name: str, now: datetime, occupied: set[str], kind: str, min_lead_minutes: int=60) -> str:
    for item in future_slots(channel,timezone_name,now,35,min_lead_minutes):
        if item['kind']==kind and item['slot'] not in occupied: return item['slot']
    raise ValueError('No available future slot within 35 days; update the channel schedule')
