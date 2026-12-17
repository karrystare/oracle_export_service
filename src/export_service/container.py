"""Composition root: the only place that knows which concrete adapter backs each port."""

from dataclasses import dataclass

from export_service.adapters.runtime.environment import RuntimePaths
from export_service.adapters.sqlite.database import Database
from export_service.config import Settings


@dataclass
class Container:
    settings: Settings
    paths: RuntimePaths
    database: Database


def build_container(settings: Settings) -> Container:
    paths = RuntimePaths.under(settings.var_dir)
    return Container(
        settings=settings,
        paths=paths,
        database=Database(paths.database_file),
    )
