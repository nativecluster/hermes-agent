"""Hermes's command line for this person's Hermes on NativeCluster (bin/hermes).

The package's program, ``hermes`` beside this file, is what NativeCluster starts (nc_main.py); a
terminal of the person's gets this instead, Hermes's own ``hermes`` command, run as the package
runs Hermes: its source and NativeCluster's kit first on the path. A terminal's process holds none
of what the host gave Hermes's own (its credential arrives on that process's stdin alone), so what
needs the host from here says so (hermes_cli/cron.py: changing a scheduled job).
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "src"), os.path.join(HERE, "vendor")]

from hermes_cli.main import main

if __name__ == "__main__":
    sys.exit(main())
