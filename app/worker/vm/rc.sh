#!/usr/bin/env bash
# Spike D, VM side: a thin wrapper around rclone, run inside an Archil serverless-exec microVM with the
# disk mounted at $BASE. rclone itself lives on the disk ($BASE/$TOOLS_REL), installed by the first exec
# that needs it (download + SHA-256 check), so later execs start it in ~0.3 s.
#
# Every value from outside (paths, remote strings, file lists) arrives base64-encoded as an argument or
# env var and is decoded into a quoted variable; the DO never splices untrusted text into shell.
#
#   rc.sh sync <b64 src-remote> <b64 dst-rel>   copy/sync a remote into $BASE/<dst-rel>
#   rc.sh ls <b64 rel>                          {"event":"ls","files":[lsjson...]}  (excludes .tools/ and partials)
#   rc.sh hash <b64 rel> <b64 newline-list>     sha256 of the listed files under rel
#   rc.sh moveto <b64 from> <b64 to>            no-clobber rename (exit 17 if the target exists)
#   rc.sh deletefile <b64 path>
#   rc.sh purge <b64 dir>                       delete everything under dir except .tools/
#   rc.sh version
# Env for sync: MODE=sync|copy (default sync), MAX_DURATION=<s> (stop starting transfers; rclone exits 10),
#   KILL_AFTER=<n> (tests: kill -9 rclone after n files copied), FILES_FROM_B64 (newline list, relative to src),
#   TRACK_RENAMES=1, CHECKSUM=1, HASH_CHANGED=1 (sha256 every file this run copied; also after KILL_AFTER),
#   HASH_LIST_B64 (newline list relative to dst: sha256 these instead), EXTRA_B64 (NUL-separated
#   extra rclone flags, constant strings chosen by the DO), RC_CONFIG_B64 (an rclone.conf; written to /tmp, mode 600).
set -u -o pipefail
umask 022
: "${BASE:?}"; BASE=${BASE%/}
TOOLS_REL=${TOOLS_REL:-spike-d/.tools}
RCLONE_V=${RCLONE_V:-v1.76.0}
RCLONE_ZIP_SHA=${RCLONE_ZIP_SHA:-b00f00b3266c3764413afe599d3ec316f6f43b3e0ea8a0bc1d186d2133e46df7}
ALLOWED_PREFIX=${ALLOWED_PREFIX:-spike-d/}
RC="$BASE/$TOOLS_REL/rclone-$RCLONE_V"
T0=$(date +%s%3N)
ms() { echo $(( $(date +%s%3N) - T0 )); }
b64e() { printf '%s' "$1" | base64 -w0; }
b64d_into() { local __v; __v=$(printf '%s' "$2" | base64 -d 2>/dev/null; rc=$?; printf x; exit $rc) || return 1; printf -v "$1" '%s' "${__v%x}"; }
die() { printf '{"event":"error","err":"%s"}\n' "$(b64e "$1")"; exit "${2:-2}"; }
valid_rel() {
  local p=$1
  [ -n "$p" ] && [ "${#p}" -le 1024 ] || return 1
  case "$p" in /*|*//*) return 1 ;; esac
  case "/$p/" in */./*|*/../*) return 1 ;; esac
  case "$p" in "$ALLOWED_PREFIX"*|"${ALLOWED_PREFIX%/}") return 0 ;; *) return 1 ;; esac
}

ensure_rclone() {
  [ -x "$RC" ] && return 0
  local t=/tmp/rcinst s; s=$(date +%s%3N)
  mkdir -p "$t" "$BASE/$TOOLS_REL" || die "mkdir tools"
  curl -fsS --retry 3 -o "$t/r.zip" "https://downloads.rclone.org/$RCLONE_V/rclone-$RCLONE_V-linux-amd64.zip" || die "rclone download failed"
  echo "$RCLONE_ZIP_SHA  $t/r.zip" | sha256sum -c --quiet || die "rclone zip sha256 mismatch"
  unzip -q -o -j "$t/r.zip" "*/rclone" -d "$t" || die "unzip"
  cp "$t/rclone" "$RC.tmp.$$" && chmod 755 "$RC.tmp.$$" && sync "$RC.tmp.$$" && mv -f "$RC.tmp.$$" "$RC" || die "install"
  printf '{"event":"install","version":"%s","ms":%d}\n' "$RCLONE_V" $(( $(date +%s%3N) - s ))
}

