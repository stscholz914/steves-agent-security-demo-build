# Keeper: stay up when something outside the control plane switches it off

Some lab and demo subscriptions run an automatic shutdown that you cannot configure. In the test subscription it did this:

| When (UTC) | What | Effect |
|---|---|---|
| 05:09 | Stopped the PostgreSQL server | The adapters cannot store anything and the UI cannot read |
| 05:37 | Wrote the web app, then the App Service plan | Always On was switched off and the plan went from Basic to **Free** |
| about 05:48 every night | Deallocated the virtual machines in the subscription | Any demo VM (for example a device for Defender tests) is off in the morning |

Nothing is lost while the control plane is off: the Event Hubs keep their data (check the retention you set) and the adapters resume from their stored position. But the control plane is down until someone puts it back, and the next `50-deploy-core.ps1` fails on a Free plan with `AlwaysOn cannot be set for this site as the plan does not allow it`.

## What the keeper does

A small Logic App ([`infra/keeper.bicep`](infra/keeper.bicep)) checks every 10 minutes and repairs only what has drifted:

| Check | Repair |
|---|---|
| PostgreSQL server is `Stopped` | Start it |
| App Service plan is not the wanted SKU (default B1) | Set it back |
| A web app has Always On off | Turn it on (the adapters run inside the web app, so without Always On they sleep) |
| A web app is `Stopped` | Start it |

It uses its own managed identity with **Contributor on the resource group only** and no stored secret. It costs a few cents a month. Each run is in the Logic App's run history, so you can see when the shutdown happened and that it was repaired.

```powershell
cd scripts
.\55-deploy-keeper.ps1          # needs Owner (it assigns Contributor on the resource group to the keeper's identity)
```

Optional in `config.ps1`: `KeeperIntervalMinutes` (default 10), `PlanSku` (default `B1`), `PlanTier` (default `Basic`).

`50-deploy-core.ps1` also does the same check once before it deploys (plan on Free or Shared, database stopped), so a deployment no longer fails after a shutdown even without the keeper.

**Order.** If you deploy the keeper before the broker, its first run fails on the broker app, which does not exist yet; the next run, ten minutes later, succeeds.

## What was tested

Both repairs were tested for real in the test subscription. Always On was switched off on the three apps and the plan dropped to Free (a plan cannot go to Free while Always On is on, so the shutdown must switch it off first), and the database was stopped. The keeper put the plan back to Basic and Always On back on in its next run, and started the database on the run after, because it only starts a server that is already `Stopped` (not one that is still `Stopping`). The first run right after deployment failed with `Forbidden` because the role assignment had not propagated yet; the next run succeeded.

## Limits

- **The gap is not zero.** The worst case is one check interval, plus about 2 minutes for the database to start, plus the adapters catching up. Use the Event Hub retention you need to cover it. A shorter interval (minimum 5) shortens the gap.
- **It works against the shutdown, not with it.** If the shutdown is a cost control that someone else owns, tell them. The keeper costs roughly what the control plane does when it runs (the database and the Basic plan), which is what the shutdown was saving.
- **It lives in the same subscription.** If the shutdown ever removes the Logic App or the resource group, nothing repairs it. A GitHub Actions workflow with a federated identity could do the same from outside; it was not built.
- **Virtual machines are not touched.** Start any demo VM yourself before a session.
- **Do not deploy during the shutdown.** On 19 Nov the plan went to Free at about 05:31 UTC while a code deployment was building. The platform moved the app to another worker, the build was killed, and Kudu kept its deployment lock, so the next deploy failed with `DeploymentInProgress` (HTTP 409) although nothing was running. A later deploy that began at 05:49 saw the Kudu container restart at about 05:55 (cause not found) but still finished. Deploy outside about 05:00 to 06:00 UTC. If a deploy is stuck: let the keeper restore the plan (or run `az appservice plan update --sku B1` and turn Always On on), then remove the stale lock with the Kudu command API (`rm -rf /home/site/locks/deployment`) and deploy again.
- **Azure starts a stopped PostgreSQL server by itself after 7 days**, so a long absence does not leave it stopped forever, but it does not start it when you need it.
