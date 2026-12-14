# Reaching the lab cluster without a 24-hour personal token

Right now the demo is reached with `~/.kube/config-rhgaudi3s2`, which authenticates
as **`kube:admin`** using a `sha256~…` token. Those expire **24 hours** after they
are minted. That has already cost a session: on 2026-12-13 the token expired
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

It creates a token with `oc create token` (default 24 h; `--duration` up to what
the API server allows), writes `~/.kube/config-rhgaudi3s2` with mode `600`, and
prints **only the identity and the expiry** — never the token.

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
  per person; that is a cluster configuration change, not a demo one.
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


