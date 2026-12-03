"""Config-backup naming: one current file per config, older days archived.

The auto-backup used to write cfgN_<today>.trs, so a folder collected one
more indistinguishable file per config per day of work. Now cfgN.trs is the
current mirror and is overwritten in place; when it is superseded on a later
day the previous content is moved aside to cfgN_<that day>.trs.

Run from the repo root:  python3 tests/test_config_backup_rotation.py
"""

import os
import sys
import tempfile
import time
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pyradiant.controller.TLogController import TLogController

_results = []


def check(condition, label, detail=''):
    _results.append(bool(condition))
    print(f'[{"ok" if condition else "FAIL"}] {label}'
          + (f'\n         {detail}' if detail and not condition else ''))


def write(path, text):
    with open(path, 'w') as fh:
        fh.write(text)


def set_mtime_days_ago(path, days):
    when = (datetime.now() - timedelta(days=days)).timestamp()
    os.utime(path, (when, when))


def test_no_existing_mirror():
    with tempfile.TemporaryDirectory() as d:
        target = os.path.join(d, 'cfg3.trs')
        TLogController._archive_previous_backup(target)
        check(os.listdir(d) == [],
              'nothing to archive when no mirror exists yet',
              f'got {os.listdir(d)}')


def test_same_day_overwrites():
    with tempfile.TemporaryDirectory() as d:
        target = os.path.join(d, 'cfg3.trs')
        write(target, 'today')
        TLogController._archive_previous_backup(target)
        check(os.listdir(d) == ['cfg3.trs'],
              'a mirror written today is left alone (overwrite, no new file)',
              f'got {sorted(os.listdir(d))}')


def test_earlier_day_is_archived():
    with tempfile.TemporaryDirectory() as d:
        target = os.path.join(d, 'cfg3.trs')
        write(target, 'yesterday')
        set_mtime_days_ago(target, 3)
        stamp = (date.today() - timedelta(days=3)).isoformat()

        TLogController._archive_previous_backup(target)
        files = sorted(os.listdir(d))
        check(files == [f'cfg3_{stamp}.trs'],
              "an earlier day's mirror is renamed with that day's date",
              f'got {files}, expected ["cfg3_{stamp}.trs"]')
        check(not os.path.exists(target),
              'the undated name is freed for the fresh write')
        with open(os.path.join(d, f'cfg3_{stamp}.trs')) as fh:
            check(fh.read() == 'yesterday',
                  'archived file keeps the older content')


def test_repeated_writes_do_not_accumulate():
    """Three sessions across two days leave two files, not three."""
    with tempfile.TemporaryDirectory() as d:
        target = os.path.join(d, 'cfg3.trs')
        # Two writes within one session: each leaves today's mtime behind,
        # so the second sees a same-day mirror and simply replaces it.
        for content in ('first', 'second'):
            TLogController._archive_previous_backup(target)
            write(target, content)
        check(sorted(os.listdir(d)) == ['cfg3.trs'],
              'two writes on the same day produce one file',
              f'got {sorted(os.listdir(d))}')
        # Come back the next day: age the mirror, then write again.
        set_mtime_days_ago(target, 1)
        TLogController._archive_previous_backup(target)
        write(target, 'today')
        stamp = (date.today() - timedelta(days=1)).isoformat()
        check(sorted(os.listdir(d)) == ['cfg3.trs', f'cfg3_{stamp}.trs'],
              'a second day adds exactly one dated archive',
              f'got {sorted(os.listdir(d))}')
        with open(target) as fh:
            check(fh.read() == 'today', 'cfg3.trs holds the newest content')


def test_existing_dated_files_untouched():
    """The dated files already in users' folders are left exactly as they are."""
    with tempfile.TemporaryDirectory() as d:
        legacy = ['cfg3_2026-11-03.trs', 'cfg3_2026-11-06.trs',
                  'cfg3_2026-12-02.trs']
        for name in legacy:
            write(os.path.join(d, name), name)
        target = os.path.join(d, 'cfg3.trs')
        TLogController._archive_previous_backup(target)
        write(target, 'current')
        check(sorted(os.listdir(d)) == sorted(legacy + ['cfg3.trs']),
              'pre-existing dated backups are neither renamed nor removed',
              f'got {sorted(os.listdir(d))}')


def main():
    test_no_existing_mirror()
    test_same_day_overwrites()
    test_earlier_day_is_archived()
    test_repeated_writes_do_not_accumulate()
    test_existing_dated_files_untouched()
    ok = all(_results)
    print('\nPASS' if ok else '\nFAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