common_flags() {
  CF=(--config /tmp/rclone.conf --use-json-log --stats 0 --retries 3 --low-level-retries 10)
  if [ -n "${RC_CONFIG_B64:-}" ]; then
    (umask 077; printf '%s' "$RC_CONFIG_B64" | base64 -d > /tmp/rclone.conf) || die "bad config"
  else : > /tmp/rclone.conf; fi
}

cmd_sync() {
  local src dst; b64d_into src "$1" && b64d_into dst "$2" || die "bad args"
  valid_rel "$dst" || die "invalid dst"
  ensure_rclone; common_flags
  local mode=${MODE:-sync} log=/tmp/rc.log comb=/tmp/rc.comb
  local f=("${CF[@]}" -v --log-file "$log" --combined "$comb" --partial-suffix .rcpart --exclude '*.rcpart')  # .tools lives in spike-d/, outside every store; excluding it here hid user folders named .tools
  [ -n "${MAX_DURATION:-}" ] && f+=(--max-duration "${MAX_DURATION}s" --cutoff-mode soft)
  [ "${TRACK_RENAMES:-}" = 1 ] && f+=(--track-renames)
  [ "${CHECKSUM:-}" = 1 ] && f+=(--checksum)
  # Final stats line (bytes, transfers, checks) for the DO; COUNT_CALLS=1 adds --dump headers so we can count
  # API calls by method and host (rclone redacts Authorization in dumps unless --dump auth).
  f+=(--stats 1h --stats-log-level NOTICE)
  [ "${COUNT_CALLS:-}" = 1 ] && f+=(--dump headers)
  if [ -n "${FILES_FROM_B64:-}" ]; then printf '%s' "$FILES_FROM_B64" | base64 -d > /tmp/rc.files; f+=(--files-from /tmp/rc.files --no-traverse); fi
  if [ -n "${EXTRA_B64:-}" ]; then while IFS= read -r -d '' x; do f+=("$x"); done < <(printf '%s' "$EXTRA_B64" | base64 -d); fi
  case "$mode" in sync|copy) ;; *) die "bad MODE" ;; esac
  printf '{"event":"start","mode":"%s","ms":%d}\n' "$mode" "$(ms)"
  local s; s=$(date +%s%3N); : > "$log"
  "$RC" "$mode" "$src" "$BASE/$dst" "${f[@]}" 2>/tmp/rc.err &
  local pid=$! killed=0
  if [ -n "${KILL_AFTER:-}" ]; then
    while kill -0 "$pid" 2>/dev/null; do
      if [ "$(grep -c '"msg":"Copied' "$log")" -ge "$KILL_AFTER" ]; then kill -9 "$pid"; killed=1; break; fi
      sleep 0.02
    done
  fi
  local leakp=0 leakc=0
  if [ -n "${LEAK_REV:-}" ]; then
    # Review test: while rclone runs, search every process's environment, command line and memory for a slice of
    # the real access token. LEAK_REV is the slice reversed, so this script's own env and argv are not hits.
    local C; C=$(printf %s "$LEAK_REV" | rev); sleep 0.5
    for f in /proc/[0-9]*/environ /proc/[0-9]*/cmdline; do grep -qa -- "$C" "$f" 2>/dev/null && leakp=$((leakp+1)); done
    if kill -0 "$pid" 2>/dev/null && command -v gcore >/dev/null 2>&1; then gcore -o /tmp/rc.core "$pid" >/dev/null 2>&1 && { grep -qa -- "$C" /tmp/rc.core.* && leakc=1; rm -f /tmp/rc.core.*; }; else leakc=-1; fi
  fi
  wait "$pid"; local rc=$?
  local rms=$(( $(date +%s%3N) - s ))
  if [ -n "${LEAK_REV:-}" ]; then
    local C; C=$(printf %s "$LEAK_REV" | rev)
    printf '{"event":"leak","sliceLen":%d,"procHits":%d,"rcloneCoreHit":%d,"envHits":%d,"logHits":%d,"fileHits":%d,"selfTest":%d}\n' "${#C}" "$leakp" "$leakc" \
      "$(env | grep -v '^LEAK_REV=' | grep -c -- "$C")" "$(grep -c -- "$C" "$log" /tmp/rc.err 2>/dev/null | awk -F: '{n+=$2} END {print n+0}')" \
      "$(grep -rla -- "$C" /etc /tmp /root /home /run /var /usr/local/etc /dev/shm 2>/dev/null | grep -v -e '^/tmp/rc.sh$' | wc -l)" \
      "$(printf 'x%sx' "$C" | grep -c -- "$C")"
  fi
  if [ "${COUNT_CALLS:-}" = 1 ]; then
    # One HTTP request per ">>>>>> REQUEST" block; the request line and Host follow inside the same msg.
    jq -r 'select((.msg // "") | test("^(GET|HEAD|POST|PATCH|PUT|DELETE) /")) | .msg' "$log" 2>/dev/null | awk '
      /^(GET|HEAD|POST|PATCH|PUT|DELETE) / { m=$1; p=$2; sub(/\?.*/, "", p); q=$2; }
      /^Host: / { h=$2; gsub(/\r/, "", h);
        k=m " " h " " p; if (q ~ /alt=media/) k=k " alt=media";
        gsub(/\/files\/[A-Za-z0-9_-]+/, "/files/{id}", k); gsub(/\/items\/[A-Za-z0-9!_.-]+/, "/items/{id}", k);
        sub(/ \/export\/.*/, " /export/{path}", k);
        c[k]++ }
      END { printf "{\"event\":\"calls\",\"by\":{"; n=0; for (k in c) { printf "%s\"%s\":%d", (n++?",":""), k, c[k] } print "}}" }'
  fi
  jq -c 'select(.stats != null) | {event:"stats", bytes:.stats.bytes, transfers:.stats.transfers, checks:.stats.checks, errors:.stats.errors, elapsed:.stats.elapsedTime, deletes:.stats.deletes, renames:.stats.renames}' "$log" 2>/dev/null | tail -1
  # rclone's own per-file JSON log: Copied/Deleted/Moved/errors. Drop the noise (dir mtimes, config notice).
  grep -v -e 'Set directory modification time' -e 'Config file' -e 'HTTP REQUEST' -e 'HTTP RESPONSE' "$log" | grep -e '"object"' -e '"level":"error"' -e '"level":"critical"' || true
  if [ -s /tmp/rc.err ]; then printf '{"event":"stderr","b64":"%s"}\n' "$(head -c 2000 /tmp/rc.err | base64 -w0)"; fi
  # --combined: "+ new", "* differ", "= same", "- missing on src (deleted by sync)", "! error"
  if [ -f "$comb" ]; then while IFS= read -r line; do printf '{"event":"c","s":"%s","p":"%s"}\n' "${line:0:1}" "$(b64e "${line:2}")"; done < "$comb"; fi
  local parts; parts=$(find "$BASE/$dst" -name '*.rcpart' 2>/dev/null | wc -l)
  printf '{"event":"rclone","exit":%d,"killed":%d,"ms":%d,"partials":%d}\n' "$rc" "$killed" "$rms" "$parts"
  if [ -n "${HASH_LIST_B64:-}" ]; then
    printf '%s' "$HASH_LIST_B64" | base64 -d > /tmp/rc.changed
  elif [ "${HASH_CHANGED:-}" = 1 ]; then
    jq -r 'select((.msg // "") | startswith("Copied")) | .object' "$log" > /tmp/rc.changed 2>/dev/null || true
  fi
  if [ -s /tmp/rc.changed ] 2>/dev/null && { [ -n "${HASH_LIST_B64:-}" ] || [ "${HASH_CHANGED:-}" = 1 ]; }; then
      printf '{"event":"hashes","files":'
      "$RC" lsjson "${CF[@]}" -R --files-only --hash --hash-type sha256 --files-from-raw /tmp/rc.changed --no-traverse "$BASE/$dst" | tr -d '\n'
      printf '}\n'
  fi
  printf '{"event":"end","ms":%d}\n' "$(ms)"
  exit "$rc"
}

