# mtv 0.1 golden files

Copied unchanged from mtv's `tests/golden/` at mtv commit
`72234c62355c5644565de0c0ca64d09b1d123559` ("Golden files: mtv 0.1's read outputs
on every fixture loop"; mtv `mtv/data.py` there is identical to tag `v0.1.0`).

Each `<fixture>/<tool>[-<arg>].json` is what mtv 0.1's `mtv/data.py` returns for
that read tool on the fixture loop of `tests/mtvfixtures.py` (mtv's
`tests/fixtures.py`), made by mtv's `tests/golden/generate.py`: time frozen at
2026-11-23T00:00:00Z, `TZ=EST5EDT,M3.2.0,M11.1.0`, output passed through its
`normalise()`. `tests/test_loopdata.py` checks 10km's read tools against them
under the same conditions (M41).

Don't edit these files here. They change only with mtv's, in a Planner or Curator
commit that says which difference from mtv 0.1 is intended and why.
