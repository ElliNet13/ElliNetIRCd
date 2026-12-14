"""Finding plugins on disk."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import pkgutil
from collections.abc import Iterable
from pathlib import Path
from types import ModuleType

from ellinetircd.plugins.types import Language, Plugin, PluginRequirementError

logger = logging.getLogger(__name__)

CORE_PACKAGE = "ellinetircd.core_plugins"
TEST_PACKAGE = "ellinetircd.test_plugins"


def _hidden(path: Path, root: Path) -> bool:
    """A leading underscore in the name of the file or of any folder above it means: skip."""
    return any(part.startswith("_") for part in path.relative_to(root).parts)


def package_directory(package_name: str) -> Path | None:
    """The folder of an importable package, so its non-Python plugin files can be found too."""
    try:
        package = importlib.import_module(package_name)
    except ImportError:
        return None
    paths = list(getattr(package, "__path__", []))
    return Path(paths[0]) if paths else None


def modules_in_package(package_name: str) -> list[ModuleType]:
    """Import every module of a package, subfolders need an ``__init__.py`` to be searched."""
    modules: list[ModuleType] = []
    try:
        package = importlib.import_module(package_name)
    except ImportError:
        return modules
    for info in pkgutil.walk_packages(getattr(package, "__path__", []), prefix=f"{package_name}."):
        relative = info.name[len(package_name) + 1 :].split(".")
        if info.ispkg or any(part.startswith("_") for part in relative):
            continue
        try:
            modules.append(importlib.import_module(info.name))
        except Exception:
            logger.exception("Failed to import plugin %s", info.name)
    return modules


def modules_in_directory(directory: Path) -> list[ModuleType]:
    """Import every ``.py`` file under a folder that is not a package."""
    modules: list[ModuleType] = []
    if not directory.is_dir():
        return modules
    for path in sorted(directory.rglob("*.py")):
        if _hidden(path, directory):
            continue
        # The whole relative path is in the name so foo/test.py and bar/test.py do not collide
        parts = path.relative_to(directory).with_suffix("").parts
        name = "_external_plugin_{}_{}".format(directory.resolve().name, "_".join(parts))
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception:
            logger.exception("Failed to import plugin %s", path)
            continue
        modules.append(module)
    return modules


def plugins_from_modules(modules: Iterable[ModuleType]) -> list[Plugin]:
    plugins: list[Plugin] = []
    for module in modules:
        try:
            plugins.append(Plugin.from_module(module))
        except PluginRequirementError as exc:
            logger.error("Skipping invalid plugin: %s", exc)
    return plugins


def plugins_from_other_files(directory: Path, languages: list[Language]) -> list[Plugin]:
    """Plugins written in another language: files whose extension a registered Language claims."""
    found: list[Plugin] = []
    if not directory.is_dir() or not languages:
        return found
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.suffix == ".py" or _hidden(path, directory):
            continue
        language = next((language for language in languages if language.check(path.suffix)), None)
        if language is None:
            logger.debug("No language claims %s, skipping.", path)
            continue
        try:
            found.append(language.create_plugin(path.read_text(encoding="utf-8"), str(path)))
        except Exception:
            logger.exception("Failed to load plugin %s", path)
    return found
