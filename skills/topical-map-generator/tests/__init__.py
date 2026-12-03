"""Test package. Keep compiled files out of the skill folder: a .pyc records the absolute local path
and would ship inside a zip or plugin built from this folder."""
import importlib.util
import os
import sys

sys.dont_write_bytecode = True
try:  # this file was compiled before the line above ran; remove that one cached copy
    _pyc = importlib.util.cache_from_source(__file__)
    os.remove(_pyc)
    os.rmdir(os.path.dirname(_pyc))
except OSError:
    pass
