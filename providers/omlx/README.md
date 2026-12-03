# oMLX local destination

The local-model destination's code and evidence, re-homed from DispatchOpenCode
(2026-10-26, at its commit 13fd02d) so Dispatch runs from a bare clone.

- `evals/harness/` the published-evidence ranking (`refer`), the served-model probe
  (`router`), the cost map (`costmap`) and the client/roster modules they import.
- `references/` the published-benchmark corpus (see `references/README.md`).
- `routing/throughput.json` measured local throughput.
- `evals/suites/`, `evals/fixtures/` the measured job fixtures the skill table cites.
- `bin/route`, `bin/roster`, `bin/refer` the destination's own commands.

The sweep harness, exams and charts stayed in DispatchOpenCode's archive; only what the
router imports or the skill cites came here.

Tests: `cd providers/omlx && python3 -m pytest -q evals/harness/tests`.

## Admin routes need a session cookie, not the bearer token (measured 2026-11-05)

oMLX serves **two auth schemes on one port** (`127.0.0.1:8000`) and they are not interchangeable:

| routes | what they do | auth |
|---|---|---|
| `/v1/*` | inference, `/v1/models`, `/v1/models/status` | `Authorization: Bearer <auth.api_key>` |
| `/admin/api/*` | load, unload, reload, settings, HF download | **session cookie only** |

A bearer token on an admin route returns `{"detail":"Admin authentication required"}`. That body
reads like a privilege problem to escalate, and it is not one — **`sudo` is irrelevant here.** This
is application auth inside a user-owned process, not an OS permission, and no admin operation on
this server needs root. Three header variants were tried before the real mechanism was found
(`X-Admin-Key`, the `auth.secret_key` as a bearer, `X-Secret-Key`); none can work by construction.

**The mechanism:** POST the *same* `auth.api_key` to `/admin/api/login`, which answers
`{"success":true}` and sets

```
omlx_admin_session=<token>; HttpOnly; Max-Age=86400; Path=/; SameSite=lax
```

So it is not a second secret or a higher privilege — it is the same key exchanged for a 24-hour
cookie. A wrong key gets `{"detail":"Invalid API key"}`; `/admin/auto-login` is GET-only and
answers `Method Not Allowed` to a POST. The cookie is reusable across calls within its lifetime.

**Use `bin/omlx-admin` rather than hand-rolling this:**

```bash
bin/omlx-admin status                 # per-model resident/estimated size, memory ceiling (no session needed)
bin/omlx-admin list                   # admin model list
bin/omlx-admin load   <model-id>
bin/omlx-admin unload <model-id>
```

Reads the key from `~/.omlx/settings.json` (`auth.api_key`), never takes it on the command line, and
exits 3 unreachable / 4 login failed / 5 operation failed so a script can tell those apart.

### Why this matters operationally: the server does not load what you think

Measured on the Desktop 2026-11-05, before any intervention: **the two models a Granite probe had
just measured as useless were resident and holding 54 GB, while the two best were not loaded at
all.** `loaded_count` was 3 of 5, `GLM-4.7-Flash-8bit` (29.7 GB resident) and
`K2-Horizon-MoVA-36B-A4B-8bit` (24.4 GB) were in memory, and `Qwen3.8-27B-8bit` — Dispatch's only
`DELEGATE`-tier local model — was not. The machine had 9.7 GB unused. Unloading the two freed
**67 GB** (to 76 GB unused), after which both winners loaded in seconds.

So residency is whatever the server happened to serve first, not what the routing table
recommends. **Check `bin/omlx-admin status` before trusting a local-model latency measurement**: a
cold-load penalty on the model you care about, while a model you do not care about holds the RAM,
is invisible in a per-call timing and will read as "the good model is slow". The server's own
estimate is `load_seconds_per_gb_estimate` ≈ 0.45 s/GB (23 observations), so a 28 GB model is
~13 s of pure load time attributed to whichever call triggered it.
