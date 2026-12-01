from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.models.scan_schedule import ProjectScanScheduleSettings  # noqa: E402
from app.models.scan_state import (  # noqa: E402
    ProjectScanDirFingerprint,
    ProjectScanRootState,
)
from app.services import scan_state_service as svc  # noqa: E402

NOW = datetime(2026, 11, 30, 22, 0, 0)


def _root_state(**overrides) -> ProjectScanRootState:
    values = dict(
        id=1,
        project_id=1,
        root_path="/lib",
        fingerprint_version=svc.fingerprint_version(),
        status=svc.STATUS_OK,
        suspect_reason=None,
        last_full_walk_at=NOW - timedelta(days=1),
        verify_runs_remaining=0,
    )
    values.update(overrides)
    return ProjectScanRootState(**values)


def _decide(root_state, **overrides):
    kwargs = dict(
        requested_mode=svc.REQUEST_MODE_AUTO,
        rebuild=False,
        trigger=svc.TRIGGER_SCHEDULE,
        root_state=root_state,
        incremental_enabled=True,
        full_scan_interval_days=7,
        now=NOW,
    )
    kwargs.update(overrides)
    return svc.decide_scan_mode(**kwargs)


class DecideScanModeTest(unittest.TestCase):
    def test_rebuild_wins(self) -> None:
        d = _decide(None, rebuild=True, requested_mode=svc.REQUEST_MODE_FULL)
        self.assertEqual((d.mode, d.reason), (svc.MODE_REBUILD, svc.REASON_REBUILD))

    def test_requested_full(self) -> None:
        d = _decide(_root_state(), requested_mode=svc.REQUEST_MODE_FULL)
        self.assertEqual((d.mode, d.reason), (svc.MODE_FULL, svc.REASON_REQUESTED_FULL))

    def test_project_switch_off_forces_full(self) -> None:
        d = _decide(_root_state(), incremental_enabled=False)
        self.assertEqual((d.mode, d.reason), (svc.MODE_FULL, svc.REASON_INCREMENTAL_DISABLED))

    def test_global_switch_off_forces_full(self) -> None:
        from app.config import settings

        original = settings.scan_incremental_enabled
        settings.scan_incremental_enabled = False
        try:
            d = _decide(_root_state())
        finally:
            settings.scan_incremental_enabled = original
        self.assertEqual((d.mode, d.reason), (svc.MODE_FULL, svc.REASON_INCREMENTAL_DISABLED))

    def test_no_state_is_full(self) -> None:
        d = _decide(None)
        self.assertEqual((d.mode, d.reason), (svc.MODE_FULL, svc.REASON_NO_FINGERPRINT_STATE))

    def test_version_mismatch_is_full(self) -> None:
        d = _decide(_root_state(fingerprint_version="0:deadbeef"))
        self.assertEqual(
            (d.mode, d.reason), (svc.MODE_FULL, svc.REASON_FINGERPRINT_VERSION_MISMATCH)
        )

    def test_suspect_is_full_for_every_trigger(self) -> None:
        for trigger in (svc.TRIGGER_MANUAL, svc.TRIGGER_SCHEDULE):
            d = _decide(_root_state(status=svc.STATUS_SUSPECT), trigger=trigger)
            self.assertEqual((d.mode, d.reason), (svc.MODE_FULL, svc.REASON_INTEGRITY_SUSPECT))

    def test_interval_elapsed_only_for_scheduled_scans(self) -> None:
        stale = _root_state(last_full_walk_at=NOW - timedelta(days=8))
        scheduled = _decide(stale, trigger=svc.TRIGGER_SCHEDULE)
        self.assertEqual(
            (scheduled.mode, scheduled.reason),
            (svc.MODE_FULL, svc.REASON_FULL_WALK_INTERVAL_ELAPSED),
        )
        # 计划才全量: a manual scan with the same stale state stays incremental.
        manual = _decide(stale, trigger=svc.TRIGGER_MANUAL)
        self.assertEqual((manual.mode, manual.reason), (svc.MODE_INCREMENTAL, svc.REASON_INCREMENTAL))

    def test_interval_zero_disables_periodic_full(self) -> None:
        d = _decide(_root_state(last_full_walk_at=None), full_scan_interval_days=0)
        self.assertEqual((d.mode, d.reason), (svc.MODE_INCREMENTAL, svc.REASON_INCREMENTAL))

    def test_never_full_walked_is_due(self) -> None:
        d = _decide(_root_state(last_full_walk_at=None))
        self.assertEqual(d.reason, svc.REASON_FULL_WALK_INTERVAL_ELAPSED)

    def test_verify_period_runs_verify_mode(self) -> None:
        d = _decide(_root_state(verify_runs_remaining=2))
        self.assertEqual((d.mode, d.reason), (svc.MODE_INCREMENTAL_VERIFY, svc.REASON_INCREMENTAL_VERIFY))

    def test_plain_incremental(self) -> None:
        d = _decide(_root_state())
        self.assertEqual((d.mode, d.reason), (svc.MODE_INCREMENTAL, svc.REASON_INCREMENTAL))

    def test_explicit_incremental_request_does_not_bypass_safety_rules(self) -> None:
        d = _decide(None, requested_mode=svc.REQUEST_MODE_INCREMENTAL)
        self.assertEqual((d.mode, d.reason), (svc.MODE_FULL, svc.REASON_NO_FINGERPRINT_STATE))

    def test_aggregate_picks_heaviest(self) -> None:
        decisions = [
            svc.ScanModeDecision(svc.MODE_INCREMENTAL, svc.REASON_INCREMENTAL),
            svc.ScanModeDecision(svc.MODE_INCREMENTAL_VERIFY, svc.REASON_INCREMENTAL_VERIFY),
            svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_FULL_WALK_INTERVAL_ELAPSED),
        ]
        agg = svc.aggregate_scan_mode(decisions)
        self.assertEqual((agg.mode, agg.reason), (svc.MODE_FULL, svc.REASON_FULL_WALK_INTERVAL_ELAPSED))
        self.assertEqual(svc.aggregate_scan_mode([]).mode, svc.MODE_FULL)


