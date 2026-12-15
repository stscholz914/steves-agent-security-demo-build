# Approved-agent list and reconciliation

The control plane compares two things: what the **planes delivered** (the estate) and what the organization **says is approved** (the list). The list stands in for the registry and approval platform. Differences are findings.

| File | What it is |
|---|---|
| `approved-agents.sample.csv` | The list format, filled with invented agents and deliberate mistakes |
| `expected-findings.sample.json` | The findings the reconciliation must report for that list (the answer key) |
| `sample-estate.json` | The invented estate the sample list was made from (same shape as `GET /api/estate`) |
| `make_approved_list.py` | Builds a list with deliberate mistakes from any estate, and the matching answer key |
| `selftest.py` | Runs the reconciliation on the sample with no database and no tenant: `python estate/selftest.py` |
| `live-shadow-test.py` | Creates a real new agent identity that is not on the list, optionally signs it in, and times when each plane and the reconciliation show it ([`../STAGE-D.md`](../STAGE-D.md)) |

The code that does the work is in [`../ui/estate.py`](../ui/estate.py) (what exists) and [`../ui/reconcile.py`](../ui/reconcile.py) (the comparison).

## The list format

CSV with a header: `agent_id, name, blueprint_id, platform, owner, sponsor, approval_status, notes`.

- `agent_id` is the Entra agent identity object ID. Leave it empty for an agent that has none (a local agent, or a package that has no identity yet); it is then matched by name.
- `approval_status` is one of `approved`, `conditional`, `pending`, `revoked`, `retired`.
- `owner` and `sponsor` can be an object ID, a user principal name or a display name. Several people can be separated by `;`. Leave them empty when you do not want them checked.

## What it reports

| Finding | Meaning |
|---|---|
| `shadow` | The agent exists in the estate and is not on the list. High when it was active in the last 7 days |
| `revoked-active` | The list says revoked or retired, and the agent is still enabled or active |
| `pending-active` | Listed as pending and already running |
| `blueprint-mismatch` | Same agent identity, different blueprint than the list approved |
| `id-mismatch` | The name is on the list with a different agent identity (re-created, or the wrong ID was recorded) |
| `owner-mismatch`, `sponsor-mismatch` | The registry's owners or sponsors do not include the listed person |
| `not-found` | Approved on the list and no plane has seen it |
| `approved-disabled` | Approved, but the identity is disabled or the package is blocked |
| `name-mismatch`, `platform-mismatch` | Same identity, different display name or platform |
| `approved-deleted` | Approved, and the identity was removed from the directory (an Entra `Remove service principal` record names its object ID) |
| `unverified` | The list names an owner or sponsor and the registry gave none to compare |

## Making a list with known mistakes

```powershell
# from an estate saved from GET /api/estate, or read live from the database
python estate\make_approved_list.py --host <server>.postgres.database.azure.com --user <your upn> `
    --protect "^MyTestAgent" --exclude "<regex of generated agents to ignore>" --out approved.csv --plan plan.json
python infra\load-seed.py --host <server>.postgres.database.azure.com --admin <your upn> --approved approved.csv --name "Eval list v1"
```

`--protect` keeps the agent that runs your scripted transactions clean, so it is not also a reconciliation test. The plan file lists every deliberate mistake; the gate for scenario S2 is that the reconciliation reports every one. A finding that is not in the plan is a real difference worth looking at (for example an agent that signs in and is in no registry).

A new load adds a new list. The newest one is reconciled, and older ones stay as history.

## What reads the owner and sponsor

The registry poller reads each agent identity's owners and sponsors from Microsoft Graph (two small calls per identity every 10 minutes). Packages can also carry owners. Without the `User.ReadBasic.All` role the registry returns object IDs only, so the list must use object IDs; with it, names and user principal names are available as well.

## Limits

- A deleted agent leaves no registry record. The estate marks it `deleted` from the Entra removal record, so the Entra plane must be delivering.
- Registry records are snapshots stored when something changes, so "current state" is the last recorded change. An agent that was disabled and then enabled again with no other change shows its older state until the next change.
- Local agents (for example a coding assistant on a device) have no Entra identity. They enter the estate only from Defender alert evidence, and are matched by vendor and name.
- Blueprint principals sign in to mint agent tokens. They are not agent instances and are left out of the estate.
