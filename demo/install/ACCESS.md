# Reaching the lab cluster without a 24-hour personal token

Right now the demo is reached with `~/.kube/config-rhgaudi3s2`, which authenticates
as **`kube:admin`** using a `sha256~…` token. Those expire **24 hours** after they
are minted (the cluster default at the time; the policy was raised to 30 days on
2026-12-16 — see the addendum under Stage 1). That has already cost a session: on
2026-12-13 the token expired
mid-work, and the monitoring overlay in `monitoring/` could not be applied because
of it. (It was applied later the same day, once a fresh token existed.)

Three separate problems, only one of which is the expiry:

1. **It expires daily**, and the failure is a plain authentication error that
   looks like a network fault.
2. **It is one person's credential.** A shared `kube:admin` token means no
   attribution: every `apply` in the audit log is the same identity.
3. **It is cluster-admin.** The demo needs to write in `agma-spike` and read two
   other namespaces. It does not need to create projects or change SCCs.

This document is the replacement. **It was executed end to end on 2026-12-13**;
the recorded run is at the bottom, including the three bugs the run found in the
script. The prose above it still explains *why* each piece exists.

## Step 1: resolve the cluster name, or stop depending on it

`api.rhgaudi3s2.fm2aihpcsed.com` resolves correctly from the lab DNS server
(`dig @192.168.1.1 … → 192.168.1.86`) but **not** from macOS, because the
`fm2aihpcsed.com` supplemental resolver is consulted through the physical
interface first and answers NXDOMAIN. Verified 2026-12-12.

Two fixes; pick one.

```sh
# A. one line, permanent, needs sudo
sudo sh -c 'echo "192.168.1.86 api.rhgaudi3s2.fm2aihpcsed.com" >> /etc/hosts'
```

```sh
# B. no sudo: point at the IP and verify the certificate against the name.
#    Same TLS verification as the hostname; only name resolution changes.
#    The script in access/ does this for you with --by-ip.
```

Both are in the script below. Option B is what was used on 2026-12-12 and is why
`~/.kube/config-rhgaudi3s2.byip` exists.

**Related trap, worth knowing before it wastes an hour:** `192.168.1.0/24` on the
lab collides with a home LAN on the same range, and `192.168.1.86` also exists as
a home device. macOS splits the tunnel route into /25s, so "the cluster is down"
can actually mean "you are talking to a printer".

## Step 2: a ServiceAccount, one per person

Once, with an admin session:

```sh
oc apply -f demo/install/access/rbac.yaml
# one per operator, so the audit log names a person
oc -n agma-spike create serviceaccount demo-operator-jkershaw
oc adm policy add-role-to-user edit -z demo-operator-jkershaw -n agma-spike
oc adm policy add-role-to-user view \
  system:serviceaccount:agma-spike:demo-operator-jkershaw -n ai-models
oc adm policy add-role-to-user view \
  system:serviceaccount:agma-spike:demo-operator-jkershaw -n redhat-ai-gateway-infra
```

**The `-z` trap in the last two lines.** `oc adm policy add-role-to-user view -z
NAME -n OTHER` binds a ServiceAccount named `NAME` *in `OTHER`*, not the one in
`agma-spike`. It prints `Warning: ServiceAccount 'NAME' not found` and creates the
binding anyway, with a subject that does not exist — so the command looks like it
worked, the demo runs, and only the read in `OTHER` fails. This was hit and fixed
on the live cluster; when the namespaces differ, spell out
`system:serviceaccount:<namespace>:<name>`.

`rbac.yaml` grants:

| Scope | Role | Why |
|---|---|---|
| `agma-spike` | `edit` | apply the bundle, the CronJob, the monitoring objects |
| `ai-models` | `view` | read `LLMInferenceService` status for the sizing claims |
| `redhat-ai-gateway-infra` | `view` | read the `maas-api` image pin used by the CronJob |

