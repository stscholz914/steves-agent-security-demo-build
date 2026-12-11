# Access logging: who looked at what

The design says to "log all access to the stores". This adds that, in three layers that answer different questions.

| Layer | Answers | Where it lives | How a person reads it |
|---|---|---|---|
| **Application log** | Which signed-in person listed records, opened a raw record, searched, rebuilt a plane, or opened the access log, and when | `access_log` table in the control plane database, written by the app | **Access log** button in the UI, or `GET /api/access-log` |
| **Database audit trail** | Who connected to the database directly, and everything a person at a SQL prompt ran | PostgreSQL server log (connections and `pgaudit`) in the Log Analytics workspace, table `PGSQLServerLogs` | KQL in the workspace |
| **Hosting logs** | Every HTTP request, and every sign-in to the deployment site | `AppServiceHTTPLogs`, `AppServiceAuditLogs`, `AppServiceIPSecAuditLogs` in the same workspace | KQL in the workspace |

## What the application log records

One row per request: time, user name and Entra object ID (from the App Service sign-in header, which a caller cannot forge), client IP, endpoint, filters, the record or agent asked for, rows returned, status and duration. It does not store the content that was returned.

| Request | Category | Logged |
|---|---|---|
| List, search, agent list, coverage | `list` | every call |
| Open one raw record | `view-record` | every call, **before** the record is returned |
| Rebuild a plane's canonical rows | `remap` | every call, **before** it starts |
| Open the access log | `view-access-log` | every call, before it is returned |
| Status and volume summaries, opening the page | `summary`, `open-ui` | at most once per person per 5 minutes |
| Automatic refresh by an open page (marked by a request header) | as above, `sampled` | at most once per person per endpoint per 5 minutes |

If the log row cannot be written for a raw record, a remap or the access log, the request is refused with HTTP 503. A failed write for the other calls is counted and shown in the UI.

**Tamper resistance.** The app's database role can add and read `access_log` rows but cannot update, delete or truncate them, and a trigger blocks those changes for every role until it is dropped (dropping a trigger is DDL, which the audit trail records). This was tested: an administrator's `UPDATE`, `DELETE` and `TRUNCATE` were refused and the attempts appeared in the audit trail.

**Who can read it.** Any signed-in, assigned user by default. Set `Auditors = @('<upn>')` in `config.ps1` to limit it; others get HTTP 403 (and the attempt is still logged).

## What the database audit trail records

- Every connection and disconnection, with the identity (the web app's managed identity or a person's Entra account), from the server log (`log_connections` and `log_disconnections`).
- `pgaudit` for the **administrator account**: every read, write, DDL and role statement it runs, including the text of the statement.
- `pgaudit` for everyone else (the web app's identity): DDL and role changes only. Its normal reads and writes are not logged here, because the application log already shows who asked, and per-statement logging of the adapters would be a large volume of noise.
- Catalog queries are not logged (`pgaudit.log_catalog = off`).

Setup needs `pgaudit` loaded at server start, so `50-deploy-core.ps1` sets the server parameters and **restarts the database once** (about 1 to 2 minutes; the adapters resume from their stored position). Run it with `-SkipAudit` to leave this out.

## Reading the logs

```kusto
// Who opened a database connection, and as whom
PGSQLServerLogs | where Message has "connection authorized" | project TimeGenerated, Message

// Everything the administrator account ran
PGSQLServerLogs | where Message has "AUDIT: SESSION" | project TimeGenerated, Message

// Web requests and the caller's address
AppServiceHTTPLogs | summarize requests = count() by CIp, CsUriStem | order by requests desc
```

## Limits

- The Log Analytics workspace keeps 30 days by default. Raise `retentionInDays` in `infra/main.bicep` if the evaluation needs longer. The `access_log` table is kept until you tear the environment down.
- Anyone who can administer the database server or the workspace can read, and with enough rights reconfigure, these logs. Send them to a separate workspace or storage account if the evaluation needs separation of duties.
- The client IP is what the platform reports. Behind a corporate proxy or an Azure-hosted browser it is the proxy's address.
- The older read-only viewer app (`viewer/`) is separate and has no access log.
- Cost: at this scale the added logs were about 1,800 database log lines in two hours, so ingestion should stay well under a dollar a month. Check the workspace usage after a week.