class FingerprintVersionTest(unittest.TestCase):
    def test_version_changes_with_supported_suffixes(self) -> None:
        baseline = svc.fingerprint_version()
        original = set(svc.SUPPORTED_SUFFIXES)
        try:
            svc.SUPPORTED_SUFFIXES.add(".raw")
            self.assertNotEqual(svc.fingerprint_version(), baseline)
        finally:
            svc.SUPPORTED_SUFFIXES.clear()
            svc.SUPPORTED_SUFFIXES.update(original)
        self.assertEqual(svc.fingerprint_version(), baseline)

    def test_excluded_dir_names_are_part_of_version(self) -> None:
        self.assertIn("@eaDir", svc.EXCLUDED_DIR_NAMES)
        baseline = svc.fingerprint_version()
        original = svc.EXCLUDED_DIR_NAMES
        try:
            svc.EXCLUDED_DIR_NAMES = frozenset(original | {"#tmp"})
            self.assertNotEqual(svc.fingerprint_version(), baseline)
        finally:
            svc.EXCLUDED_DIR_NAMES = original
        self.assertEqual(svc.fingerprint_version(), baseline)


class PersistenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._db_file.close()
        self._engine = create_engine(
            f"sqlite:///{self._db_file.name}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        ProjectScanRootState.__table__.create(self._engine)
        ProjectScanDirFingerprint.__table__.create(self._engine)
        ProjectScanScheduleSettings.__table__.create(self._engine)
        self._SessionLocal = sessionmaker(bind=self._engine, future=True)
        self.db = self._SessionLocal()

    def tearDown(self) -> None:
        self.db.close()
        self._engine.dispose()
        Path(self._db_file.name).unlink(missing_ok=True)

    def test_load_returns_empty_when_no_state(self) -> None:
        self.assertIsNone(svc.load_root_state(self.db, project_id=1, root_path="/lib"))
        self.assertEqual(svc.load_dir_fingerprints(self.db, project_id=1, root_path="/lib"), {})

    def test_commit_writes_fingerprints_and_state(self) -> None:
        decision = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_NO_FINGERPRINT_STATE)
        svc.commit_root_scan_result(
            self.db,
            project_id=1,
            root_path="/lib",
            decision=decision,
            fingerprints={"/lib": 10, "/lib/a": 20},
            dir_count=2,
            dirs_pruned=0,
            scan_task_ref="task:1",
            now=NOW,
        )
        self.db.commit()

        state = svc.load_root_state(self.db, project_id=1, root_path="/lib")
        self.assertIsNotNone(state)
        self.assertEqual(state.status, svc.STATUS_OK)
        self.assertEqual(state.last_scan_mode, svc.MODE_FULL)
        self.assertEqual(state.last_full_walk_at, NOW)
        self.assertEqual(state.verify_runs_remaining, svc.verify_runs_default())
        self.assertEqual(
            svc.load_dir_fingerprints(self.db, project_id=1, root_path="/lib"),
            {"/lib": 10, "/lib/a": 20},
        )

    def test_commit_replaces_fingerprints_and_drops_missing_dirs(self) -> None:
        decision = svc.ScanModeDecision(svc.MODE_INCREMENTAL, svc.REASON_INCREMENTAL)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=decision,
            fingerprints={"/lib": 10, "/lib/gone": 20}, dir_count=2, dirs_pruned=0,
            scan_task_ref="task:1", now=NOW,
        )
        self.db.commit()
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=decision,
            fingerprints={"/lib": 11, "/lib/new": 30}, dir_count=2, dirs_pruned=0,
            scan_task_ref="task:2", now=NOW,
        )
        self.db.commit()
        self.assertEqual(
            svc.load_dir_fingerprints(self.db, project_id=1, root_path="/lib"),
            {"/lib": 11, "/lib/new": 30},
        )

    def test_visited_but_unrecorded_dirs_keep_previous_fingerprint(self) -> None:
        """Directories inside the grace window are walked but not re-recorded;
        their previous fingerprint must survive (only unvisited dirs are dropped)."""
        decision = svc.ScanModeDecision(svc.MODE_INCREMENTAL, svc.REASON_INCREMENTAL)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=decision,
            fingerprints={"/lib": 10, "/lib/a": 20}, dir_count=2, dirs_pruned=0,
            scan_task_ref="task:1", now=NOW,
        )
        self.db.commit()
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=decision,
            fingerprints={}, visited_dirs={"/lib", "/lib/a"}, dir_count=2, dirs_pruned=0,
            scan_task_ref="task:2", now=NOW,
        )
        self.db.commit()
        self.assertEqual(
            svc.load_dir_fingerprints(self.db, project_id=1, root_path="/lib"),
            {"/lib": 10, "/lib/a": 20},
        )
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=decision,
            fingerprints={}, visited_dirs={"/lib"}, dir_count=1, dirs_pruned=0,
            scan_task_ref="task:3", now=NOW,
        )
        self.db.commit()
        self.assertEqual(
            svc.load_dir_fingerprints(self.db, project_id=1, root_path="/lib"),
            {"/lib": 10},
        )

    def test_incremental_commit_does_not_refresh_full_walk_time(self) -> None:
        full = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_REQUESTED_FULL)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=full, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=0, scan_task_ref="task:1", now=NOW,
        )
        self.db.commit()
        later = NOW + timedelta(hours=1)
        inc = svc.ScanModeDecision(svc.MODE_INCREMENTAL, svc.REASON_INCREMENTAL)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=inc, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=1, scan_task_ref="task:2", now=later,
        )
        self.db.commit()
        state = svc.load_root_state(self.db, project_id=1, root_path="/lib")
        self.assertEqual(state.last_full_walk_at, NOW)
        self.assertEqual(state.last_successful_scan_at, later)
        self.assertEqual(state.last_dirs_pruned, 1)

    def test_clean_verify_run_decrements_counter(self) -> None:
        base = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_NO_FINGERPRINT_STATE)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=base, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=0, scan_task_ref="task:1", now=NOW,
        )
        self.db.commit()
        self.assertEqual(svc.verify_runs_default(), 2)
        verify = svc.ScanModeDecision(svc.MODE_INCREMENTAL_VERIFY, svc.REASON_INCREMENTAL_VERIFY)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=verify, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=1, scan_task_ref="task:2", now=NOW,
            verify=svc.ScanVerifyResult(result=svc.VERIFY_OK),
        )
        self.db.commit()
        state = svc.load_root_state(self.db, project_id=1, root_path="/lib")
        self.assertEqual(state.verify_runs_remaining, 1)
        self.assertEqual(state.status, svc.STATUS_OK)

    def test_verify_discrepancy_marks_suspect_and_is_sticky(self) -> None:
        base = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_NO_FINGERPRINT_STATE)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=base, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=0, scan_task_ref="task:1", now=NOW,
        )
        self.db.commit()
        verify = svc.ScanModeDecision(svc.MODE_INCREMENTAL_VERIFY, svc.REASON_INCREMENTAL_VERIFY)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=verify, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=1, scan_task_ref="task:2", now=NOW,
            verify=svc.ScanVerifyResult(
                result=svc.VERIFY_DISCREPANCY, discrepancies=["/lib/x.jpg: new file in pruned dir"]
            ),
        )
        self.db.commit()
        state = svc.load_root_state(self.db, project_id=1, root_path="/lib")
        self.assertEqual(state.status, svc.STATUS_SUSPECT)
        self.assertIn("x.jpg", state.suspect_reason)

        # A later manual full walk must not clear the suspicion.
        full = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_REQUESTED_FULL)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=full, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=0, scan_task_ref="task:3", now=NOW,
        )
        self.db.commit()
        state = svc.load_root_state(self.db, project_id=1, root_path="/lib")
        self.assertEqual(state.status, svc.STATUS_SUSPECT)

    def test_version_change_clears_suspect(self) -> None:
        base = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_NO_FINGERPRINT_STATE)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=base, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=0, scan_task_ref="task:1", now=NOW,
        )
        self.db.commit()
        state = svc.load_root_state(self.db, project_id=1, root_path="/lib")
        state.status = svc.STATUS_SUSPECT
        state.suspect_reason = "old"
        state.fingerprint_version = "0:deadbeef"
        self.db.commit()

        mismatch = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_FINGERPRINT_VERSION_MISMATCH)
        svc.commit_root_scan_result(
            self.db, project_id=1, root_path="/lib", decision=mismatch, fingerprints={"/lib": 1},
            dir_count=1, dirs_pruned=0, scan_task_ref="task:2", now=NOW,
        )
        self.db.commit()
        state = svc.load_root_state(self.db, project_id=1, root_path="/lib")
        self.assertEqual(state.status, svc.STATUS_OK)
        self.assertIsNone(state.suspect_reason)
        self.assertEqual(state.verify_runs_remaining, svc.verify_runs_default())

    def test_reset_and_stale_root_cleanup(self) -> None:
        decision = svc.ScanModeDecision(svc.MODE_FULL, svc.REASON_REQUESTED_FULL)
        for root in ("/lib", "/old"):
            svc.commit_root_scan_result(
                self.db, project_id=1, root_path=root, decision=decision,
                fingerprints={root: 1}, dir_count=1, dirs_pruned=0,
                scan_task_ref="task:1", now=NOW,
            )
        self.db.commit()
        self.assertEqual(svc.prune_stale_root_states(self.db, project_id=1, current_roots={"/lib"}), 2)
        self.db.commit()
        self.assertIsNone(svc.load_root_state(self.db, project_id=1, root_path="/old"))
        self.assertIsNotNone(svc.load_root_state(self.db, project_id=1, root_path="/lib"))
        self.assertEqual(svc.reset_project_scan_state(self.db, project_id=1), 2)
        self.assertIsNone(svc.load_root_state(self.db, project_id=1, root_path="/lib"))

    def test_policy_defaults_and_overrides(self) -> None:
        self.assertEqual(svc.load_project_scan_policy(self.db, 1), (True, 7))
        self.db.add(ProjectScanScheduleSettings(project_id=1, incremental_enabled=False, full_scan_interval_days=0))
        self.db.commit()
        self.assertEqual(svc.load_project_scan_policy(self.db, 1), (False, 0))


if __name__ == "__main__":
    unittest.main()
