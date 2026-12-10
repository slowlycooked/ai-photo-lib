import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

# Make app importable from the alembic/ directory
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import settings  # noqa: E402
from app.database import Base  # noqa: E402
from app.models import photo  # noqa: F401, E402 — import so metadata is populated
from app.models import ai  # noqa: F401, E402
from app.models import semantic_index  # noqa: F401, E402 — Photo Understanding V3 index tables
from app.models import project  # noqa: F401, E402
from app.models import project_library_path  # noqa: F401, E402
from app.models import app_settings  # noqa: F401, E402
from app.models import face  # noqa: F401, E402
from app.models import location_cache  # noqa: F401, E402
from app.models import project_search_settings  # noqa: F401, E402
from app.models import derivative  # noqa: F401, E402
from app.models import project_task  # noqa: F401, E402
from app.models import user  # noqa: F401, E402
from app.models import tag_counts  # noqa: F401, E402
from app.models import self_person  # noqa: F401, E402

config = context.config

# Override the URL from env var
config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