cmd_ls() {
  local d; b64d_into d "$1" || die "bad arg"; d=${d%/}; valid_rel "$d" || die "invalid dir"
  ensure_rclone; common_flags
  printf '{"event":"ls","files":'
  if [ -d "$BASE/$d" ]; then "$RC" lsjson "${CF[@]}" -R --files-only --exclude '.tools/**' --exclude '*.rcpart' "$BASE/$d" | tr -d '\n'; else printf '[]'; fi
  printf ',"ms":%d}\n' "$(ms)"
}

cmd_hash() {
  local d l; b64d_into d "$1" && b64d_into l "$2" || die "bad arg"; d=${d%/}; valid_rel "$d" || die "invalid dir"
  ensure_rclone; common_flags; printf '%s\n' "$l" > /tmp/rc.h
  printf '{"event":"hashes","files":'; "$RC" lsjson "${CF[@]}" -R --files-only --hash --hash-type sha256 --files-from-raw /tmp/rc.h --no-traverse "$BASE/$d" | tr -d '\n'; printf '}\n'
}

cmd_moveto() {
  local a b; b64d_into a "$1" && b64d_into b "$2" || die "bad args"; valid_rel "$a" && valid_rel "$b" || die "invalid path"
  ensure_rclone; common_flags
  [ -e "$BASE/$b" ] && die "conflict: target exists" 17
  "$RC" moveto "${CF[@]}" "$BASE/$a" "$BASE/$b" 2>/tmp/rc.err || die "moveto: $(head -c 300 /tmp/rc.err)" 5
  printf '{"event":"moved"}\n'
}

