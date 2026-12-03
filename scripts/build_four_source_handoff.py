"""Explicit offline real-local handoff CLI. No HTTP or production entrypoint."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from src.four_source_csv import write_local_handoff


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', required=True)
    parser.add_argument('--manifest', required=True, help='JSON source-id to local filename map; no raw content')
    parser.add_argument('--target-date', required=True)
    parser.add_argument('--outbox', required=True, help='Existing private directory outside repository')
    args = parser.parse_args()
    files = json.loads(Path(args.manifest).read_text(encoding='utf-8'))
    result = write_local_handoff(source_root=args.source_root, files=files,
        target_date=args.target_date, evaluated_at=datetime.now(timezone.utc).isoformat(), outbox=args.outbox)
    print(result)


if __name__ == '__main__':
    main()
