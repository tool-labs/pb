"""The reminder logic of jobs/update_user_names.py (C27: no error mail every hour for the same problem)."""
import datetime
import importlib.util

from tests.conftest import REPO_DIR

spec = importlib.util.spec_from_file_location('update_user_names_job', REPO_DIR / 'jobs' / 'update_user_names.py')
job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job)

NOW = datetime.datetime(2026, 12, 1, 12, 0, 0)


def test_new_problem_is_reported_then_known_then_reminded():
    new, known, state = job.to_report(['104 X not logged'], {}, NOW)
    assert (new, known) == (['104 X not logged'], [])
    later = NOW + datetime.timedelta(hours=1)
    new, known, state2 = job.to_report(['104 X not logged'], state, later)
    assert (new, known) == ([], ['104 X not logged']) and state2 == state
    new, _, state3 = job.to_report(['104 X not logged'], state2, NOW + job.REMIND_AFTER)
    assert new == ['104 X not logged'] and state3['104 X not logged'] == (NOW + job.REMIND_AFTER).isoformat()


def test_solved_problems_drop_out_and_broken_state_reports_again():
    _, _, state = job.to_report(['1 A name taken'], {'2 B not logged': NOW.isoformat()}, NOW)
    assert list(state) == ['1 A name taken']
    new, _, _ = job.to_report(['1 A name taken'], {'1 A name taken': 'kaputt'}, NOW)
    assert new == ['1 A name taken']


def test_state_file_round_trip(tmp_path):
    path = str(tmp_path / 'state.json')
    assert job.load_reported(path) == {}
    job.save_reported(path, {'1 Ä name taken': NOW.isoformat()})
    assert job.load_reported(path) == {'1 Ä name taken': NOW.isoformat()}
    (tmp_path / 'state.json').write_text('[1, 2]')
    assert job.load_reported(path) == {}