**Deliberately not granted: `pods/exec` outside `agma-spike`.** The manual
verification path used to be `oc exec … maas-api -- sh -s < verify-e2e.sh`, which
needs exec into another team's pod. The CronJob removed that need —
`oc create job --from=cronjob/praxis-e2e` runs the same script in its own pod, and
that is the path a non-admin operator should use.

Be precise about the boundary, because the first version of this document was
not: `edit` includes `pods/exec`, so the operator **can** exec into the demo's
own pods in `agma-spike`, and `oc auth can-i` confirms it. That is acceptable —
they are the demo's pods, and exec is the ordinary way to debug them — but
"no `pods/exec` anywhere" was wrong. What matters is that the role does not reach
into `ai-models` or `redhat-ai-gateway-infra`.

**Also not granted: `namespaces` patch.** The `openshift.io/user-monitoring`
label is on the namespace the install bundle creates, so applying the bundle
needs write access to that one Namespace object — which `edit` in `agma-spike`
does not include (it is cluster-scoped). A platform admin applies the bundle once,
or grants the operator that object explicitly. It is not something the operator
role should carry generally.

## Step 3: mint a token and write a kubeconfig

```sh
demo/install/access/make-kubeconfig.sh demo-operator-jkershaw
```

It creates a token with `oc create token` — the script's own default is **24 h**
(`--duration` changes it; `oc` on its own asks the server, which returns **1 h**
here) — writes `~/.kube/config-rhgaudi3s2` with mode `600`, and prints **only the
identity and the expiry** — never the token.

Two safety behaviours, both added after the first live run:

- If the output path already exists it is copied to `<path>.bak-<UTC stamp>`
  first, and the script says so. The default path is also the admin kubeconfig,
  so without this a routine re-mint would quietly destroy the only credential
  that can create ServiceAccounts.
- Before minting, it checks that the current session may
  `create serviceaccounts/token` in the namespace. `edit` includes that, so a
  ServiceAccount kubeconfig written by this script can mint its own successor;
  a `view`-only identity cannot, and gets told so instead of an `forbidden` three
  steps later.

Use it per session rather than trying to make one token last:

```sh
export KUBECONFIG=~/.kube/config-rhgaudi3s2
demo/install/access/make-kubeconfig.sh demo-operator-jkershaw --by-ip && oc whoami
```

## What this does not fix

- **A bearer token on disk is still a credential.** Mode 600 and a short life are
  the mitigation, not a solution. Real answer is OIDC or an `htpasswd` identity
  per person; that is a cluster configuration change, not a demo one. **Executed
  2026-12-16** — see "Stage 1" below. It removes the password-in-chat problem; the
  token lifetime is separate and is now **30 days** (see "Stage 1, addendum").
- **Nothing rotates automatically.** If a token is minted for 168 h, nothing
  renews it at 167 h. What does work, verified on 2026-12-13: re-running the
  script under the ServiceAccount's *own* kubeconfig mints a fresh token, because
  `edit` includes `create serviceaccounts/token`. So the admin identity is needed
  once, to create the ServiceAccount and its bindings, and not again.
- **`kube:admin` may still be needed** for the namespace label and for anything
  in `ai-models` that is not a read. The SA role is for running the demo, not for
  installing the platform.
- **No token revocation story.** Deleting the ServiceAccount revokes its tokens;
  there is no per-token revocation short of that.

## Recorded run, 2026-12-13

Admin session first, then everything below under the ServiceAccount token.

```sh
# admin: apply the group bindings, then create and bind one operator
oc apply -f demo/install/access/rbac.yaml
oc -n agma-spike create serviceaccount demo-operator-jkershaw
oc adm policy add-role-to-user edit -z demo-operator-jkershaw -n agma-spike
oc adm policy add-role-to-user view \
  system:serviceaccount:agma-spike:demo-operator-jkershaw -n ai-models
oc adm policy add-role-to-user view \
  system:serviceaccount:agma-spike:demo-operator-jkershaw -n redhat-ai-gateway-infra
```

