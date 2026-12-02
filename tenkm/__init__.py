"""tenkm: the 10km agent loop library.

Modules:
  msm        the loop state machine, one transaction per call
  config     loop settings: defaults.env, loop.env, config.json, the environment
  gitutil    git helpers
  sessions   session creation and removal (records, branches, worktrees)
  launchers  how agents are started, checked and stopped
  notify     operator notifications
  dispatch   one Dispatcher pass
  status     the status report
  version    10km's version and code revision
"""
import sys

if sys.version_info < (3, 9):
    sys.exit(f"10km needs Python 3.9 or later; this is {sys.version.split()[0]} "
             f"({sys.executable})")

# R396, R398: the version being worked on, or released at the tag v<this> with its
# CHANGELOG.md section. docs/contributing.md, "Releases".
__version__ = "0.2.3"
