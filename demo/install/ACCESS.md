# Reaching the lab cluster without a 24-hour personal token

Right now the demo is reached with `~/.kube/config-rhgaudi3s2`, which authenticates
as **`kube:admin`** using a `sha256~…` token. Those expire **24 hours** after they
are minted. That has already cost a session: on 2026-12-13 the token expired
mid-work, and the monitoring overlay in `monitoring/` could not be applied because
of it.

Three separate problems, only one of which is the expiry:

1. **It expires daily**, and the failure is a plain authentication error that
   looks like a network fault.
2. **It is one person's credential.** A shared `kube:admin` token means no
   attribution: every `apply` in the audit log is the same identity.
3. **It is cluster-admin.** The demo needs to write in `agma-spike` and read two
   other namespaces. It does not need to create projects or change SCCs.

This document is the replacement. **It has not been executed** — the token that
would have let me run it is the thing it replaces — so treat it as a reviewed
procedure, not a recorded run. What *was* verified is noted per step.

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
```

`rbac.yaml` grants:

| Scope | Role | Why |
|---|---|---|
| `agma-spike` | `edit` | apply the bundle, the CronJob, the monitoring objects |
| `ai-models` | `view` | read `LLMInferenceService` status for the sizing claims |
| `redhat-ai-gateway-infra` | `view` | read the `maas-api` image pin used by the CronJob |

**Deliberately not granted: `pods/exec` anywhere.** The manual verification path
used to be `oc exec … maas-api -- sh -s < verify-e2e.sh`, which needs exec into
another team's pod. The CronJob removed that need —
`oc create job --from=cronjob/praxis-e2e` runs the same script in its own pod, and
that is the path a non-admin operator should use.

**Also not granted: `namespaces` patch.** The `openshift.io/user-monitoring`
label in `monitoring/namespace.yaml` is cluster-scoped, so applying that file
needs an admin. That is a one-time platform action at install, not something the
operator role should carry.

## Step 3: mint a token and write a kubeconfig

```sh
demo/install/access/make-kubeconfig.sh demo-operator-jkershaw
```

It creates a token with `oc create token` (default 24 h; `--duration` up to what
the API server allows), writes `~/.kube/config-rhgaudi3s2` with mode `600`, and
prints **only the identity and the expiry** — never the token.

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
  renews it at 167 h.
- **`kube:admin` may still be needed** for the namespace label and for anything
  in `ai-models` that is not a read. The SA role is for running the demo, not for
  installing the platform.
- **No token revocation story.** Deleting the ServiceAccount revokes its tokens;
  there is no per-token revocation short of that.

## Verification, once access is back

```sh
# 1. the SA sees what it should, and nothing it should not
oc auth can-i --list -n agma-spike | head
oc auth can-i create pods/exec -n redhat-ai-gateway-infra   # expect: no
oc auth can-i patch namespaces                              # expect: no

# 2. the documented demo path works with the SA, not kube:admin
oc apply -k demo/install/overlays/rhgaudi3s2 && oc diff -k demo/install/overlays/rhgaudi3s2
oc create job --from=cronjob/praxis-e2e praxis-e2e-manual -n agma-spike
oc logs -n agma-spike job/praxis-e2e-manual

# 3. and it still fails when it should
#    (same Job with CPU_MODEL wrong → Failed, exit 1)

# 4. the expiry is visible before it bites
oc get sa demo-operator-jkershaw -n agma-spike -o jsonpath='{.secrets}'
```

If step 2 works with the ServiceAccount, `kube:admin` stops being part of running
the demo, and item 1 in `STAGING.md` can move to Closed.