`oc auth can-i` against the ServiceAccount, before using it (admin session):

| Question | Result |
|---|---|
| `create jobs -n agma-spike` | yes |
| `create pods/exec -n agma-spike` | **yes** (`edit` implies it) |
| `create pods/exec -n redhat-ai-gateway-infra` | no |
| `patch namespaces` | no (cluster-scoped; `oc` also warns) |
| `create projects` | no |
| `get llminferenceservices.serving.kserve.io -n ai-models` | yes |
| `get deployments -n redhat-ai-gateway-infra` | yes |

Then the kubeconfig:

```sh
demo/install/access/make-kubeconfig.sh demo-operator-jkershaw --by-ip --duration 2h
# using address 192.168.1.86, verifying certificate for api.rhgaudi3s2.fm2aihpcsed.com
# expires: 2026-12-14 04:11 UTC
# identity: demo-operator-jkershaw (namespace agma-spike)
# wrote:    /Users/jkershaw/.kube/config-rhgaudi3s2.sa
```

The written file is mode `600`, carries `tls-server-name` and the cluster CA with
**no** `insecure-skip-tls-verify`, and sets `namespace: agma-spike` as the
context default. `oc whoami` → `system:serviceaccount:agma-spike:demo-operator-jkershaw`.

Under that token, the demo path itself:

```sh
oc -n agma-spike create job --from=cronjob/praxis-e2e praxis-e2e-sa-run
# job.batch/praxis-e2e-sa-run created
# Complete  1/1  10s
# OK: 5 of 5 routed as configured
```

So the identity that runs the scheduled check does not need `kube:admin`. What it
does **not** cover, confirmed the same way: `oc apply -k
demo/install/overlays/rhgaudi3s2` includes the Namespace, and `edit` cannot patch
it. A platform admin owns that one object.

### Bugs the run found

Worth recording, because each one was invisible to reading the script and each
failed in a way that looked like something else:

