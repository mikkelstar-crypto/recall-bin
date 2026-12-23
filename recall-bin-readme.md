# recall-bin

Release builds of **recall** (session recall for Claude Code). One file, `recall.pyz`, runs with
Python >= 3.11. The source is private; this repository holds this readme, the releases
and one hook script, `cloud_idle_compact.py` (below).

## Install

    curl -fsSLo recall.pyz https://github.com/mikkelstar-crypto/recall-bin/releases/latest/download/recall.pyz
    python3 recall.pyz --version

A specific version: `.../releases/download/v1.0.0/recall.pyz`.

## Versions

Every release here has the same version, tag and changelog section as the private source repo:
`recall --version` prints it, and the release notes are the changelog entry. 1.0.0 (2026-11-06)
is the first official release; 0.3.0–0.5.2 are the earlier development builds.

## cloud_idle_compact.py

Compacts an idle Claude Code cloud session after 45 minutes, before its one-hour prompt cache expires. In a cloud
environment's setup script:

    curl -fsSL -o /tmp/cloud_idle_compact.py https://raw.githubusercontent.com/mikkelstar-crypto/recall-bin/main/cloud_idle_compact.py && python3 /tmp/cloud_idle_compact.py install || true
