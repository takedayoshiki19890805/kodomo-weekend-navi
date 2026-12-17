"""Free quality replay of a previous simple report. No network / database changes."""
import argparse
import json
from datetime import datetime
from pathlib import Path

from src.check_quality import identity_issue, reconcile_fields, reconcile_verified
from src.navi import classify
from src.v1 import JST


def replay(report):
    now = datetime.fromisoformat(report['created_at']).astimezone(JST)
    before = {e['id']:e for e in report['before_verification']}
    checks = [c for c in report['verification'] if c['status'] in ('confirmed','corrected')]
    held = []
    corrected = []
    surviving = []
    # Reconstruct each AI-confirmed event using actual verification changes,
    # matching source and identity. Do not assume all output rows have unique IDs.
    for check in checks:
        old = before.get(check['id'])
        if not old:
            continue
        after = {**old, **{k:v['after'] for k,v in check.get('changes',{}).items()},
                 'source_url':check['checked_url']}
        issue = identity_issue(old, after, check.get('reason',''))
        if issue:
            held.append({'title':old['title'],'reason':issue})
            continue
        # Find the exact output row for this check, not another same-ID answer.
        candidates = [e for e in report['deliverable_events'] if e['source_url']==after['source_url']
                      and e['title']==after['title'] and e.get('booking_start')==after.get('booking_start')
                      and e.get('booking_end')==after.get('booking_end') and e.get('status')==after.get('status')]
        if len(candidates)!=1:
            continue
        e, flags = reconcile_fields(candidates[0],check.get('reason',''),now)
        if flags:
            corrected.append({'title':e['title'],'fields':flags})
        surviving.append(e)
    merged, conflicts = reconcile_verified(surviving,now)
    classified = classify(merged,now.date())
    ids = {e['id'] for group in classified.values() for e in group}
    return {'mode':'offline_report_replay_not_live_verified','input_release':report['release'],
            'input_deliverable':report['deliverable_count'],
            'matched_after_guards':len(surviving),'quality_holds':held,'contradictions':corrected,
            'duplicate_groups':conflicts,'simulated_deliverable':sum(e['id'] in ids for e in merged),
            'simulated_groups':{k:len(v) for k,v in classified.items()}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report',type=Path)
    args=parser.parse_args()
    print(json.dumps(replay(json.loads(args.report.read_text())),ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