cmd_deletefile() {
  local p; b64d_into p "$1" || die "bad arg"; valid_rel "$p" || die "invalid path"
  ensure_rclone; common_flags
  local existed=false; [ -e "$BASE/$p" ] && existed=true
  if $existed; then "$RC" deletefile "${CF[@]}" "$BASE/$p" 2>/tmp/rc.err || die "deletefile: $(head -c 300 /tmp/rc.err)" 5; fi
  printf '{"event":"removed","existed":%s}\n' "$existed"
}

cmd_purge() {
  local d; b64d_into d "$1" || die "bad arg"; d=${d%/}; valid_rel "$d" || die "invalid dir"
  ensure_rclone; common_flags
  local n=0
  if [ -d "$BASE/$d" ]; then
    n=$(find "$BASE/$d" -type f -not -path '*/.tools/*' | wc -l)
    "$RC" delete "${CF[@]}" --exclude '.tools/**' --rmdirs "$BASE/$d" 2>/tmp/rc.err || die "purge: $(head -c 300 /tmp/rc.err)" 5
  fi
  printf '{"event":"purged","files":%d}\n' "$n"
}

cmd_check() { # rclone check <remote> <dst>: compares by hash where both sides have one, else size
  local src dst; b64d_into src "$1" && b64d_into dst "$2" || die "bad args"; valid_rel "$dst" || die "invalid dst"
  ensure_rclone; common_flags
  local f=("${CF[@]}" --combined /tmp/rc.chk --exclude '.tools/**' --exclude '*.rcpart')
  if [ -n "${EXTRA_B64:-}" ]; then while IFS= read -r -d '' x; do f+=("$x"); done < <(printf '%s' "$EXTRA_B64" | base64 -d); fi
  "$RC" check "$src" "$BASE/$dst" "${f[@]}" 2>/tmp/rc.err; local rc=$?
  if [ -f /tmp/rc.chk ]; then while IFS= read -r line; do printf '{"event":"c","s":"%s","p":"%s"}\n' "${line:0:1}" "$(b64e "${line:2}")"; done < /tmp/rc.chk; fi
  grep -E '"level":"(error|notice)"' /tmp/rc.err | grep -v 'Config file' | head -50
  printf '{"event":"check","exit":%d,"ms":%d}\n' "$rc" "$(ms)"
}

cmd_lsremote() { # lsremote <remote> <parent-remote> <leaf>: IDs under a remote, and the folder's own ID (from its parent)
  local src par leaf; b64d_into src "$1" && b64d_into par "$2" && b64d_into leaf "$3" || die "bad args"
  ensure_rclone; common_flags
  printf '{"event":"remote","rootId":'
  "$RC" lsjson "${CF[@]}" --dirs-only "$par" 2>/tmp/rc.err | jq -c --arg n "$leaf" '[.[] | select(.Name == $n) | .ID] | .[0]' | tr -d '\n' || printf 'null'
  printf ',"files":'
  "$RC" lsjson "${CF[@]}" -R --fast-list --no-mimetype "$src" 2>>/tmp/rc.err | jq -c '[.[] | {p:.Path, id:.ID, d:.IsDir, s:.Size, t:.ModTime}]' | tr -d '\n' || printf '[]'
  printf ',"ms":%d}\n' "$(ms)"
}

