"""
A file whose copy into the library is over.

The worker waits 30 seconds for a file that was just written and does not say
how long it is (app/core/unfinished.py): a TS, an AVI, or the made-up bytes a
test puts in place of a film. Dated an hour back, it is taken at once.
"""
import os
import time


def finished(path):
    os.utime(path, (time.time() - 3600,) * 2)
    return path
