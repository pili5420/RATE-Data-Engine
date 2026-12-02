"""Offline only: JSON via stdin, candidate handoff via stdout. No file discovery."""
import json
import sys
from datetime import date, datetime
from src.report_first_candidate import Slot, Calendar
from src.report_first_bridge import replay_exception

def main():
    x=json.load(sys.stdin)
    if x.get('synthetic') is not True:
        raise ValueError('OFFLINE_REPLAY_ONLY')
    day=date.fromisoformat(x['trading_date']); slot=Slot(day,x['cadence'])
    calendar=Calendar(x['calendar_version'],{date.fromisoformat(k):v for k,v in x['calendar_days'].items()})
    r=replay_exception(slot,calendar,now=datetime.fromisoformat(x['now'].replace('Z','+00:00')),runtime=x.get('runtime'),source=x.get('source'),synthetic=True)
    print(json.dumps(r,ensure_ascii=False,indent=2,allow_nan=False))

if __name__=='__main__':
    main()
