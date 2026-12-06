"""Tests for the package's __init__.py: the public API and library logging etiquette"""

import json
import logging
import os
import subprocess
import sys

import markethistorydb

# Seconds the child interpreter may take, well within the time limit of a unit test, so that a
# hanging child fails this test alone
_CHILD_TIMEOUT_IN_SECS = 20
# Imports the package after installing recorders for what CLIENT-S02 rules out, and prints what
# they recorded as JSON: the connections made, the files opened for writing, and every read of
# an environment variable, with the module that read it. psycopg and the QuestDB client connect
# from native code, which the audit hook doesn't see, so their entry points are replaced by
# stand-ins that record the call, as in the fixture no_database_connection of the unit tests.
_SCRIPT_RECORDING_THE_IMPORT = """
import json, os, sys

recorded = {"connections": [], "writes": [], "reads": []}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC

def _record_event(event, args):
    if event == "socket.connect":
        recorded["connections"].append(repr(args[1]))
    elif event == "open" and (args[2] & _WRITE_FLAGS or any(c in (args[1] or "") for c in "wax+")):
        recorded["writes"].append(str(args[0]))

class _RecordingEnviron(type(os.environ)):
    def __getitem__(self, name):
        # The reader is the first caller outside os.getenv and Mapping.get, whose module names
        # itself collections.abc
        frame = sys._getframe(1)
        while frame is not None and frame.f_globals.get("__name__") in ("os", "_collections_abc", "collections.abc"):
            frame = frame.f_back
        recorded["reads"].append([name, frame.f_globals.get("__name__") if frame else None])
        return super().__getitem__(name)

environ = os.environ
os.environ = _RecordingEnviron(environ._data, environ.encodekey, environ.decodekey,
                               environ.encodevalue, environ.decodevalue)
sys.addaudithook(_record_event)

def _recording(name):
    def record_connection(*args, **kwargs):
        recorded["connections"].append(name)
    return record_connection

class _RecordingSender:
    __init__ = _recording("questdb.Sender")
    from_conf = staticmethod(_recording("questdb.Sender.from_conf"))

import psycopg, questdb
psycopg.connect = _recording("psycopg.connect")
questdb.Sender = _RecordingSender
import markethistorydb
print(json.dumps(recorded))
"""


def test_the_public_api_is_importable_from_the_package():
    from markethistorydb import Client, Config, MarketHistoryDbError, SymbolStatus, TimeFrame
    assert all((Client, Config, MarketHistoryDbError, SymbolStatus, TimeFrame))

def test_importing_the_package_reads_no_variable_connects_nowhere_and_writes_nothing(tmp_path):
    environment = {name: value for name, value in os.environ.items()
                   if not name.startswith(("QUESTDB_", "EODHD_"))}
    # -B keeps the import from writing bytecode caches, which would count as files written
    completed = subprocess.run([sys.executable, "-B", "-c", _SCRIPT_RECORDING_THE_IMPORT], cwd=tmp_path,
                               env=environment, capture_output=True, text=True, check=False,
                               timeout=_CHILD_TIMEOUT_IN_SECS)
    assert completed.returncode == 0, completed.stderr
    recorded = json.loads(completed.stdout)
    assert [read for read in recorded["reads"] if (read[1] or "").startswith("markethistorydb")] == []
    assert [read for read in recorded["reads"] if read[0].startswith(("QUESTDB_", "EODHD_"))] == []
    assert recorded["connections"] == [] and recorded["writes"] == []
    assert list(tmp_path.iterdir()) == []

def test_the_package_only_adds_a_null_handler_and_leaves_the_rest_to_the_application():
    handlers = logging.getLogger(markethistorydb.__name__).handlers
    assert [type(handler) for handler in handlers] == [logging.NullHandler]