cmd_fetchid() { # fetchid <b64 drive-file-id> <b64 dst-rel> <size> <b64 modtime-iso>: resumable Range download (Drive alt=media)
  local id dst size mt; b64d_into id "$1" && b64d_into dst "$2" && b64d_into size "$3" && b64d_into mt "$4" || die "bad args"
  case "$id" in *[!A-Za-z0-9_-]*|"") die "bad id" ;; esac
  case "$size" in *[!0-9]*|"") die "bad size" ;; esac
  valid_rel "$dst" || die "invalid dst"
  local dest="$BASE/$dst" part; part="$(dirname "$dest")/.$(basename "$dest").resume.rcpart"
  mkdir -p "$(dirname "$dest")" || die "mkdir"
  local from=0; [ -f "$part" ] && from=$(stat -c %s "$part")
  local rc=0 maxt=${MAX_DURATION:-240}
  if [ "$from" -lt "$size" ]; then
    # No Authorization here: Archil's egress proxy adds the Drive token for www.googleapis.com.
    curl -fsS --retry 3 --retry-max-time "$maxt" --max-time "$maxt" ${LIMIT_RATE:+--limit-rate "$LIMIT_RATE"} \
      --continue-at - -o "$part" "https://www.googleapis.com/drive/v3/files/$id?alt=media" 2>/tmp/rc.err; rc=$?
  fi
  local now=0; [ -f "$part" ] && now=$(stat -c %s "$part")
  printf '{"event":"fetch","from":%d,"now":%d,"size":%d,"curl":%d,"err":"%s","ms":%d}\n' "$from" "$now" "$size" "$rc" "$(head -c 200 /tmp/rc.err | base64 -w0)" "$(ms)"
  if [ "$now" -eq "$size" ]; then
    local md5; md5=$(md5sum "$part" | cut -d' ' -f1)
    sync "$part"; mv -f -T "$part" "$dest" && touch -d "$mt" "$dest"
    printf '{"event":"fetched","md5":"%s","ms":%d}\n' "$md5" "$(ms)"; exit 0
  fi
  [ "$now" -gt "$size" ] && { rm -f "$part"; die "part larger than file" 5; }
  exit 75
}

case "${1:-}" in
  fetchid) cmd_fetchid "${2:?}" "${3:?}" "${4:?}" "${5:?}" ;;
  lsremote) cmd_lsremote "${2:?}" "${3:?}" "${4:?}" ;;
  check) cmd_check "${2:?}" "${3:?}" ;;
  sync)
    # Archil returns at most 4 MiB of stdout (and still exit 0), so the full event stream also goes to a run
    # file on the disk (outside every synced folder); the DO reads it over S3 when stdout came back cut.
    RUNREL="${ALLOWED_PREFIX%/}/.runs/$(date +%Y%m%dT%H%M%S)-$$-$RANDOM.jsonl"
    mkdir -p "$BASE/${ALLOWED_PREFIX%/}/.runs" && find "$BASE/${ALLOWED_PREFIX%/}/.runs" -type f -mmin +1440 -delete 2>/dev/null
    printf '{"event":"runfile","key":"%s"}\n' "$RUNREL"
    cmd_sync "${2:?}" "${3:?}" | tee "$BASE/$RUNREL"; rc=${PIPESTATUS[0]}; sync "$BASE/$RUNREL" 2>/dev/null; exit "$rc" ;;
  ls) cmd_ls "${2:?}" ;;
  hash) cmd_hash "${2:?}" "${3:?}" ;;
  moveto) cmd_moveto "${2:?}" "${3:?}" ;;
  deletefile) cmd_deletefile "${2:?}" ;;
  purge) cmd_purge "${2:?}" ;;
  version) ensure_rclone; "$RC" version | head -1 ;;
  *) die "unknown subcommand" 64 ;;
esac
