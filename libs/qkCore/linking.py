# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""0.45.3 Light linking in the light model (Plan 0.45, AI concept 3.3) -- pure computation.

Octane for Modo: each light has a light pass ID (`oc_lightPassId`, 1..20),
each mesh a mask per ID (`oc_meshLightPassMaskID_1` .. `_20`, plus `_s`
sun and `_e` environment; default all 1). A light lights a mesh only
if that mesh's mask is on for the light's ID.

The kit: a light gets `link = {"mode": "only"|"exclude", "meshes": [...]}`.
Kit lights with the same reach share an ID; the masks of that ID
match exactly their reach. Foreign lights (not from the kit) keep their
ID, and the kit does not touch the masks of their IDs (existing schemes, e.g.
Quira: ID 8 only light shapers). Kit lights without a link stay on their ID unless
it now belongs to a link group -- then they move to an ID that reaches everything.
"""

MAX_ID = 20
ALL_PREF = 1          # preferred ID for "reaches everything"


def mask_chan(k):
    return "oc_meshLightPassMaskID_%d" % int(k)


def reach_of(spec, meshes):
    """Set of meshes a light reaches, or None (= all)."""
    allm = set(meshes)
    if not spec:
        return None
    mode = spec.get("mode")
    sel = set(spec.get("meshes") or ()) & allm
    if mode == "only":
        r = sel
    elif mode == "exclude":
        r = allm - sel
    else:
        return None
    return None if r == allm else frozenset(r)


def _hits_all(masks, meshes, k):
    return all(int((masks.get(m) or {}).get(k, 1)) == 1 for m in meshes)


def plan(lights, meshes, masks, prev_link_ids=()):
    """lights: [{"id", "kit": bool, "pid": int, "link": spec|None}],
    meshes: [mesh ident] (product, without kit parts), masks: {mesh: {k: 0/1}}
    (missing = 1), prev_link_ids: IDs the kit last used for links.
    Returns {"pids": {light: new ID}, "masks": {mesh: {k: v}}, "link_ids": [...],
    "groups": [(ID, [lights], [meshes])], "errors": [...]} -- changes only."""
    meshes = list(meshes)
    allm = set(meshes)
    pid = {L["id"]: int(L.get("pid") or 1) for L in lights}
    users = {}
    for L in lights:
        users.setdefault(pid[L["id"]], []).append(L["id"])
    foreign = {pid[L["id"]] for L in lights if not L.get("kit")}
    groups = {}
    unlinked = []
    for L in lights:
        if not L.get("kit"):
            continue
        r = reach_of(L.get("link"), meshes)
        if r is None:
            unlinked.append(L["id"])
        else:
            groups.setdefault(r, []).append(L["id"])
    errors = []
    used = set(foreign)
    assigned = {}
    order = sorted(groups.items(), key=lambda kv: (-len(kv[1]), sorted(kv[1])))
    unl_pids = {pid[i] for i in unlinked}
    for reach, members in order:
        mem = set(members)
        cands = sorted(p for p in {pid[i] for i in members}
                       if set(users.get(p, ())) <= mem and p not in used and 2 <= p <= MAX_ID)
        # never ID 1: new lights (Octane default 1) would otherwise get the restriction too
        k = cands[0] if cands else None
        if k is None:
            free = [p for p in range(MAX_ID, 1, -1) if p not in used and p not in unl_pids and p not in users]
            if not free:
                free = [p for p in range(MAX_ID, 1, -1) if p not in used and p not in unl_pids]
            k = free[0] if free else None
        if k is None:
            errors.append("no free light pass ID for %s" % ", ".join(sorted(members)))
            continue
        used.add(k)
        assigned[reach] = k
    new_pid = {}
    for reach, k in assigned.items():
        for i in groups[reach]:
            if pid[i] != k:
                new_pid[i] = k
    out_masks = {}

    def want(m, k, v):
        cur = int((masks.get(m) or {}).get(k, 1))
        if cur != int(v):
            out_masks.setdefault(m, {})[k] = int(v)
    for reach, k in assigned.items():
        for m in meshes:
            want(m, k, 1 if m in reach else 0)
    link_ids = set(assigned.values())
    # freed link IDs: everything back on (only where no foreign light uses them)
    for k in set(prev_link_ids) - link_ids:
        if k in foreign:
            continue
        for m in meshes:
            want(m, k, 1)
    # kit lights without link: their ID must not belong to a group and must reach everything
    def eff(m, k):
        return int(out_masks.get(m, {}).get(k, (masks.get(m) or {}).get(k, 1)))
    all_id = None
    for k in [ALL_PREF] + list(range(2, MAX_ID + 1)):
        if k in link_ids:
            continue
        if all(eff(m, k) == 1 for m in meshes):
            all_id = k
            break
    for i in unlinked:
        p = pid[i]
        if p in link_ids or (p not in foreign and not all(eff(m, p) == 1 for m in meshes)):
            if all_id is None:
                errors.append("no light pass ID that reaches everything for %s" % i)
                continue
            new_pid[i] = all_id
    grp = [(k, sorted(groups[r]), sorted(r)) for r, k in sorted(assigned.items(), key=lambda kv: kv[1])]
    return {"pids": new_pid, "masks": out_masks, "link_ids": sorted(link_ids), "groups": grp, "errors": errors}


def reaches(lights, meshes, masks):
    """{light: [meshes it reaches]} -- for describe and the display."""
    out = {}
    for L in lights:
        k = int(L.get("pid") or 1)
        out[L["id"]] = [m for m in meshes if int((masks.get(m) or {}).get(k, 1)) == 1]
    return out
