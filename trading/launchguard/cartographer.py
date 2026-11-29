"""CARTOGRAPHER: decide which wallets are really one operator.

Links: common funding source, direct token transfers, purchases bundled in the
same transaction, and co-buys in the launch slot."""
from __future__ import annotations

from collections import defaultdict

from .models import Cluster
from .scanner import Analysis


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def clusters(a: Analysis, min_wallets: int = 2) -> list:
    uf, why = _UF(), defaultdict(set)

    def link(x, y, reason):
        if x == y or x in a.pools or y in a.pools:
            return
        uf.union(x, y)
        why[x].add(reason)
        why[y].add(reason)

    # 1. common funding source (and funder == another holder)
    by_funder = defaultdict(list)
    for w, f in a.funders.items():
        if w in a.holders and f:
            by_funder[f].append(w)
            if f in a.holders:
                link(w, f, "funded_by_holder")
    for f, ws in by_funder.items():
        for w in ws[1:]:
            link(ws[0], w, "common_funder")

    # 2/3. same transaction: direct transfers and bundled buys
    by_sig = defaultdict(list)
    for m in a.moves:
        if m.kind != "pool":
            by_sig[m.sig].append(m)
    for ms in by_sig.values():
        outs = [m for m in ms if m.kind == "transfer_out"]
        ins = [m for m in ms if m.kind == "transfer_in"]
        for o in outs:
            for i in ins:
                link(o.wallet, i.wallet, "direct_transfer")
        buyers = [m.wallet for m in ms if m.kind == "buy"]
        for w in buyers[1:]:
            link(buyers[0], w, "bundled_buy")

    # 4. co-buys in the launch slot
    if a.launch_slot is not None:
        slot_buyers = []
        for m in a.moves:
            if m.kind == "buy" and m.slot == a.launch_slot and m.wallet not in slot_buyers:
                slot_buyers.append(m.wallet)
        for w in slot_buyers[1:]:
            link(slot_buyers[0], w, "launch_slot_cobuy")

    groups = defaultdict(list)
    for w in a.holders:
        if w in uf.p:
            groups[uf.find(w)].append(w)
    out = []
    for ws in groups.values():
        if len(ws) < min_wallets:
            continue
        pct = sum(a.holders[w].pct_supply for w in ws)
        reasons = sorted(set().union(*(why[w] for w in ws)))
        out.append(Cluster(id=0, wallets=sorted(ws, key=lambda w: -a.holders[w].balance),
                           pct_supply=pct, reasons=reasons))
    out.sort(key=lambda c: -c.pct_supply)
    for i, c in enumerate(out, 1):
        c.id = i
        for w in c.wallets:
            a.holders[w].cluster = i
    return out
