# job-alert

[![CI](https://github.com/ZRQ00/job-alert/actions/workflows/ci.yml/badge.svg)](https://github.com/ZRQ00/job-alert/actions/workflows/ci.yml)

**A serverless job-posting monitor on AWS.** Every hour it checks the public job boards of companies I pick, keeps only the roles I care about (new grad / junior / entry-level software engineering, in the US or remote), and emails me **one digest of postings I haven't seen before**.

I built it to stop refreshing career pages by hand, and to get hands-on with AWS serverless, infrastructure as code and least-privilege IAM.

| | |
|---|---|
| **Stack** | Python 3.12 · AWS Lambda · EventBridge Scheduler · DynamoDB · SES · CloudWatch · AWS Budgets · AWS SAM |
| **Sources** | Greenhouse, Lever and Ashby public JSON APIs (no scraping) |
| **Tests** | 94 pytest tests; HTTP mocked with `responses`, AWS mocked with `moto` |
| **Cost** | Lambda, DynamoDB and CloudWatch stay in AWS's always-free limits. SES is the only paid part, at most ~$0.12/month. |

---

## Architecture

```mermaid
flowchart LR
    S["EventBridge Scheduler<br/>rate(1 hour)"] -->|async invoke| L["Lambda<br/>Python 3.12"]
    L -->|HTTPS GET| GH["Greenhouse API"]
    L -->|HTTPS GET| LV["Lever API"]
    L -->|HTTPS GET| AB["Ashby API"]
    L -->|"conditional PutItem<br/>UpdateItem"| D[("DynamoDB<br/>seen jobs + TTL")]
    L -->|SendEmail| SES["SES"] --> ME(["my inbox"])
    L -. logs + EMF metrics .-> CW["CloudWatch"]
    CW -->|"Lambda errors /<br/>board failing 24h"| SNS["SNS topic"] --> ME
    B["AWS Budgets<br/>$5/month"] --> ME
```

**One run:**

1. Load `src/config.yaml`: the companies to watch plus include, exclude and location rules.
2. Fetch every board in parallel (8 at a time) through its provider module. **A failing board is logged and skipped.** The default config watches 50 companies.
3. Normalize every posting to one `Job` shape, then filter by title and location.
4. **Claim** each match in DynamoDB with a conditional put. Only jobs this run successfully claims count as new.
5. If anything is new, send **one** digest email (title, company, location, posted date, link), then mark those jobs `sent`.

---

## Design decisions

### Idempotency: never alerted twice, never silently missed

The seen-jobs table key is `provider#company#job_id`. Each match is written with a **conditional put**:

```
put_item(status="pending", claimed_at=now, expires_at=now+60d)
  IF attribute_not_exists(pk)
  OR (status = "pending" AND claimed_at < now - 15 min)
```

The job only flips to `sent` **after SES accepts the email**. So:

| What happens | Result |
|---|---|
| Normal run | New jobs claimed → emailed → `sent`. Next hour they fail the condition and are skipped. |
| Lambda retries the same event | The claims already exist, so nothing is emailed twice. |
| SES fails, or the Lambda times out after claiming | The jobs stay `pending`. After 15 minutes (longer than the 2-minute Lambda timeout), the next run claims them again and sends them. |
| Seeding right after a crashed run | `seed` takes over `pending` claims immediately and marks them `sent`, so the next scheduled run doesn't email the backlog. |
| Two overlapping runs | The 15-minute window stops one run from taking a job the other is about to email. |

The result is **at-least-once delivery**. The only way to get a duplicate is if SES accepted the email and then the `sent` update failed. I chose that over at-most-once, which can silently drop a posting.

A **60-day TTL** (`expires_at`) makes DynamoDB delete old records for free, so the table never grows without bound. The trade-off: a posting that stays open longer than 60 days can show up once more. You can change `seen_ttl_days` in the config.

### Failure isolation

- Each board is fetched in its own `try/except`. A 404, a timeout or an unexpected JSON shape from one company is logged as `source failed: lever/acme` and the run continues with the others. The digest also notes which boards couldn't be checked.
- If **every** board fails, the run raises an error on purpose. That usually means a network or code problem, so the Lambda-errors alarm fires.
- A single board that keeps failing doesn't error the Lambda, so it gets its own alarm. The Lambda publishes a `FailedSources` metric through [CloudWatch Embedded Metric Format](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format.html), which is just a structured log line and needs no extra IAM permission. An alarm fires if at least one board has failed on **every run for 24 hours**. That's what you'd see when a company moves to a different ATS.

### Least-privilege IAM

The Lambda role is written by hand in `template.yaml`. I didn't use SAM's managed policies because `AWSLambdaBasicExecutionRole` grants CloudWatch Logs access on `Resource: "*"`.

| Permission | Resource |
|---|---|
| `logs:CreateLogStream`, `logs:PutLogEvents` | This function's own log group, which the template creates. |
| `dynamodb:PutItem`, `dynamodb:UpdateItem` | The one seen-jobs table ARN. There's no read, scan or delete permission. |
| `ses:SendEmail` | The one verified SES identity ARN, with a `ses:FromAddress` condition. |

The only `*` in any policy is the **log-stream name** inside the function's own log group, because Lambda generates stream names itself. The scheduler's role, which SAM generates, can invoke only this one function. No account IDs are in the repo: ARNs are built from `${AWS::AccountId}` at deploy time, and your email is a deploy parameter kept in a git-ignored `samconfig.toml`.

### Adding a job board provider is one file

```python
# src/job_alert/sources/workable.py
@register
class WorkableSource(Source):
    name = "workable"
    def url(self, company): return f"https://.../{company.board}"
    def parse(self, payload, company): return [Job(...) for item in payload["jobs"]]
```

Then add `workable` to the import line in `sources/__init__.py` and use `provider: workable` in `config.yaml`. Fetching, timeouts, error isolation, filtering, dedup and email don't change. `parse` is a pure function, so each provider is tested against a saved JSON fixture.

### Smaller choices

- **Config is bundled with the code.** Changing it means redeploying, which keeps it versioned and reviewed in git. Loading it from S3 or SSM would let you change it without a deploy, at the cost of one more permission and one more moving part.
- **DynamoDB is provisioned at 5 RCU / 5 WCU** instead of on-demand. That's well inside the always-free 25/25, and the workload is a few writes an hour.
- **1 GB of memory.** Ashby and Lever return every job's full description, so one board can be 15 MB of JSON. With 8 fetched at once, 256 MB ran out of memory on the first real run. Responses are parsed straight from bytes to avoid an extra copy.
- **No reserved concurrency.** New AWS accounts often have a concurrency limit of 10, and CloudFormation refuses to reserve any capacity in that case. Overlapping runs are already handled by the conditional put.
- **Boards are fetched in parallel** with a small thread pool. The work is network-bound, so threads are enough; asyncio would mean replacing `requests`. Results are collected in config order, so logs stay deterministic.
- **Matching uses whole words.** `staff` doesn't knock out "Staffing Platform Engineer", and `sr` catches "Sr. Software Engineer".

---

## Project layout

```
job-alert/
├── template.yaml               # SAM: Lambda, schedule, table, IAM, SES identity, alarms, budget
├── src/
│   ├── config.yaml             # ← edit this: companies and filters
│   ├── requirements.txt        # runtime deps (requests, PyYAML)
│   └── job_alert/
│       ├── handler.py          # Lambda entry; fetch → filter → claim → email
│       ├── config.py           # loads and validates config.yaml
│       ├── filters.py          # title and location matching
│       ├── dedup.py            # DynamoDB claim / mark-sent
│       ├── notifier.py         # SES digest (HTML + plain text)
│       ├── models.py           # Company, Job
│       └── sources/            # one module per provider + registry
├── tests/                      # pytest; fixtures/ holds sample API responses
├── events/                     # sample events for local/manual invokes
├── env.example.json            # env overrides for `sam local invoke`
├── samconfig.toml.example      # deploy settings template (real one is git-ignored)
├── .github/workflows/ci.yml    # pytest + cfn-lint on every push
└── Makefile
```

---

## Setup

**Prerequisites:** Python 3.12 for the tests, Docker (the Lambda is built inside AWS's Python 3.12 image, so no local runtime is needed for deploys), the [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), and the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) v2.32+ signed in with `aws login` (`aws login --remote` on a machine without a browser), which issues short-lived credentials instead of a stored access key.

```bash
make install    # venv + dev dependencies
make test       # 94 tests, no network or AWS needed
make lint       # cfn-lint on template.yaml
```

### Configure

```bash
nvim src/config.yaml          # companies and keywords
cp samconfig.toml.example samconfig.toml
nvim samconfig.toml           # set NotificationEmail to an address you own
```

To find a company's board name, open its careers page and look at the URL: `boards.greenhouse.io/<board>`, `jobs.lever.co/<board>` or `jobs.ashbyhq.com/<board>`.

### Run locally (no AWS resources)

```bash
make local
```

This runs the real Lambda in Docker against the live job boards with `DRY_RUN=true`. It skips DynamoDB and SES and prints the digest it *would* send.

### Deploy

```bash
sam build --use-container && sam deploy   # shows the change set and asks before applying
```

**Region:** set `region` in `samconfig.toml` to the region you deploy to; the template itself is region-agnostic. Accounts created with AWS's newer "Sign up for AWS (new)" flow are projects pinned to one home region by an AWS-managed service control policy. Calls to any other region fail with *"explicit deny in a service control policy"*. Find the region at settings.aws.com → Projects → your project → Additional info, then run `aws configure set region <region>` and use the same value in `samconfig.toml`.

After the first deploy:

1. **Verify SES.** AWS emails a verification link to `NotificationEmail`. Click it. New accounts are in the SES sandbox, where you can only send to verified addresses. Sending to yourself is fine, so you don't need production access.
   **Gmail/Outlook addresses:** SES can send *from* a free-mail address, but the message fails DMARC (the From domain is gmail.com while Amazon's servers send it), and Gmail puts it in **Spam**. Mark the first digest "Not spam" and add a Gmail filter (Subject: `job-alert` → *Never send it to Spam*). For inbox delivery, verify a domain you own in SES with DKIM and send from that instead.
2. **Confirm the SNS subscription** email so the alarms can reach you.
3. **Optional: seed.** Mark everything currently posted as seen, so your first email isn't a backlog of 50 postings you already know about:
   ```bash
   make seed
   ```

If the address is already verified in SES in this account and region, set `CreateSesIdentity="false"` in `samconfig.toml`.

### Operate

```bash
make test-email                                        # send a sample digest now (proves SES works)
make jobs | less                                       # every job recorded so far
make logs                                              # tail logs
aws lambda invoke --function-name job-alert-checker \
  --cli-binary-format raw-in-base64-out --payload '{}' /dev/stdout   # run now
sam delete                                             # remove everything
```

---

## Cost

At 720 runs a month:

| Service | Usage | Cost |
|---|---|---|
| Lambda | 720 invocations × ~15 s × 1 GB ≈ 11,000 GB-s | Always free (1M requests, 400k GB-s) |
| DynamoDB | Provisioned 5/5, a few KB stored | Always free (25 RCU/WCU, 25 GB) |
| EventBridge Scheduler | 720 invocations | Free (14M/month) |
| CloudWatch | 3 alarms, 2 custom metrics, small logs with 30-day retention | Always free (10 alarms, 10 metrics, 5 GB logs) |
| SES | At most 720 emails, usually far fewer | ~$0.10–0.16 per 1,000 emails → **< $0.12/month** |
| AWS Budgets | 1 cost budget | No charge |

SES's own 3,000-message free tier closed to new customers in July 2026. New accounts can spend their AWS Free Tier credits on it instead. The **$5/month budget** emails you at 80% of actual spend and at 100% of forecast spend. It watches the whole account, not just this stack.

---

## Testing

```bash
make test
```

- **Filtering:** include/exclude precedence, whole-word matching, US state detection (`Austin, TX`, but not "in" as Indiana), remote handling, excluded countries.
- **Dedup:** first claim wins, sent jobs are never reclaimed, stale `pending` claims are retried, recent ones aren't stolen, the TTL value is correct.
- **Sources:** parsing each provider from a fixture (missing fields, bad rows, date formats, unlisted Ashby jobs), URL building, HTTP errors and non-JSON responses.
- **End to end:** boards fetched in parallel, first run emails, second run sends nothing, one board down (503 or connection error) still emails the rest, all boards down raises, an SES failure leaves jobs `pending`, seed mode, dry run, the env-var wiring.
