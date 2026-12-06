"""
What each app module held when its import finished.

conftest's guard (_app_modules_are_left_as_the_test_found_them) compares
each app.* module after a test with the same module before it. A module
the test imported for the first time has no "before", and four of the five
fixtures that left attributes behind imported their module inside the
fixture. A guard that skipped first imports missed all four whenever their
file ran alone: the first test's leak went unseen, and every later test
only rebound a name that by then already existed.

So a finder at the front of sys.meta_path wraps the loader of each app
module and records the module's state (state_of) the moment its code has
run. For a module first imported during a test, that record is the
"before". A reload runs the module's code again in the same module object
and keeps the first record: test_schema_migration reloads
app.database.session and puts every name back through monkeypatch, which
a record of the reload would count as 34 names rebound.

An import is never undone, and neither is what it does to other
modules. app.main registers the log handler with the root logger
as it is imported, through log_handler.get_handler(), which binds
log_handler._handler; seven files that first import app.main inside a
test, when they run on their own, failed the guard for it, and putting it
back would leave the logs route reading a handler nothing writes to. So
the wrapper also compares every other app module before and after the
module's code runs, and records in SET_BY_IMPORT what the import changed.
The guard takes those values as the "before" for the test in which the
import happened.

This lives here rather than in conftest.py because conftest is imported
twice, as conftest and as tests.conftest: two finders with two records,
and the second, placed in front, would record into the copy the guard does
not read.
"""
import collections
import importlib.abc
import importlib.machinery
import sys

# Containers whose contents the guard compares. Not frozenset or tuple,
# which cannot change in place, and not objects with attributes of their
# own: what an object holds is that object's business, and comparing it
# would mean deciding how deep to go.
CONTAINERS = (set, dict, list, collections.deque)

AT_IMPORT: dict[str, dict[str, tuple]] = {}
# The module object each record in AT_IMPORT was made from, to tell a
# reload (the same object) from a first import.
_RECORDED_FROM: dict[str, object] = {}
# (module name, attribute) -> state, for what an app module's import did to
# the other app modules, those it imported included. The guard empties it
# as each test starts.
SET_BY_IMPORT: dict[tuple[str, str], tuple] = {}


def is_app_module(name: str) -> bool:
    return name == "app" or name.startswith("app.")


def state_of(module) -> dict[str, tuple]:
    """
    Each name in the module, with the object it holds and, for a set, dict,
    list or deque, a shallow copy of its contents (None for anything else).

    The namespace is copied in one step first: a worker thread a test left
    running can bind a name while this reads.
    """
    return {name: (value, value.copy() if isinstance(value, CONTAINERS) else None)
            for name, value in module.__dict__.copy().items()}


def _imported_app_modules():
    return [(name, module) for name, module in list(sys.modules.items())
            if module is not None and is_app_module(name)]


def _changed(then: dict[str, tuple], module) -> dict[str, tuple]:
    """The names in module now that are new or hold another object than in
    then, with their state."""
    now = state_of(module)
    return {attr: state for attr, state in now.items()
            if attr not in then or then[attr][0] is not state[0]}


class _RecordStateAtImport(importlib.abc.MetaPathFinder):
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
            first = _RECORDED_FROM.get(fullname) is not module
            before = {name: state_of(m) for name, m in _imported_app_modules()
                      if m is not module}
            run(module)
            if first:
                AT_IMPORT[fullname] = state_of(module)
                _RECORDED_FROM[fullname] = module
            # Modules this import brought in are compared with their own
            # record, made when their code finished: app.main imports
            # log_handler and only then calls get_handler().
            for name, other in _imported_app_modules():
                then = before.get(name, AT_IMPORT.get(name))
                if other is module or then is None:
                    continue
                for attr, state in _changed(then, other).items():
                    SET_BY_IMPORT[(name, attr)] = state

        spec.loader.exec_module = exec_module
        return spec


def install() -> None:
    """Put the finder in front of the others, once per process."""
    if not any(isinstance(f, _RecordStateAtImport) for f in sys.meta_path):
        sys.meta_path.insert(0, _RecordStateAtImport())
