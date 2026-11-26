from copy import deepcopy
from dataclasses import replace

import pytest

from weighttally.pipeline import execute, open_fixture, preview, recover
from weighttally.scale_slips.service import load_samples
from weighttally.tare_versions.service import build_windows
from weighttally.variance_context.service import fit_features, transform_windows
from weighttally.tare_deviation.service import fit_model, predict
from weighttally.basket_backtest.service import prepare_verification, validate_predictions
from weighttally.bench_reweigh.service import plan_jobs
from weighttally.certificate import (
    Revocation, SignedTicket, SigningLedger, read_revocations, sign_ledger, restore,
    invalidate, drop_revoked, signing_version,
)
from weighttally.certificate.service import build_tickets


def fitted_ledger(records=None, version='v1', revocations=()):
    dataset = deepcopy(open_fixture()) if records is None else records
    intake = load_samples(dataset['records'], dataset['as_of'], revocations)
    windows = build_windows(intake.entries)
    stamp = fit_features(windows.train)
    prepared = transform_windows(windows, stamp)
    model = fit_model(prepared.train, stamp.fingerprint)
    guesses = {name: predict(model, points, stamp.fingerprint)
               for name, points in prepared.segments() if name != 'train'}
    calibration = prepare_verification(guesses['calibration'], version=version)
    live = validate_predictions(guesses['live'], calibration)
    plan = plan_jobs(live, (), 12)
    ledger = sign_ledger('run', version, 12, revocations, plan.jobs, guesses['live'])
    return ledger, guesses['live'], intake


def test_revocation_list_deduplicates_retries():
    # TRAP-64: the same withdrawal submitted twice is a retry, not two actions.
    first = read_revocations([{'key': 'WT-1101'}, 'WT-1102'])
    second = read_revocations(['WT-1101', {'key': 'WT-1102'}, {'key': 'WT-1101'}])
    assert [item.identity() for item in first] == [('WT-1101', None), ('WT-1102', None)]
    assert [item.identity() for item in second] == [('WT-1101', None), ('WT-1102', None)]


def test_revoked_sample_leaves_fitting():
    # TRAP-61: a withdrawn sample never reaches the fitted feature state.
    dataset = open_fixture()
    clean = load_samples(dataset['records'], 96)
    withdrawn = read_revocations(['WT-1101'])
    pruned = load_samples(dataset['records'], 96, withdrawn)
    assert any(record.key == 'WT-1101' for record in clean.entries)
    assert not any(record.key == 'WT-1101' for record in pruned.entries)
    assert [record.key for record in pruned.revoked] == ['WT-1101']
    assert fit_features(build_windows(clean.entries).train) != fit_features(build_windows(pruned.entries).train)


def test_revoked_sample_cannot_train_or_calibrate():
    dataset = open_fixture()
    withdraw = read_revocations([{'key': dataset['records'][0]['key']}])
    report = execute(dataset['records'], revocations=withdraw)
    assert report['feature_stamp'] != preview()['feature_stamp']
    assert report['revoked'] == [{'key': dataset['records'][0]['key'], 'revision': None}]


def test_borrowed_basis_is_invalidated():
    # TRAP-62: a ticket that borrowed another zone's samples dies with them.
    ledger, _live, _intake = fitted_ledger()
    borrowed = [ticket for ticket in ledger.tickets if ticket.borrowed]
    assert borrowed, '样例应含借用别区样本的票'
    ticket = borrowed[0]
    sample = ticket.basis[0]
    withdrawal = [Revocation(sample[0], sample[1])]
    assert ticket.affected(withdrawal)
    assert ticket.key in invalidate(ledger, withdrawal)


def test_unrevoked_ticket_survives():
    ledger, _live, _intake = fitted_ledger()
    signed = [ticket for ticket in ledger.tickets if ticket.signed]
    target = next(ticket for ticket in signed if not ticket.borrowed)
    own = {key for key, _ in target.basis}
    stranger = next(ticket for ticket in signed
                    if not (set(key for key, _ in ticket.basis) & own))
    withdrawal = [Revocation(key) for key, _ in stranger.basis]
    assert not target.affected(withdrawal)


def test_signing_requires_one_version():
    # TRAP-63: score, interval and signing basis must share a version.
    ledger, live, _intake = fitted_ledger()
    mismatched = replace(ledger.tickets[0], interval_version='other')
    assert not mismatched.version_consistent()
    broken = SigningLedger(ledger.run_id, ledger.version, ledger.capacity, ledger.revocation_stamp,
                           (), (replace(mismatched, state='已分派'),))
    with pytest.raises(ArithmeticError, match='同一版本'):
        broken.check()


def test_missing_interval_goes_to_manual_review_without_station():
    # TRAP-63: no same-version interval -> manual review, no workstation used.
    from weighttally.basket_backtest.contracts import Assessment
    from weighttally.bench_reweigh.service import recommend
    from weighttally.bench_reweigh.contracts import RISK_CUTOFF, Job, Policy
    from weighttally.tare_deviation.contracts import Prediction

    point = Prediction('k', '甲区', 90, .4, (1.,), (), (), None, True, (1000., 900., 60., 24., 8., 10.))
    assessment = Assessment(point, .4, None, None, True, '')
    decision = recommend(assessment, frozenset(), Policy.select(4, 'balanced'))
    assert decision.state == '人工判读'
    assert decision.reason in {'MISSING_INTERVAL', 'INSUFFICIENT_CALIBRATION'}
    plan = plan_jobs([assessment], (), 4)
    assert plan.jobs[0].state == '人工判读'
    assert plan.balance == 4


