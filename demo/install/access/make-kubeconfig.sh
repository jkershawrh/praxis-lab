#!/bin/sh
# Turn a short-lived admin session into a ServiceAccount kubeconfig.
#
#   demo/install/access/make-kubeconfig.sh <service-account> [options]
#
# Options:
#   --by-ip            use the node IP and verify TLS against the hostname
#                      (fixes the macOS resolver that answers NXDOMAIN for
#                      fm2aihpcsed.com without needing /etc/hosts)
#   --duration=<d>     token lifetime, default 24h; the API server caps it
#   --server=<url>     cluster API URL, default below
#   --output=<path>    kubeconfig path, default ~/.kube/config-rhgaudi3s2
#   --namespace=<ns>   namespace the ServiceAccount lives in, default agma-spike
#
# Needs one *working* session first (today: a fresh `kube:admin` token) to mint
# the ServiceAccount token. After that, use the file this writes — and prefer
# running the demo with it, so `oc` stops being cluster-admin.
#
# The token is never printed, never passed in argv, and never left in a
# world-readable file. It is written to a 0700 temp dir, used to build the
# kubeconfig, and deleted. The output file is chmod 600.
#
# Not executed against the cluster yet — see ACCESS.md.

set -eu

SA=""
BY_IP=0
DURATION="24h"
SERVER="https://api.rhgaudi3s2.fm2aihpcsed.com:6443"
NS="agma-spike"
OUT=""

usage() {
  /usr/bin/sed -n '2,22p' "$0" | /usr/bin/sed 's/^# \{0,1\}//'
  exit 1
}

while [ $# -gt 0 ]; do
  case "$1" in
    --by-ip) BY_IP=1 ;;
    --duration=*) DURATION="${1#*=}" ;;
    --server=*) SERVER="${1#*=}" ;;
    --output=*) OUT="${1#*=}" ;;
    --namespace=*) NS="${1#*=}" ;;
    -h|--help) usage ;;
    -*) echo "unknown option: $1" >&2; usage ;;
    *) [ -z "$SA" ] && SA="$1" || { echo "unexpected argument: $1" >&2; usage; } ;;
  esac
  shift
done

[ -n "$SA" ] || usage
[ -n "$OUT" ] || OUT="$HOME/.kube/config-rhgaudi3s2"

OC=${OC:-$(command -v oc || echo /Users/jkershaw/bin/oc)}
[ -x "$OC" ] || { echo "oc not found; set OC=/path/to/oc" >&2; exit 1; }

# The hostname the certificate is issued for. --by-ip keeps this as the
# tls-server-name and swaps only the address, so verification is unchanged.
TLS_NAME=$(printf '%s' "$SERVER" | /usr/bin/sed -E 's#^https?://([^/:]+).*#\1#')

if [ "$BY_IP" = "1" ]; then
  IP=$(/usr/bin/dig +short +time=4 +tries=1 "@192.168.1.1" "$TLS_NAME" 2>/dev/null | /usr/bin/head -1)
  [ -n "$IP" ] || { echo "could not resolve $TLS_NAME via the lab DNS server" >&2; exit 1; }
  SERVER="https://$IP:6443"
  echo "using address $IP, verifying certificate for $TLS_NAME"
fi

# Fail early and clearly if the session that mints the token is dead, rather
# than halfway through writing a kubeconfig.
if ! "$OC" whoami >/dev/null 2>&1; then
  echo "no working session to mint a token with: run 'oc login' first" >&2
  exit 1
fi

CA=$("$OC" config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' 2>/dev/null || true)
[ -n "$CA" ] || { echo "current kubeconfig carries no cluster CA to copy" >&2; exit 1; }

TMP=$(mktemp -d "${TMPDIR:-/tmp}/praxis-kubeconfig.XXXXXX")
trap 'rm -rf "$TMP"' EXIT INT TERM

COUNT=$("$OC" -n "$NS" get serviceaccount "$SA" -o name 2>/dev/null | wc -l | /usr/bin/tr -d ' ')
[ "$COUNT" = "1" ] || { echo "no serviceaccount/$SA in $NS" >&2; exit 1; }

"$OC" -n "$NS" create token "$SA" --duration="$DURATION" >"$TMP/token"
/usr/bin/chmod 600 "$TMP/token"
printf '%s' "$CA" >"$TMP/ca.b64"

# Build the file in python rather than with `oc config set-credentials --token`,
# so the token never appears in a process argument list.
/usr/bin/python3 - "$TMP/token" "$TMP/ca.b64" "$SERVER" "$TLS_NAME" "$NS" "$SA" "$BY_IP" "$TMP/config" <<'PY'
import base64, json, sys, time, datetime

tok_path, ca_path, server, tls_name, ns, sa, by_ip, out = sys.argv[1:9]
token = open(tok_path).read().strip()
ca_b64 = open(ca_path).read().strip()
ctx = f"{sa}@{ns}"

cluster = {"server": server, "certificate-authority-data": ca_b64}
if by_ip == "1":
    cluster["tls-server-name"] = tls_name

cfg = {
    "apiVersion": "v1",
    "kind": "Config",
    "preferences": {},
    "clusters": [{"name": "rhgaudi3s2", "cluster": cluster}],
    "users": [{"name": ctx, "user": {"token": token}}],
    "contexts": [{"name": ctx, "context": {"cluster": "rhgaudi3s2", "user": ctx, "namespace": ns}}],
    "current-context": ctx,
}
with open(out, "w") as f:
    json.dump(cfg, f, indent=2)

# Report the expiry, which is the whole point of this script, without echoing
# the credential itself.
try:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    exp = json.loads(base64.urlsafe_b64decode(payload)).get("exp")
    if exp:
        when = datetime.datetime.fromtimestamp(exp, datetime.timezone.utc)
        print(f"expires: {when:%Y-%m-%d %H:%M UTC}")
except Exception:
    print("expires: unknown (token is not a decodable JWT)")
PY

/usr/bin/chmod 600 "$TMP/config"
/usr/bin/mkdir -p "$(/usr/bin/dirname "$OUT")"
/usr/bin/mv "$TMP/config" "$OUT"
/usr/bin/chmod 600 "$OUT"

echo "identity: $SA (namespace $NS)"
echo "context:  $SA@$NS -> $SERVER"
echo "wrote:    $OUT"
echo
echo "export KUBECONFIG=$OUT && oc whoami"
