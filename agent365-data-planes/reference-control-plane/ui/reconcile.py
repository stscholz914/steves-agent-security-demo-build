"""Reconcile the approved-agent list against the estate the planes delivered.

Pure functions: give them the estate rows (ui/estate.py) and the approved rows, get findings back. Nothing here reads a
database, so the same logic is tested offline (estate/selftest.py) and run by the API.

Finding kinds, in the order a reviewer usually cares about:
  shadow             in the estate, not on the list. High when it was active in the last 7 days or is enabled.
  revoked-active     the list says revoked or retired, the agent is still enabled or active.
  pending-active     on the list as pending, already running.
  blueprint-mismatch same agent identity, different blueprint than the list says (not the code that was approved).
  id-mismatch        the name is on the list with a different agent identity (re-created, or the wrong ID was recorded).
  owner-mismatch     the registry's owners do not include the listed owner.
  sponsor-mismatch   the registry's sponsors do not include the listed sponsor.
  not-found          approved on the list, nowhere in the estate (never created, or in a system not connected).
  approved-deleted   approved on the list, and the identity was removed from the directory (an Entra removal record exists).
  approved-disabled  approved on the list, but the identity is disabled or the package blocked.
  name-mismatch      same identity, a different display name.
  platform-mismatch  same identity, a different platform.
  unverified         the list names an owner or sponsor and the registry could not provide any to compare.
"""
import datetime as dt

ACTIVE_STATUS = {"approved", "conditional"}
SHOULD_NOT_RUN = {"revoked", "retired"}
RECENT_DAYS = 7
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


def _norm(v):
    return (v or "").strip().casefold()


def _recent(estate_row, now, days=RECENT_DAYS):
    last = estate_row.get("last_activity")
    if not last:
        return False
    if isinstance(last, str):
        last = dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
    return (now - last) <= dt.timedelta(days=days)


def _person_ok(listed, people):
    """True when any listed person (separated by ; or ,) is one of the registry's people by object ID, user name or display name."""
    wanted = {_norm(x) for x in str(listed).replace(",", ";").split(";") if x.strip()}
    have = {_norm(v) for p in people for v in (p.get("id"), p.get("upn"), p.get("name")) if v}
    return bool(wanted & have)


def _people_text(people):
    return "; ".join(sorted(p.get("upn") or p.get("name") or p.get("id") or "?" for p in people)) or "(none)"


def reconcile(estate, approved, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    by_id = {e["agent_id"].lower(): e for e in estate if e.get("agent_id")}
    by_alias = {}
    for e in estate:
        for a in e.get("aliases") or []:
            by_alias.setdefault(a, []).append(e)
    matched, findings = set(), []

    def add(kind, severity, row, est, message, **detail):
        findings.append({"kind": kind, "severity": severity, "agent_id": (est or {}).get("agent_id") or (row or {}).get("agent_id"),
                         "name": (row or {}).get("name") or (est or {}).get("name"), "listed": bool(row), "inEstate": bool(est),
                         "message": message, "detail": detail or None})

    for row in approved:
        status = _norm(row.get("approval_status"))
        rid = _norm(row.get("agent_id"))
        est = by_id.get(rid) if rid else None
        by_name = False
        if not est:
            candidates = [c for c in by_alias.get(_norm(row.get("name")), []) if c["key"] not in matched]
            if candidates:
                est, by_name = candidates[0], True
        if not est:
            if status in ACTIVE_STATUS:
                add("not-found", "medium", row, None, f"{row['name']} is {status} on the list but no plane has seen it.")
            continue
        matched.add(est["key"])
        if est["state"] == "deleted":
            if status in ACTIVE_STATUS:
                add("approved-deleted", "medium", row, est, f"{row['name']} is {status} on the list but its identity was removed from the directory.",
                    deletedAt=est.get("deletedAt"))
            continue
        if by_name and rid and est.get("agent_id") and est["agent_id"].lower() != rid:
            add("id-mismatch", "high", row, est, f"{row['name']} is listed with agent identity {row['agent_id']}, the registry has it as {est['agent_id']}.",
                listed=row["agent_id"], observed=est["agent_id"])
        if not _norm(row.get("name")) in est["aliases"]:
            add("name-mismatch", "low", row, est, f"Listed as '{row['name']}', named '{est['name']}' in the registry.", listed=row["name"], observed=est["name"])
        if row.get("blueprint_id") and est.get("blueprint_id") and _norm(row["blueprint_id"]) != _norm(est["blueprint_id"]):
            add("blueprint-mismatch", "high", row, est, f"{est['name']} runs from blueprint {est['blueprint_id']}, the list approved {row['blueprint_id']}.",
                listed=row["blueprint_id"], observed=est["blueprint_id"])
        if row.get("platform") and est.get("platform") and _norm(row["platform"]) not in _norm(est["platform"]) and _norm(est["platform"]) not in _norm(row["platform"]):
            add("platform-mismatch", "low", row, est, f"Listed on {row['platform']}, found on {est['platform']}.", listed=row["platform"], observed=est["platform"])
        for field, key in (("owner", "owners"), ("sponsor", "sponsors")):
            listed = (row.get(field) or "").strip()
            if not listed:
                continue
            people = est.get(key)
            if people is None or (not people and key == "sponsors" and est["kind"] != "agent-identity"):
                add("unverified", "info", row, est, f"The list names {listed} as {field}; the registry gave no {field} to compare.", field=field, listed=listed)
            elif not _person_ok(listed, people):
                add(f"{field}-mismatch", "medium", row, est, f"{est['name']}: the list says {field} is {listed}, the registry says {_people_text(people)}.",
                    listed=listed, observed=_people_text(people))
        running = est["state"] not in ("disabled", "blocked")
        if status in ACTIVE_STATUS and not running:
            add("approved-disabled", "low", row, est, f"{est['name']} is {status} on the list but is {est['state']} in the registry.", state=est["state"])
        elif status in SHOULD_NOT_RUN and (running and est["state"] != "unknown" or _recent(est, now)):
            sev = "high" if _recent(est, now) else "medium"
            add("revoked-active", sev, row, est, f"{est['name']} is {status} on the list but is {est['state']}"
                + (" and was active in the last 7 days." if _recent(est, now) else "."), state=est["state"], lastActivity=est.get("last_activity"))
        elif status == "pending" and (running and est["state"] != "unknown" or _recent(est, now)):
            add("pending-active", "high" if _recent(est, now) else "medium", row, est, f"{est['name']} is pending approval but already exists and is {est['state']}.", state=est["state"])

    for est in estate:
        if est["key"] in matched or est["state"] == "deleted":
            continue        # a removed agent is no longer a shadow agent
        recent = _recent(est, now)
        sev = "high" if recent else ("medium" if est["state"] not in ("disabled", "blocked") else "low")
        add("shadow", sev, None, est, f"{est['name']} ({est['kind']}, {est['state']}) is not on the approved list"
            + (" and was active in the last 7 days." if recent else "."), agentKind=est["kind"], state=est["state"], lastActivity=est.get("last_activity"),
            sources=est.get("sources"))
    findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["kind"], f["name"] or ""))
    counts = {}
    for f in findings:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    clean = len(matched) - len({(f["agent_id"] or f["name"]) for f in findings if f["listed"] and f["inEstate"] and f["kind"] != "unverified"})
    return {"estateAgents": len(estate), "listRows": len(approved), "matched": len(matched), "matchedClean": max(clean, 0),
            "counts": counts, "findings": findings}
