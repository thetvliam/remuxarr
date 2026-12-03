"""
The names each app module held when its import finished.

conftest's guard (_no_attribute_is_left_on_an_app_module) compares the
names in each app.* module after a test with the names before it. A module
the test imported for the first time has no "before", and four of the five
fixtures that left attributes behind imported their module inside the
fixture. A guard that skipped first imports missed all four whenever their
file ran alone: the first test's leak went unseen, and every later test
only rebound a name that by then already existed.

So a finder at the front of sys.meta_path wraps the loader of each app
module and records the module's names the moment its code has run. For a
module first imported during a test, that record is the "before".

This lives here rather than in conftest.py because conftest is imported
twice, as conftest and as tests.conftest: two finders with two records,
and the second, placed in front, would record into the copy the guard does
not read.
"""
import importlib.abc
import importlib.machinery
import sys

AT_IMPORT: dict[str, frozenset[str]] = {}


def is_app_module(name: str) -> bool:
    return name == "app" or name.startswith("app.")


class _RecordNamesAtImport(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if not is_app_module(fullname):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is None or spec.loader is None:
            return spec
        # A loader is made for each spec, so wrapping this one changes no
        # other module's import.
        run = spec.loader.exec_module

        def exec_module(module):
            run(module)
            AT_IMPORT[fullname] = frozenset(module.__dict__.copy())

        spec.loader.exec_module = exec_module
        return spec


def install() -> None:
    """Put the finder in front of the others, once per process."""
    if not any(isinstance(f, _RecordNamesAtImport) for f in sys.meta_path):
        sys.meta_path.insert(0, _RecordNamesAtImport())