def test_revocation_retry_is_idempotent():
    # TRAP-64: restoring the same withdrawal twice neither shifts balance nor doubles stations.
    ledger, _live, _intake = fitted_ledger()
    withdrawal = [Revocation('WT-1101')]
    once, dropped_once = restore(ledger, withdrawal)
    twice, dropped_twice = restore(ledger, withdrawal)
    assert (once.used(), once.balance()) == (twice.used(), twice.balance())
    assert dropped_once == dropped_twice


def test_restore_drops_affected_and_keeps_usable():
    # TRAP-65: affected tickets are dropped and can never be re-signed.
    ledger, _live, _intake = fitted_ledger()
    revoked_key = 'WT-1101'
    withdrawal = [Revocation(revoked_key)]
    restored, dropped = restore(ledger, withdrawal)
    survivors = {ticket.key for ticket in restored.tickets}
    assert set(dropped).isdisjoint(survivors)
    assert set(dropped) & set(restored.blocked) == set(dropped)
    for ticket in restored.tickets:
        assert not ticket.affected(withdrawal)
    # A barred ticket cannot be slipped back in.
    barred = dropped[0]
    old = next(ticket for ticket in ledger.tickets if ticket.key == barred)
    forged = SigningLedger(restored.run_id, restored.version, restored.capacity,
                           restored.revocation_stamp, restored.revocations,
                           (*restored.tickets, replace(old, state='已分派')), restored.blocked)
    with pytest.raises(ArithmeticError, match='不能重新签发'):
        forged.check()


def test_pipeline_reports_affected_by_revocation():
    dataset = open_fixture()
    baseline = preview()
    prior = SigningLedger.from_evidence(baseline['sign_ledger'])
    signed = [row for row in baseline['rows'] if row['state'] == '已分派' and not row['borrowed']]
    target = signed[0]
    sample_key = target['basis'][0].split('@')[0]
    after = execute(dataset['records'], revocations=[{'key': sample_key}], prior=prior)
    assert target['key'] in after['affected_by_revocation']
    assert after['signing_version'] != baseline['signing_version']


def test_version_changes_when_revocation_changes():
    dataset = open_fixture()
    base = signing_version('f', 'm', 'c')
    assert signing_version('f', 'm', 'c') == base
    assert signing_version('f', 'm', 'c2') != base
    forward = execute(dataset['records'])
    backward = execute(dataset['records'], revocations=[])
    assert forward['signing_version'] == backward['signing_version']


def test_signed_tickets_are_same_version_in_report():
    report = preview()
    ledger = report['sign_ledger']
    assert ledger['tickets']
    for ticket in ledger['tickets']:
        assert ticket['score_version'] == ticket['interval_version'] == ticket['basis_version']
    version_rows = [row for row in report['sections'][7]['records'] if '分数版本' in row]
    assert version_rows and all(row['同版'] for row in version_rows)


def test_restore_keeps_original_versions():
    ledger, _live, _intake = fitted_ledger()
    restored, _dropped = restore(ledger, [Revocation('WT-1101')])
    for ticket in restored.tickets:
        assert ticket.score_version == ledger.version


def test_recover_is_idempotent_across_retries():
    ledger, _live, _intake = fitted_ledger()
    first, _ = recover(ledger, ['WT-1101'])
    second, _ = recover(ledger, ['WT-1101'])
    assert first.used() == second.used() and first.balance() == second.balance()


def test_revocation_revision_targets_single_version():
    record_a = type('R', (), {'key': 'WT-1', 'revision': 1})()
    record_b = type('R', (), {'key': 'WT-1', 'revision': 2})()
    target = Revocation('WT-1', 2)
    assert not target.matches(record_a)
    assert target.matches(record_b)
    assert Revocation('WT-1').matches(record_a)


def test_revocation_requires_valid_key():
    with pytest.raises(ValueError, match='撤证单号'):
        Revocation('', None)
    with pytest.raises(ValueError, match='撤证版次'):
        Revocation('WT-1', 0)


def test_sparse_calibration_routes_every_ticket_to_review_without_stations():
    # TRAP-63: no same-version interval -> manual review, not a station.
    dataset = open_fixture()
    calibration_keys = [row['key'] for row in dataset['records']
                        if 42 <= row['day'] < 63 and row['result_day'] is not None]
    keep = calibration_keys[:3]
    pruning = [{'key': key} for key in calibration_keys if key not in keep]
    report = execute(dataset['records'], revocations=pruning)
    assert report['metrics'][-1]['value'] == report['capacity']
    assert all(row['interval'] == '–' for row in report['rows'])
    assert {row['state'] for row in report['rows']} <= {'人工判读', '暂停', '观察'}
    assert any(row['reason'] == 'MISSING_INTERVAL' for row in report['rows'])


def test_recover_accepts_prior_evidence_json():
    baseline = preview()
    ledger, dropped = recover(baseline['sign_ledger'], ['WT-1101'])
    assert isinstance(ledger, SigningLedger)
    assert ledger.capacity == baseline['sign_ledger']['capacity']
    assert set(dropped) <= {ticket['key'] for ticket in baseline['sign_ledger']['tickets']}


def test_rerun_blocks_affected_tickets_from_resigning():
    # TRAP-65: a rerun with a prior ledger cannot re-sign an affected ticket.
    dataset = open_fixture()
    baseline = preview()
    prior = SigningLedger.from_evidence(baseline['sign_ledger'])
    signed = next(row for row in baseline['rows'] if row['state'] == '已分派' and not row['borrowed'])
    sample_key = signed['basis'][0].split('@')[0]
    after = execute(dataset['records'], revocations=[{'key': sample_key}], prior=prior)
    affected = set(after['affected_by_revocation'])
    assert affected
    for row in after['rows']:
        if row['key'] in affected:
            assert row['state'] != '已分派'
