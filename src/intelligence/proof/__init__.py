"""Proof projections of Autobot's own records (B22, 2026-11-28).

A proof package under ``.verification/`` is a deterministic, rebuildable
projection of ``intelligence.db``, ``autobot.db`` and the content store.
Autobot's runtime never reads one back: the databases and the store remain
the truth. The exporters here take read-only handles and no mutation API;
the independent oracle that checks a package lives outside the package
(``verification/stewardship_oracle.py``) and imports none of this.
"""
