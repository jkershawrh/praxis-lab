set -u
echo "== identity =="
id
echo "== writability test =="
touch /dst/.wtest 2>&1 && echo "write ok" && rm -f /dst/.wtest
echo "== du before (top-level, apparent bytes) =="
du -sb /dst
du -sb /dst/.cache 2>/dev/null || echo "no .cache"
for d in /dst/* /dst/.[!.]*; do [ "$d" = /dst/.cache ] && continue; [ -e "$d" ] && du -sb "$d"; done
echo "== df before =="
df -h /dst
df -B1 /dst | tail -1
echo "== removing /dst/.cache =="
rm -rf /dst/.cache || echo "RM_FAILED"
echo "rc=$?"
echo "== du after =="
du -sb /dst
echo "== df after =="
df -h /dst
df -B1 /dst | tail -1
echo "== final listing =="
ls -la /dst
echo "== leftover check =="
[ -e /dst/.cache ] && echo "STILL_THERE" || echo "cache_gone"
echo "== DONE =="
