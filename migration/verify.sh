set -u
echo "== identity =="
id
echo "== src top-level =="
ls -la /src | head -40
echo "== dst top-level =="
ls -la /dst | head -40
echo "== du =="
du -sb /src
du -sb /dst
echo "== df =="
df -h /src /dst
echo "== hashing =="
for f in $(ls /src/*.safetensors 2>/dev/null | xargs -n1 basename) model.safetensors.index.json config.json tokenizer.json tokenizer_config.json generation_config.json merges.txt vocab.json; do
  if [ ! -f /src/$f ]; then echo "RESULT MISSING_IN_SRC 0 - - $f"; continue; fi
  if [ ! -f /dst/$f ]; then echo "RESULT MISSING_IN_DST 0 - - $f"; continue; fi
  sz=$(stat -c%s /src/$f)
  echo "progress: start $f ($sz bytes)"
  a=$(sha256sum /src/$f | cut -d' ' -f1)
  b=$(sha256sum /dst/$f | cut -d' ' -f1)
  if [ "$a" = "$b" ]; then r=MATCH; else r=MISMATCH; fi
  echo "RESULT $r $sz $a $b $f"
  echo "progress: done $f"
done
echo "== also checking .cache presence in dst =="
du -sb /dst/.cache 2>/dev/null || echo "no /dst/.cache"
echo "== DONE =="