1. **`certificate-authority` vs `certificate-authority-data`.** The script only
   read `-data`, so a kubeconfig that references the CA as a file (which is what
   the lab's original `kube:admin` config did) aborted with "current kubeconfig
   carries no cluster CA to copy" — a message about the wrong thing. Both forms
   are handled now.
2. **`--output PATH` was rejected.** The parser only accepted `--output=PATH`,
   and the usage text showed the `=` form, so the failure was "unknown option:
   --output" for a flag the help advertised. Both forms accepted.
3. **`/usr/bin/chmod` does not exist on macOS.** It is `/bin/chmod`; same for
   `mkdir`, `mv` and `date`. The absolute paths were there for shellcheck
   cleanliness and made the script fail at the last step — after the token had
   been minted. All of them are `/bin/*` now.
4. **`oc adm policy -z NAME -n OTHER`** bound the wrong namespace, as described in
   Step 2. That one is in `rbac.yaml`'s comments, not in this script.
5. **The help text was a hard-coded line range** (`sed -n '2,22p'`), so any edit
   to the header silently truncated `--help`. It now prints the comment block up
   to the first blank line.

After the fixes, the script was run twice against the live cluster: the second run
took the backup path, and a kubeconfig it wrote successfully minted its own next
token. Both are the behaviours Step 3 describes.

## Stage 1: an identity provider, executed 2026-12-16

Until today the only way into this cluster was `kube:admin`, whose token lives 24
hours and whose password therefore had to be carried by hand from the console to
whatever shell was doing the work. That is the whole reason the lab went
unobserved for two days: the credential expired and nothing could renew it.

The fix is an `htpasswd` identity provider **alongside** `kubeadmin`. `kubeadmin`
is a built-in and is not an entry in `spec.identityProviders`, so adding a
provider cannot lock anyone out.

State before the change, all verified rather than assumed:

| Check | Result |
|---|---|
| `oauth/cluster .spec.identityProviders` | empty — no provider at all |
| `user jkershaw` | does not exist |
| `group praxis-demo-operators` | **does not exist** (see finding 1) |
| `openshift-config/secret htpasswd-secret` | absent |
| `/usr/sbin/htpasswd` | present (bcrypt available) |
| `clusteroperator authentication` | Available `True` since 2026-12-15T23:46Z |

```sh
# password to a mode-600 file outside the repository; never printed, never committed
openssl rand -base64 18 | tr -d '\n' > ~/.rhgaudi3s2-jkershaw.pw && chmod 600 ~/.rhgaudi3s2-jkershaw.pw
htpasswd -c -B -b /tmp/htpasswd.build jkershaw "$(cat ~/.rhgaudi3s2-jkershaw.pw)"
oc create secret generic htpasswd-secret --from-file=htpasswd=/tmp/htpasswd.build -n openshift-config
oc patch oauth cluster --type=merge -p '{"spec":{"identityProviders":[
  {"name":"htpasswd","mappingMethod":"claim","type":"HTPasswd",
   "htpasswd":{"fileData":{"name":"htpasswd-secret"}}}]}}'
```

`mappingMethod: claim` is the right default here: the first login claims the
`jkershaw` user object, and no other identity can afterwards.

**The blip was smaller than planned.** Patch applied `13:24:11Z`; the operator was
Available `True` / Progressing `False` by `13:24:49Z` — 38 seconds, not the 1–3
minutes I budgeted. `/healthz` answered `ok` on every poll in between, from this
client. Nothing restarted: models, `praxis-single`, and the CronJob kept running.

Verification, under the new identity:

```sh
oc login --insecure-skip-tls-verify --server=https://192.168.1.86:6443 -u jkershaw -p "$(cat ~/.rhgaudi3s2-jkershaw.pw)"
oc whoami                       # jkershaw
oc adm groups new praxis-demo-operators jkershaw
```

The `--insecure-skip-tls-verify` above is only for the login handshake against the
IP. The retained file is then rebuilt strict — by IP, `tls-server-name` set to the
real API hostname, cluster CA pinned, no insecure flag:

```sh
oc config view --minify -o jsonpath='{.clusters[0].cluster.server} {.clusters[0].cluster.tls-server-name} {.clusters[0].cluster.insecure-skip-tls-verify}'
# https://192.168.1.86:6443  api.rhgaudi3s2.fm2aihpcsed.com   (no insecure)
oc whoami                       # jkershaw
oc get pods -n agma-spike       # 8 pods
```

`can-i` under `jkershaw` matches the ServiceAccount matrix above, checked item by
item: `yes` for everything in `agma-spike` including `pods/exec`, `yes` for read
in `ai-models` and `redhat-ai-gateway-infra`, `no` for `pods/exec` in `ai-models`,
`no` for `secrets -n openshift-config`, `no` for `patch namespaces`, `no` for `* *`.

Then the whole path end to end, as `jkershaw` rather than an admin:

```sh
demo/install/access/make-kubeconfig.sh demo-operator-jkershaw --by-ip --duration 2h
# expires: 2026-12-16 15:26 UTC
oc -n agma-spike create job --from=cronjob/praxis-e2e manual-132648
# Complete 1/1
# OK: 5 of 5 routed as configured
```

All five 200s: SIMPLE→`qwen25-3b-maas` in 1.20 s, MEDIUM/COMPLEX/REASONING/VAGUE
→`granite-31-8b-maas` in 0.28–0.36 s.

### Two things the run found

**1. The group was configuration that never applied.** `rbac.yaml` has bound
`praxis-demo-operators` in three namespaces since 2026-12-11, and the group object
it names did not exist. `kubectl`/`oc` accept a RoleBinding to a non-existent
group silently — the binding is stored, matches nobody, and reports nothing. The
demo therefore only ever ran as ServiceAccounts, which is why this went unnoticed:
the SA path worked and nobody looked at the group path. Anything else in the repo
that grants to a group is worth the same check.

**2. Group membership is fixed at token issuance.** The first `oc login` was taken
*before* the group was created. Under it, every `can-i` was `no`, including
`list pods` in `agma-spike`, even though a fresh binding existed — while
`--as=jkershaw --as-group=praxis-demo-operators` correctly answered `yes`, proving
the binding itself was right. Logging in again fixed it with no other change. So:
after an RBAC or group change, re-login before concluding the grant is broken.

### What Stage 1 did *not* buy

**The token was still 24 hours at the moment Stage 1 landed.** I predicted an
acceptance test of "a login still valid after 30 hours" and it did not pass. The
login writes a single `token` key — no `refresh-token` — because OpenShift's OAuth
server issues 24-hour access tokens by default and no refresh token; the 30-day
object is the authorization grant, which `oc` does not use on your behalf.

What Stage 1 changed on its own is smaller and worth stating plainly: **renewal is
now one command against a password that does not expire**, with no console, no
`kube:admin`, and no credential passing through a chat window. That is what makes
the check repeatable.

#### Addendum: the token lifetime, changed 2026-12-16

The lifetime is a cluster-wide OAuth policy (`spec.tokenConfig`), separate from the
identity provider, and it was changed the same afternoon:

```sh
oc patch oauth cluster --type=merge \
  -p '{"spec":{"tokenConfig":{"accessTokenMaxAgeSeconds":2592000}}}'   # 30 days
```

Applied `14:07:08Z`. **It did not appear to work, and that is the useful part.**
A token minted 18 s later (`14:07:26Z`) still reported `expiresIn 86400`, which is
exactly long enough to conclude the patch had been ignored. It had not: the
authentication operator pushed the value into the
`openshift-authentication/v4-0-config-system-cliconfig` ConfigMap (`14:07:11Z`) and
nothing rolled — the `openshift-oauth-apiserver` apiserver pod is still 26 days old
and the `oauth-openshift` deployment 159 days. A token minted `14:09:40Z` — 2½
minutes after the patch — reports `expiresIn 2592000`.

So: **there is a propagation lag of a couple of minutes, and no rollout to watch
for.** If you verify a `tokenConfig` change by minting a token immediately, you will
wrongly conclude it failed. Mint again after ~2 minutes.

`expiresIn 2592000` is what the API reports, not something observed over 30 days;
the "still valid after 30 hours" test is passed by the reported expiry, not by
elapsed time.

**Scope: this is the OAuth (login) token only.** It does **not** bound
ServiceAccount tokens, which are what `make-kubeconfig.sh` mints. Measured on
2026-12-16 with `oc create token` in `agma-spike`, decoding the JWT `iat`/`exp`:

| Requested | Granted |
|---|---|
| (no `--duration`) | **1 h** — the server default, not 24 h |
| `--duration=2h` | 2 h |
| `--duration=9000h` | 9000 h (~375 days) — **no 30-day cap** |

So the 30-day policy is a floor under the human path and nothing at all under the
ServiceAccount path: an SA token's life is whatever `--duration` asks for. If a
long-lived SA token is a problem, the fix is the duration you pass, not the OAuth
policy.

The trade-off is real and is the reason this was not done earlier: **a leaked token
now lives a month.** The password is rotatable in one `htpasswd` edit, but a copied
token is not revocable except by deleting its `OAuthAccessToken` object. Anyone
handing this cluster to a wider audience should weigh 30 days against that.

Reversal is the same patch with the field removed:

```sh
oc patch oauth cluster --type=json \
  -p '[{"op":"remove","path":"/spec/tokenConfig/accessTokenMaxAgeSeconds"}]'
```

### Rollback

Additive, so it reverses cleanly and `kube:admin` never stopped working:

```sh
oc patch oauth cluster --type=json -p '[{"op":"remove","path":"/spec/identityProviders"}]'
oc delete secret htpasswd-secret -n openshift-config
```

The user objects, the invented groups and the ServiceAccounts stay; only the way
in disappears.



