from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite:///ignored.db")
os.environ.setdefault("PHOTO_LIBRARY_PATH", "/tmp")
os.environ.setdefault("THUMBNAIL_PATH", "/tmp")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("OPENAI_BASE_URL", "http://127.0.0.1:9999/v1")
os.environ.setdefault("OPENAI_MODEL", "test-model")
os.environ.setdefault("OPENAI_VISION_MODEL", "test-model")

from app.models.photo import Photo  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.project_library_path import ProjectLibraryPath  # noqa: E402
from app.models.scan_schedule import ProjectScanScheduleSettings  # noqa: E402
from app.models.scan_schedule import ProjectScanScheduleSettings  # noqa: E402
from app.models.scan_state import (  # noqa: E402
    ProjectScanDirFingerprint,
    ProjectScanRootState,
)
from app.services.scanner import (  # noqa: E402
    PreparedScanFile,
    StructuredExif,
    _persist_prepared_file,
    scan_project,
)


class ScannerIncrementalTest(unittest.TestCase):
    def setUp(self) -> None:
        self._db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._db_file.close()
        self._engine = create_engine(
            f"sqlite:///{self._db_file.name}",
            connect_args={"check_same_thread": False},
            future=True,
        )
        self._SessionLocal = sessionmaker(
            bind=self._engine,
            autocommit=False,
            autoflush=False,
            future=True,
        )
        Project.__table__.create(self._engine)
        ProjectLibraryPath.__table__.create(self._engine)
        Photo.__table__.create(self._engine)
        ProjectScanScheduleSettings.__table__.create(self._engine)
        ProjectScanRootState.__table__.create(self._engine)
        ProjectScanDirFingerprint.__table__.create(self._engine)

        self._tmpdir = tempfile.TemporaryDirectory()
        self._library = Path(self._tmpdir.name) / "library"
        self._thumbs = Path(self._tmpdir.name) / "thumbs"
        self._library.mkdir(parents=True, exist_ok=True)
        self._thumbs.mkdir(parents=True, exist_ok=True)

        db = self._SessionLocal()
        db.add(
            Project(
                id=1,
                name="Project A",
                description=None,
                photo_library_path=str(self._library),
                thumbnail_path=str(self._thumbs),
                is_default=True,
            )
        )
        db.commit()
        db.close()

    def tearDown(self) -> None:
        self._engine.dispose()
        self._tmpdir.cleanup()
        if os.path.exists(self._db_file.name):
            os.unlink(self._db_file.name)

    def _add_photo_row(
        self,
        photo_id: int,
        name: str,
        *,
        file_hash: str | None,
        file_size: int | None,
        file_mtime_ns: int | None,
    ) -> None:
        path = self._library / name
        db = self._SessionLocal()
        db.add(
            Photo(
                id=photo_id,
                project_id=1,
                file_path=str(path),
                file_name=name,
                status="pending",
                file_hash=file_hash,
                file_size=file_size,
                file_mtime_ns=file_mtime_ns,
            )
        )
        db.commit()
        db.close()

    def test_incremental_scan_skips_unchanged_files(self) -> None:
        (self._library / "a.jpg").write_bytes(b"fake-image")
        stat = (self._library / "a.jpg").stat()
        self._add_photo_row(
            1,
            "a.jpg",
            file_hash="hash-a",
            file_size=stat.st_size,
            file_mtime_ns=stat.st_mtime_ns,
        )
        db = self._SessionLocal()

        with patch(
            "app.services.scanner._prepare_scan_file_with_retries"
        ) as prepare_mock, patch(
            "app.services.scanner._persist_prepared_file"
        ) as persist_mock, patch(
            "app.services.scanner.cleanup_missing_project_photos"
        ), patch(
            "app.services.folder_service.recompute_project_folder_counts"
        ):
            state = scan_project(db, 1)

        prepare_mock.assert_not_called()
        persist_mock.assert_not_called()
        self.assertEqual(state["discovered_count"], 1)
        self.assertEqual(state["skipped_unchanged"], 1)
        self.assertEqual(state["inserted"], 0)
        self.assertEqual(state["updated"], 0)
        self.assertEqual(state["errors"], 0)
        self.assertEqual(state["current_stage"], "done")
        db.close()

    def test_incremental_scan_reprocesses_files_with_stale_mtime(self) -> None:
        (self._library / "a.jpg").write_bytes(b"fake-image")
        stat = (self._library / "a.jpg").stat()
        self._add_photo_row(
            1,
            "a.jpg",
            file_hash="hash-a",
            file_size=stat.st_size,
            file_mtime_ns=stat.st_mtime_ns - 1,
        )
        db = self._SessionLocal()

        def fake_prepare(file_path, **kwargs):
            return PreparedScanFile(
                path=file_path,
                path_str=str(file_path),
                relative_path=file_path.name,
                folder_path="",
                file_hash="hash-a",
                file_size=stat.st_size,
                mime_type="image/jpeg",
                width=32,
                height=24,
                exif=StructuredExif(),
                thumbnail_path=str(self._thumbs / "a.jpg"),
                action="upsert",
                latency_ms=1,
            )

        def fake_persist(session, prepared, state, project_id):
            state["inserted"] += 1

        with patch(
            "app.services.scanner._prepare_scan_file_with_retries",
            side_effect=fake_prepare,
        ), patch(
            "app.services.scanner._persist_prepared_file",
            side_effect=fake_persist,
        ), patch(
            "app.services.scanner.cleanup_missing_project_photos"
        ), patch(
            "app.services.folder_service.recompute_project_folder_counts"
        ):
            state = scan_project(db, 1)

        self.assertEqual(state["skipped_unchanged"], 0)
        self.assertEqual(state["prepared_count"], 1)
        self.assertEqual(state["inserted"], 1)
        db.close()

    def test_incremental_scan_requires_recorded_hash_before_skipping(self) -> None:
        (self._library / "a.jpg").write_bytes(b"fake-image")
        stat = (self._library / "a.jpg").stat()
        # Legacy row: fingerprint columns never backfilled — must hash once.
        self._add_photo_row(
            1,
            "a.jpg",
            file_hash=None,
            file_size=stat.st_size,
            file_mtime_ns=stat.st_mtime_ns,
        )
        db = self._SessionLocal()

        def fake_prepare(file_path, **kwargs):
            return PreparedScanFile(
                path=file_path,
                path_str=str(file_path),
                relative_path=file_path.name,
                folder_path="",
                file_hash="hash-a",
                file_size=stat.st_size,
                mime_type="image/jpeg",
                width=32,
                height=24,
                exif=StructuredExif(),
                thumbnail_path=str(self._thumbs / "a.jpg"),
                action="upsert",
                latency_ms=1,
            )

        def fake_persist(session, prepared, state, project_id):
            state["inserted"] += 1

        with patch(
            "app.services.scanner._prepare_scan_file_with_retries",
            side_effect=fake_prepare,
        ), patch(
            "app.services.scanner._persist_prepared_file",
            side_effect=fake_persist,
        ), patch(
            "app.services.scanner.cleanup_missing_project_photos"
        ), patch(
            "app.services.folder_service.recompute_project_folder_counts"
        ):
            state = scan_project(db, 1)

        self.assertEqual(state["skipped_unchanged"], 0)
        self.assertEqual(state["prepared_count"], 1)
        db.close()

    def test_persist_refresh_records_mtime_fingerprint(self) -> None:
        path = self._library / "a.jpg"
        path.write_bytes(b"fake-image")
        db = self._SessionLocal()
        photo = Photo(
            id=1,
            project_id=1,
            file_path=str(path),
            file_name="a.jpg",
            status="pending",
            file_hash="hash-a",
            file_size=10,
            file_mtime_ns=None,
            thumbnail_path=str(self._thumbs / "a.jpg"),
        )
        db.add(photo)
        db.commit()

        prepared = PreparedScanFile(
            path=path,
            path_str=str(path),
            relative_path="a.jpg",
            folder_path=None,
            file_hash="hash-a",
            file_size=10,
            mime_type=None,
            width=None,
            height=None,
            exif=StructuredExif(),
            thumbnail_path=str(self._thumbs / "a.jpg"),
            action="refresh",
            latency_ms=1,
            file_mtime_ns=123_456_789,
        )
        state = {
            "inserted": 0,
            "updated": 0,
            "errors": 0,
        }
        with patch("app.services.scanner.resolve_photo_location", return_value=False):
            _persist_prepared_file(db, prepared, state, 1)

        self.assertEqual(photo.file_mtime_ns, 123_456_789)
        self.assertEqual(photo.file_size, 10)
        self.assertEqual(state["updated"], 1)
        db.rollback()
        db.close()

    # ------------------------------------------------------------------
    # Directory-fingerprint pruning (Design-document/incremental-scan-design.md)
    # ------------------------------------------------------------------

    def _write(self, rel: str, data: bytes = b"fake-image") -> Path:
        path = self._library / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _add_row(self, photo_id: int, path: Path) -> None:
        st = path.stat()
        db = self._SessionLocal()
        db.add(
            Photo(
                id=photo_id,
                project_id=1,
                file_path=str(path),
                file_name=path.name,
                status="pending",
                file_hash=f"hash-{path.name}",
                file_size=st.st_size,
                file_mtime_ns=st.st_mtime_ns,
                thumbnail_path=str(self._thumbs / f"{path.name}.jpg"),
            )
        )
        db.commit()
        db.close()

    def _fake_prepare(self, file_path, **kwargs):
        st = file_path.stat()
        return PreparedScanFile(
            path=file_path,
            path_str=str(file_path),
            relative_path=str(file_path.relative_to(self._library)),
            folder_path=None,
            file_hash=f"hash-{file_path.name}",
            file_size=st.st_size,
            file_mtime_ns=st.st_mtime_ns,
            mime_type="image/jpeg",
            width=32,
            height=24,
            exif=StructuredExif(),
            thumbnail_path=str(self._thumbs / f"{file_path.name}.jpg"),
            action="upsert",
            latency_ms=1,
        )

    @staticmethod
    def _fake_persist(session, prepared, state, project_id):
        state["inserted"] += 1

    def _run_scan(self, *, grace_seconds: Optional[int] = 0, **kwargs):
        """Run scan_project with the prepare/persist pipeline stubbed out.

        Directory mtimes in tests are "now", so the default 2 s grace window
        would otherwise re-walk everything; tests opt into the window explicitly.
        """
        db = self._SessionLocal()
        captured: dict = {}

        def fake_cleanup(session, *, project_id, batch_size=100, candidate_file_paths=None):
            captured["candidates"] = candidate_file_paths
            return 0

        patches = [
            patch("app.services.scanner._prepare_scan_file_with_retries", side_effect=self._fake_prepare),
            patch("app.services.scanner._persist_prepared_file", side_effect=self._fake_persist),
            patch("app.services.scanner.cleanup_missing_project_photos", side_effect=fake_cleanup),
            patch("app.services.folder_service.recompute_project_folder_counts"),
        ]
        if grace_seconds is not None:
            patches.append(
                patch("app.services.scanner.settings.scan_dir_mtime_grace_seconds", grace_seconds)
            )
        with ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            state = scan_project(db, 1, **kwargs)
        db.close()
        return state, mocks[0], mocks[1], captured

    def _root_state(self, root: Optional[Path] = None):
        from app.services.scan_state_service import load_root_state

        db = self._SessionLocal()
        try:
            return load_root_state(
                db, project_id=1, root_path=str(root or self._library)
            )
        finally:
            db.close()

    def _fingerprints(self) -> dict:
        from app.services.scan_state_service import load_dir_fingerprints

        db = self._SessionLocal()
        try:
            return load_dir_fingerprints(
                db, project_id=1, root_path=str(self._library)
            )
        finally:
            db.close()

    def _set_root_state(self, **values) -> None:
        db = self._SessionLocal()
        try:
            state = load_root_state_for_update(db, self._library)
            for key, value in values.items():
                setattr(state, key, value)
            db.commit()
        finally:
            db.close()

    def _seed_two_directories(self) -> tuple[Path, Path]:
        a = self._write("2024/01/a.jpg")
        b = self._write("2024/02/b.jpg")
        self._add_row(1, a)
        self._add_row(2, b)
        return a, b

    # -- baseline -----------------------------------------------------------

    def test_first_scan_is_full_and_records_baseline(self) -> None:
        self._seed_two_directories()

        state, prepare, _, captured = self._run_scan(scan_task_ref="task:7")

        self.assertEqual(state["scan_mode"], "full")
        self.assertEqual(state["scan_mode_reason"], "no_fingerprint_state")
        self.assertEqual(state["discovered_count"], 2)
        self.assertEqual(prepare.call_count, 0)  # Layer 2 skips unchanged rows
        self.assertEqual(state["dirs_total"], 4)  # lib, 2024, 01, 02
        self.assertEqual(state["dirs_walked"], 4)
        self.assertEqual(state["dirs_pruned"], 0)
        self.assertEqual(state["trigger"], "manual")
        self.assertEqual(state["verify_result"], "not_run")
        self.assertEqual(len(state["scan_roots"]), 1)
        self.assertEqual(set(self._fingerprints()), {
            str(self._library),
            str(self._library / "2024"),
            str(self._library / "2024" / "01"),
            str(self._library / "2024" / "02"),
        })
        root_state = self._root_state()
        self.assertEqual(root_state.last_scan_task_ref, "task:7")
        self.assertEqual(root_state.last_scan_mode, "full")
        self.assertEqual(root_state.verify_runs_remaining, 2)
        self.assertEqual(root_state.status, "ok")
        # Full walk: rows seen on disk are not cleanup candidates.
        self.assertEqual(captured["candidates"], set())

    def test_verify_runs_then_incremental(self) -> None:
        self._seed_two_directories()

        self._run_scan()
        verify1, prepare, _, _ = self._run_scan()
        self.assertEqual(verify1["scan_mode"], "incremental_verify")
        self.assertEqual(verify1["verify_result"], "ok")
        self.assertEqual(verify1["dirs_walked"], 4)  # verify mode walks everything
        self.assertEqual(self._root_state().verify_runs_remaining, 1)

        verify2, _, _, _ = self._run_scan()
        self.assertEqual(verify2["verify_result"], "ok")
        self.assertEqual(self._root_state().verify_runs_remaining, 0)
        self.assertEqual(prepare.call_count, 0)

        incremental, prepare, persist, captured = self._run_scan()
        self.assertEqual(incremental["scan_mode"], "incremental")
        self.assertEqual(incremental["scan_mode_reason"], "incremental")
        self.assertEqual(incremental["dirs_total"], 4)
        self.assertEqual(incremental["dirs_pruned"], 4)
        self.assertEqual(incremental["dirs_walked"], 0)
        self.assertEqual(incremental["scanned"], 0)  # pruned dirs: no per-file stat
        prepare.assert_not_called()
        persist.assert_not_called()
        self.assertEqual(captured["candidates"], set())

    # -- incremental behaviour ---------------------------------------------

    def test_incremental_walks_only_directory_with_new_file(self) -> None:
        a, b = self._seed_two_directories()
        self._run_scan()
        self._set_root_state(verify_runs_remaining=0)

        new = self._write("2024/01/new.jpg")
        self._bump_dir_mtime(self._library / "2024" / "01")

        state, prepare, _, _ = self._run_scan()

        self.assertEqual(state["scan_mode"], "incremental")
        self.assertEqual(state["dirs_walked"], 1)
        self.assertEqual(state["dirs_pruned"], 3)
        self.assertEqual(state["discovered_count"], 2)  # a.jpg + new.jpg in the walked dir
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(Path(prepare.call_args.args[0]), new)
        fingerprints = self._fingerprints()
        self.assertEqual(
            fingerprints[str(self._library / "2024" / "01")],
            (self._library / "2024" / "01").stat().st_mtime_ns,
        )
        self.assertTrue(a.exists() and b.exists())

    def test_incremental_detects_deleted_file_in_changed_directory(self) -> None:
        a, b = self._seed_two_directories()
        self._run_scan()
        self._set_root_state(verify_runs_remaining=0)
        b.unlink()
        self._bump_dir_mtime(self._library / "2024" / "02")

        state, _, _, captured = self._run_scan()

        self.assertEqual(state["dirs_walked"], 1)
        self.assertEqual(state["discovered_count"], 0)
        # Only the deleted file's row needs an existence check.
        self.assertEqual(captured["candidates"], {str(b)})

    def test_incremental_cleans_rows_of_removed_directory(self) -> None:
        a, b = self._seed_two_directories()
        self._run_scan()
        self._set_root_state(verify_runs_remaining=0)
        shutil.rmtree(self._library / "2024" / "02")

        state, _, _, captured = self._run_scan()

        # 02 no longer exists; 2024 is walked (mtime changed), lib and 01 are pruned.
        self.assertEqual(state["dirs_total"], 3)
        self.assertEqual(state["dirs_walked"], 1)
        self.assertEqual(state["dirs_pruned"], 2)
        self.assertNotIn(str(self._library / "2024" / "02"), self._fingerprints())
        self.assertEqual(captured["candidates"], {str(b)})

    def test_incremental_skips_excluded_directory_names(self) -> None:
        a, b = self._seed_two_directories()
        thumb_like = self._write("@eaDir/SYNOPHOTO_THUMB_a.jpg")

        state, prepare, _, _ = self._run_scan()

        self.assertEqual(state["discovered_count"], 2)
        self.assertEqual(prepare.call_count, 0)
        self.assertNotIn(str(self._library / "@eaDir"), self._fingerprints())
        self.assertTrue(thumb_like.exists())

    def test_grace_window_rewalks_recent_directories(self) -> None:
        self._seed_two_directories()
        self._run_scan()
        self._set_root_state(verify_runs_remaining=0)
        before = self._fingerprints()

        # A huge grace window puts every directory inside the window.
        state, _, _, _ = self._run_scan(grace_seconds=10**6)

        self.assertEqual(state["scan_mode"], "incremental")
        self.assertEqual(state["dirs_pruned"], 0)
        self.assertEqual(state["dirs_walked"], 4)
        self.assertEqual(state["discovered_count"], 2)
        # Directories inside the window are not re-fingerprinted.
        self.assertEqual(self._fingerprints(), before)

    def test_in_place_edit_is_missed_by_incremental_but_caught_by_full(self) -> None:
        a, b = self._seed_two_directories()
        self._run_scan()
        self._set_root_state(verify_runs_remaining=0)
        # Known blind spot: rewriting content does not change the parent mtime.
        dir_mtime = (self._library / "2024" / "01").stat().st_mtime_ns
        a.write_bytes(b"fake-image-longer")
        self.assertEqual((self._library / "2024" / "01").stat().st_mtime_ns, dir_mtime)

        incremental, prepare, _, _ = self._run_scan()
        self.assertEqual(incremental["dirs_pruned"], 4)
        self.assertEqual(prepare.call_count, 0)

        full, prepare, _, _ = self._run_scan(mode="full")
        self.assertEqual(full["scan_mode_reason"], "requested_full")
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(Path(prepare.call_args.args[0]), a)

    def test_periodic_full_walk_only_for_scheduled_trigger(self) -> None:
        self._seed_two_directories()
        self._run_scan()
        self._set_root_state(
            verify_runs_remaining=0,
            last_full_walk_at=datetime.now() - timedelta(days=8),
        )

        manual, prepare, _, _ = self._run_scan(trigger="manual")
        self.assertEqual((manual["scan_mode"], manual["scan_mode_reason"]), ("incremental", "incremental"))
        self.assertEqual(manual["dirs_pruned"], 4)

        scheduled, prepare, _, _ = self._run_scan(trigger="schedule")
        self.assertEqual((scheduled["scan_mode"], scheduled["scan_mode_reason"]), ("full", "full_walk_interval_elapsed"))
        self.assertEqual(scheduled["dirs_walked"], 4)
        self.assertEqual(prepare.call_count, 0)

    def test_project_switch_off_forces_full_without_touching_fingerprints(self) -> None:
        self._seed_two_directories()
        self._run_scan()
        self._set_root_state(verify_runs_remaining=0)
        db = self._SessionLocal()
        db.add(ProjectScanScheduleSettings(project_id=1, incremental_enabled=False))
        db.commit()
        db.close()
        before = self._fingerprints()

        state, _, _, _ = self._run_scan()

        self.assertEqual((state["scan_mode"], state["scan_mode_reason"]), ("full", "incremental_disabled"))
        self.assertEqual(state["dirs_walked"], 4)
        self.assertEqual(self._fingerprints(), before)

    def test_fingerprint_version_mismatch_forces_full(self) -> None:
        self._seed_two_directories()
        self._run_scan()
        self._set_root_state(verify_runs_remaining=0, fingerprint_version="0:deadbeef")

        state, _, _, _ = self._run_scan()

        self.assertEqual((state["scan_mode"], state["scan_mode_reason"]), ("full", "fingerprint_version_mismatch"))
        root_state = self._root_state()
        self.assertEqual(root_state.verify_runs_remaining, 2)
        self.assertEqual(root_state.last_scan_reason, "fingerprint_version_mismatch")

    # -- verification -------------------------------------------------------

    def test_verify_discrepancy_marks_root_suspect_and_forces_full(self) -> None:
        a, b = self._seed_two_directories()
        self._run_scan()
        # Simulate a storage whose directory mtime does not move on change.
        a.write_bytes(b"fake-image-longer")

        verify, _, _, _ = self._run_scan()
        self.assertEqual(verify["scan_mode"], "incremental_verify")
        self.assertEqual(verify["verify_result"], "discrepancy")
        self.assertEqual(verify["errors"], 1)
        self.assertTrue(any("changed in pruned dir" in e for e in verify["recent_errors"]))
        root_state = self._root_state()
        self.assertEqual(root_state.status, "suspect")
        self.assertIn(str(a), root_state.suspect_reason)

        next_scan, _, _, _ = self._run_scan()
        self.assertEqual((next_scan["scan_mode"], next_scan["scan_mode_reason"]), ("full", "integrity_suspect"))

    # -- failure handling ---------------------------------------------------

    def test_abort_mid_walk_does_not_commit_fingerprints(self) -> None:
        self._seed_two_directories()
        # An unindexed file guarantees a prepare future, so progress is emitted
        # (and the cancel fires) after files were submitted but before the
        # per-root fingerprint commit.
        self._write("2024/03/c.jpg")

        class _Boom(RuntimeError):
            pass

        def cancel_after_first_file(state):
            if state.get("scanned", 0) >= 1:
                raise _Boom("cancel")

        db = self._SessionLocal()
        with patch("app.services.scanner._prepare_scan_file_with_retries", side_effect=self._fake_prepare), patch(
            "app.services.scanner._persist_prepared_file", side_effect=self._fake_persist
        ), patch("app.services.scanner.cleanup_missing_project_photos"), patch(
            "app.services.folder_service.recompute_project_folder_counts"
        ), patch("app.services.scanner.settings.scan_dir_mtime_grace_seconds", 0):
            with self.assertRaises(_Boom):
                scan_project(db, 1, progress_callback=cancel_after_first_file)
        db.close()

        self.assertIsNone(self._root_state())
        self.assertEqual(self._fingerprints(), {})

    def test_missing_root_is_skipped_and_keeps_no_state(self) -> None:
        a, b = self._seed_two_directories()
        missing = Path(self._tmpdir.name) / "missing-root"
        db = self._SessionLocal()
        db.add(ProjectLibraryPath(id=1, project_id=1, path=str(self._library), position=0))
        db.add(ProjectLibraryPath(id=2, project_id=1, path=str(missing), position=1))
        db.commit()
        db.close()

        state, _, _, captured = self._run_scan()

        self.assertEqual(state["message"], "done_with_errors")
        self.assertIsNotNone(self._root_state(self._library))
        self.assertIsNone(self._root_state(missing))
        self.assertNotIn("candidates", captured)  # cleanup skipped entirely

    def test_scan_rejects_unknown_mode(self) -> None:
        db = self._SessionLocal()
        with self.assertRaises(ValueError):
            scan_project(db, 1, mode="turbo")
        db.close()

    def test_stale_root_state_is_pruned_when_root_removed(self) -> None:
        self._seed_two_directories()
        old_root = Path(self._tmpdir.name) / "old-root"
        old_root.mkdir()
        db = self._SessionLocal()
        db.add(ProjectLibraryPath(id=1, project_id=1, path=str(old_root), position=0))
        db.commit()
        db.close()
        self._run_scan()  # baseline for old_root only (library root not configured)
        self.assertIsNotNone(self._root_state(old_root))

        # Reconfigure the project to the library root only; the old root's state goes away.
        db = self._SessionLocal()
        db.query(ProjectLibraryPath).filter(ProjectLibraryPath.path == str(old_root)).delete()
        db.add(ProjectLibraryPath(id=3, project_id=1, path=str(self._library), position=0))
        db.commit()
        db.close()

        self._run_scan()
        self.assertIsNone(self._root_state(old_root))
        self.assertIsNotNone(self._root_state(self._library))

    @staticmethod
    def _bump_dir_mtime(directory: Path) -> None:
        # Give the directory a distinct mtime in the past (a future timestamp
        # would fall inside the grace window and be re-walked by design).
        st = directory.stat()
        os.utime(directory, ns=(st.st_atime_ns, time.time_ns() - 5_000_000_000))


def load_root_state_for_update(db, root: Path):
    from app.services.scan_state_service import load_root_state

    return load_root_state(db, project_id=1, root_path=str(root))


if __name__ == "__main__":
    unittest.main()
