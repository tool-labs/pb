#! /usr/bin/python
# -*- coding: utf-8 -*-
"""
Takes over renames on dewiki into the pb database (user.user_name, matched by user_id), but only
renames that are in the dewiki rename log. --dry-run only reports them. Exits with 1 (error mail)
if a name could not be set or a rename is not in the log (probably a wrong user_id in pb, check by
hand) - but only once per problem and then again after REMIND_AFTER; in the hourly runs between,
a known problem is logged as a warning. The problems reported so far are kept in STATE_FILE.
"""
import argparse
import datetime
import json
import logging
import os
import sys
sys.path.append('/data/project/pb/www/python/src')
from api import Database, setup_logger, RENAME_DONE, RENAME_DRY_RUN, RENAME_NOT_LOGGED

logger = logging.getLogger('pb')

STATE_FILE = os.environ.get('PB_RENAME_STATE_FILE', '/data/project/pb/.update_user_names-reported.json')
REMIND_AFTER = datetime.timedelta(days=7)


def load_reported(path):
    """{"<user_id> <new name> <status>": ISO time of the last mail}; unreadable means nothing reported."""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_reported(path, reported):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(reported, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, path)


def to_report(problems, reported, now):
    """Split *problems* (keys) into the ones to report now and the known ones; returns the new state."""
    new, known, state = [], [], {}
    for key in problems:
        last = reported.get(key)
        try:
            due = last is None or now - datetime.datetime.fromisoformat(last) >= REMIND_AFTER
        except (TypeError, ValueError):
            due = True
        (new if due else known).append(key)
        state[key] = now.isoformat(timespec='seconds') if due else last
    return new, known, state   # solved problems drop out of the state


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='only report the renames')
    args = parser.parse_args()
    setup_logger()
    db = Database(use_replica=True)
    try:
        results = db.update_user_names(dry_run=args.dry_run)
    finally:
        db.close_connections()
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    problems = {}
    # only the user id and the new name: the logs can be read by everyone on Toolforge,
    # and some renames are vanishing requests
    for user_id, old_name, new_name, status in results:
        if status == RENAME_DONE:
            logger.info('user %d renamed to %s', user_id, new_name)
        elif status == RENAME_DRY_RUN:
            logger.info('user %d would be renamed to %s', user_id, new_name)
        elif status == RENAME_NOT_LOGGED:
            problems['%d %s %s' % (user_id, new_name, status)] = (
                'user %d not renamed to %s: no rename in the dewiki log, check the user id' % (user_id, new_name))
        else:
            problems['%d %s %s' % (user_id, new_name, status)] = (
                'user %d could not be renamed to %s: name used by another participant' % (user_id, new_name))
    if args.dry_run:
        new, known = list(problems), []
    else:
        new, known, state = to_report(problems, load_reported(STATE_FILE), now)
        save_reported(STATE_FILE, state)
    for key in new:
        logger.error(problems[key])
    for key in known:
        logger.warning('%s (already reported)', problems[key])
    renamed = sum(1 for result in results if result[3] in (RENAME_DONE, RENAME_DRY_RUN))
    logger.info('Run completed, %d renames%s', renamed, ' (dry run)' if args.dry_run else '')
    sys.exit(1 if new else 0)
