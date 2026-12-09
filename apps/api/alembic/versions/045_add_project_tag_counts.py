"""precomputed project tag counts with dirty-marking triggers

Revision ID: 045_add_project_tag_counts
Revises: 044_add_scan_fingerprints
Create Date: 2026-12-01

Why
---
``GET /projects/{id}/tags`` used to aggregate every tag of every analysed photo
on demand (6x unnest + COUNT(DISTINCT) + window ranking over the whole project).
On the production library that took 50-75s and was CPU-bound, so the page was
unusable and the on-demand cache could not keep up because the search cache
epoch it keyed on is bumped after every single AI job.

What
----
- ``project_tag_counts``: derived table, one row per (project, category, tag)
  with the number of non-deleted photos carrying that tag. Rebuilt by
  ``app.services.project_tag_counts_service``; never edited by hand.
  ``tag`` uses the "C" collation so the top-N index and fallback sorts compare
  bytes instead of going through strcoll on every tie.
- ``project_tag_count_state``: per-project ``dirty_epoch`` / ``built_epoch``
  bookkeeping. Counts are stale whenever the two differ.
- Statement-level triggers on ``photos`` and ``photo_ai_analysis`` bump
  ``dirty_epoch`` for every affected project. Triggers are used instead of
  application hooks because tag counts are affected by many write paths (AI
  re-analysis delete+insert, quarantine move/restore, cleanup, scan prune,
  bulk reindex) and a missed hook would silently leave counts wrong forever.

Downgrade drops everything; the source data is untouched.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "045_add_project_tag_counts"
down_revision: Union[str, None] = "044_add_scan_fingerprints"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_BUMP_FUNCTION = """
CREATE OR REPLACE FUNCTION ai_photo_bump_tag_count_dirty() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  -- Only bump projects that still exist: cascaded deletes during
  -- ``DELETE FROM projects`` fire the photo triggers after the project row is
  -- gone, and inserting a state row for it would violate the FK.
  INSERT INTO project_tag_count_state AS st (project_id, dirty_epoch)
  SELECT changed_rows.project_id, 1
  FROM changed_rows
  WHERE changed_rows.project_id IN (SELECT id FROM projects)
  GROUP BY changed_rows.project_id
  ON CONFLICT (project_id) DO UPDATE SET dirty_epoch = st.dirty_epoch + 1;
  RETURN NULL;
END;
$$
"""

_BUMP_MOVED_FUNCTION = """
CREATE OR REPLACE FUNCTION ai_photo_bump_tag_count_dirty_moved() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO project_tag_count_state AS st (project_id, dirty_epoch)
  SELECT project_id, 1
  FROM (
    SELECT project_id FROM changed_rows
    UNION ALL
    SELECT project_id FROM previous_rows
  ) AS affected
  WHERE project_id IN (SELECT id FROM projects)
  GROUP BY project_id
  ON CONFLICT (project_id) DO UPDATE SET dirty_epoch = st.dirty_epoch + 1;
  RETURN NULL;
END;
$$
"""


def upgrade() -> None:
    op.create_table(
        "project_tag_counts",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("tag", sa.Text(collation="C"), nullable=False),
        sa.Column("cnt", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.TIMESTAMP(), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("project_id", "category", "tag", name="pk_project_tag_counts"),
    )
    op.create_index(
        "ix_project_tag_counts_top",
        "project_tag_counts",
        ["project_id", "category", sa.text("cnt DESC"), "tag"],
        unique=False,
    )

    op.create_table(
        "project_tag_count_state",
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("dirty_epoch", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("built_epoch", sa.BigInteger(), server_default="-1", nullable=False),
        sa.Column("built_at", sa.TIMESTAMP(), nullable=True),
        sa.Column("built_duration_ms", sa.Integer(), nullable=True),
        sa.Column("built_row_count", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("project_id", name="pk_project_tag_count_state"),
    )

    op.execute(_BUMP_FUNCTION)
    op.execute(_BUMP_MOVED_FUNCTION)

    # photos: insert, hard delete, any update (soft delete/restore flips
    # deleted_at; project moves change project_id). PostgreSQL does not allow
    # transition tables together with ``UPDATE OF <columns>``, so the UPDATE
    # trigger is unconditional — it only bumps an integer, and the API rate
    # limits background rebuilds anyway.
    op.execute(
        """
        CREATE TRIGGER trg_photos_tag_count_dirty_ins
        AFTER INSERT ON photos
        REFERENCING NEW TABLE AS changed_rows
        FOR EACH STATEMENT EXECUTE FUNCTION ai_photo_bump_tag_count_dirty()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_photos_tag_count_dirty_upd
        AFTER UPDATE ON photos
        REFERENCING NEW TABLE AS changed_rows OLD TABLE AS previous_rows
        FOR EACH STATEMENT EXECUTE FUNCTION ai_photo_bump_tag_count_dirty_moved()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_photos_tag_count_dirty_del
        AFTER DELETE ON photos
        REFERENCING OLD TABLE AS changed_rows
        FOR EACH STATEMENT EXECUTE FUNCTION ai_photo_bump_tag_count_dirty()
        """
    )

    # photo_ai_analysis: insert (new analysis), delete (re-analysis/cleanup),
    # any update (tag arrays, project/photo re-assignment). See note above on
    # why the UPDATE trigger is not column-scoped.
    op.execute(
        """
        CREATE TRIGGER trg_paa_tag_count_dirty_ins
        AFTER INSERT ON photo_ai_analysis
        REFERENCING NEW TABLE AS changed_rows
        FOR EACH STATEMENT EXECUTE FUNCTION ai_photo_bump_tag_count_dirty()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_paa_tag_count_dirty_upd
        AFTER UPDATE ON photo_ai_analysis
        REFERENCING NEW TABLE AS changed_rows OLD TABLE AS previous_rows
        FOR EACH STATEMENT EXECUTE FUNCTION ai_photo_bump_tag_count_dirty_moved()
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_paa_tag_count_dirty_del
        AFTER DELETE ON photo_ai_analysis
        REFERENCING OLD TABLE AS changed_rows
        FOR EACH STATEMENT EXECUTE FUNCTION ai_photo_bump_tag_count_dirty()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_paa_tag_count_dirty_del ON photo_ai_analysis")
    op.execute("DROP TRIGGER IF EXISTS trg_paa_tag_count_dirty_upd ON photo_ai_analysis")
    op.execute("DROP TRIGGER IF EXISTS trg_paa_tag_count_dirty_ins ON photo_ai_analysis")
    op.execute("DROP TRIGGER IF EXISTS trg_photos_tag_count_dirty_del ON photos")
    op.execute("DROP TRIGGER IF EXISTS trg_photos_tag_count_dirty_upd ON photos")
    op.execute("DROP TRIGGER IF EXISTS trg_photos_tag_count_dirty_ins ON photos")
    op.execute("DROP FUNCTION IF EXISTS ai_photo_bump_tag_count_dirty_moved()")
    op.execute("DROP FUNCTION IF EXISTS ai_photo_bump_tag_count_dirty()")
    op.drop_table("project_tag_count_state")
    op.drop_index("ix_project_tag_counts_top", table_name="project_tag_counts")
    op.drop_table("project_tag_counts")
