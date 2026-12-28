#!/usr/bin/env bash
set -euo pipefail

CONFIG_FILE="${OPENCLAW_HANDOFF_ENV:-${XDG_CONFIG_HOME:-$HOME/.config}/openclaw/team-handoff.env}"
if [ -f "$CONFIG_FILE" ]; then
  # The file supplies defaults only; variables already in the environment win.
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|'#'*) continue ;; esac
    key="${line%%=*}"; value="${line#*=}"
    case "$key" in OPENCLAW_HANDOFF_*) ;; *) continue ;; esac
    # Allow the documented `KEY=value   # comment` form: drop a whitespace-prefixed comment and padding.
    value="$(printf '%s' "$value" | sed -E 's/[[:space:]]+#.*$//; s/[[:space:]]+$//; s/^[[:space:]]+//')"
    if [ -z "${!key+x}" ]; then
      export "$key=$value"
    fi
  done < "$CONFIG_FILE"
fi

expand_home() {
  # Config values are exported without shell expansion; honor a leading ~ ourselves.
  case "$1" in "~") printf '%s' "$HOME" ;; "~/"*) printf '%s%s' "$HOME" "${1#\~}" ;; *) printf '%s' "$1" ;; esac
}

URL="${OPENCLAW_HANDOFF_URL:-}"
AGENT_DEFAULT="${OPENCLAW_HANDOFF_AGENT:-main}"
PROJECT_DEFAULT="${OPENCLAW_HANDOFF_PROJECT:-}"
PROFILE_DIR="$(expand_home "${OPENCLAW_HANDOFF_PROFILE_DIR:-$HOME/.openclaw/profiles/team}")"
CLI="$(expand_home "${OPENCLAW_HANDOFF_CLI:-openclaw}")"
SSH_HOST="${OPENCLAW_HANDOFF_SSH_HOST:-}"
REMOTE_CLI="${OPENCLAW_HANDOFF_REMOTE_CLI:-openclaw}"
REMOTE_USER="${OPENCLAW_HANDOFF_REMOTE_USER:-openclaw}"
CLOUDFLARED="$(expand_home "${OPENCLAW_HANDOFF_CLOUDFLARED:-}")"

usage() {
  cat <<'EOF'
Usage:
  team-handoff.sh probe [--via profile|ssh]
  team-handoff.sh create --label <text> --message-file <path> [--name <worktree>] [--base <ref>]
                         [--agent <id>] [--project <id>] [--via profile|ssh] [--dry-run]
  team-handoff.sh status <sessionKey> [--via profile|ssh]
  team-handoff.sh archive <sessionKey> <sessionId> [--via profile|ssh]

Config: ${XDG_CONFIG_HOME:-~/.config}/openclaw/team-handoff.env (OPENCLAW_HANDOFF_URL, _AGENT,
_PROJECT, _CLI, _PROFILE_DIR, _SSH_HOST, _REMOTE_CLI, _REMOTE_USER, _CLOUDFLARED)
EOF
}

require_url() {
  [ -n "$URL" ] || { echo "OPENCLAW_HANDOFF_URL is not set (see SKILL.md setup)" >&2; exit 2; }
}

ws_url() {
  printf '%s' "$URL" | sed -e 's#^https://#wss://#' -e 's#^http://#ws://#'
}

ensure_profile() {
  local config="$PROFILE_DIR/openclaw.json" bin=""
  if [ ! -f "$config" ]; then
    bin="${CLOUDFLARED:-$(command -v cloudflared || true)}"
    [ -n "$bin" ] || { echo "cloudflared not found; install it or set OPENCLAW_HANDOFF_CLOUDFLARED" >&2; return 2; }
  fi
  printf '%s\0%s' "$config" "$bin" | run_helper profile "$URL" "$(ws_url)" || return 2
}

run_helper() {
  if [[ "$helper_dir" = bytes:* ]]; then
    node --preserve-symlinks --preserve-symlinks-main /proc/self/fd/8/team-handoff.mjs "$@" 8<"${helper_dir#bytes:}"
  else
    node "${helper_dir}team-handoff.mjs" "$@"
  fi
}

remote_word() {
  local quote="'" escaped="'\\''"
  printf "'%s'" "${1//$quote/$escaped}"
}

remote_cli_word() {
  local home
  case "$1" in
    "~/"*) printf '"$HOME"/'; remote_word "${1#\~/}" ;;
    '$HOME/'*) printf '"$HOME"/'; remote_word "${1#\$HOME/}" ;;
    '${HOME}/'*) printf '"$HOME"/'; remote_word "${1#*\}/}" ;;
    '~'*/*)
      home="${1%%/*}"
      if [[ "$home" =~ ^~[a-zA-Z0-9_.-]+$ ]]; then
        printf '%s/' "$home"
        remote_word "${1#*/}"
      else
        remote_word "$1"
      fi ;;
    *) remote_word "$1" ;;
  esac
}

message_charset() {
  local setting="${LC_ALL:-${LC_CTYPE:-${LANG:-C}}}" info charset candidate
  case "${PYTHONUTF8:-}:$setting" in 1:*|:C|:POSIX) printf 'UTF-8'; return ;; esac
  local -a locale_command=(locale)
  if ! command -v locale >/dev/null 2>&1; then locale_command=(command -p locale); fi
  if info="$("${locale_command[@]}" charmap 2>&1)"; then
    charset="${info##*$'\n'}"
    case "$charset" in
      ASCII|US-ASCII|ANSI_X3.4-1968)
        # glibc warns on fallback. macOS silently reports the effective LC_CTYPE.
        if [[ "$info" != "$charset" || "$("${locale_command[@]}" 2>/dev/null)" == *'LC_CTYPE="C"'* ]]; then setting=C; fi
        charset=US-ASCII ;;
    esac
  elif [[ "$setting" = C || "$setting" = POSIX ]]; then
    charset=US-ASCII
  else
    case ".${setting%%@*}" in *.[Uu][Tt][Ff]-8|*.[Uu][Tt][Ff]8) printf 'UTF-8'; return ;; esac
    echo "Cannot determine the message encoding. Install locale, or save the file as UTF-8 and set PYTHONUTF8=1." >&2
    return 1
  fi
  case "${PYTHONUTF8:-}:$setting" in :C|:POSIX) printf 'UTF-8'; return ;; esac
  # Darwin libc preserves POSIX, which Python 3.14 does not coerce to UTF-8.
  if [[ -z "${LC_ALL:-}" && "${PYTHONCOERCECLOCALE:-}" != 0 &&
      ( "$setting" = C || ( "$setting" = POSIX && "$OSTYPE" != darwin* ) ) ]]; then
    local probe=$'\xc3\xa9'
    for candidate in C.UTF-8 C.utf8 UTF-8; do
      # Bash counts the two bytes as one character only after a successful UTF-8 selection.
      if (LC_ALL=C; LC_ALL="$candidate"; [ "${#probe}" -eq 1 ]) 2>/dev/null; then printf 'UTF-8'; return; fi
    done
  fi
  printf '%s' "$charset"
}

gateway_call() {
  local via="$1" method="$2" params="$3"
  case "$via" in
    profile)
      require_url
      # Callers evaluate gateway_call inside an assignment, where set -e does not apply.
      ensure_profile || return $?
      command -v "$CLI" >/dev/null 2>&1 || [ -x "$CLI" ] || { echo "OpenClaw CLI not found: $CLI (set OPENCLAW_HANDOFF_CLI)" >&2; return 2; }
      # Inherited Gateway overrides outrank gateway.remote.url; the validated profile must decide the target.
      env -u OPENCLAW_GATEWAY_URL -u OPENCLAW_GATEWAY_TOKEN -u OPENCLAW_GATEWAY_PASSWORD \
        OPENCLAW_STATE_DIR="$PROFILE_DIR" OPENCLAW_CONFIG_PATH="$PROFILE_DIR/openclaw.json" \
        "$CLI" gateway call "$method" --json --timeout 120000 --params "$params" 2>&1
      ;;
    ssh)
      [ -n "$SSH_HOST" ] || { echo "OPENCLAW_HANDOFF_SSH_HOST is not set; the SSH fallback is opt-in" >&2; return 2; }
      # The payload travels on stdin and stays in the remote shell's memory; no shared temp file.
      printf '%s' "$params" | ssh -o BatchMode=yes -- "$SSH_HOST" "params=\$(cat); sudo -n -u $(remote_word "$REMOTE_USER") -H $(remote_cli_word "$REMOTE_CLI") gateway call $method --json --timeout 120000 --params \"\$params\" 2>&1"
      ;;
    *) echo "unknown --via $via" >&2; return 2 ;;
  esac
}

cmd="${1:-}"; shift || true
case "$cmd" in -h|--help) usage; exit 0 ;; esac
via=profile; label=""; name=""; base="origin/main"; message_file=""; agent="$AGENT_DEFAULT"; project="$PROJECT_DEFAULT"; dry=0
positional=()
while [ $# -gt 0 ]; do
  case "$1" in
    --via|--label|--name|--base|--message-file|--agent|--project)
      if [[ ! "${2:-}" =~ [^[:space:]] || "$2" == --* || "$2" == -h ]]; then
        echo "$1 requires a nonblank value" >&2
        exit 2
      fi ;;
  esac
  case "$1" in
    --via) via="$2"; shift 2 ;;
    --label) label="$2"; shift 2 ;;
    --name) name="$2"; shift 2 ;;
    --base) base="$2"; shift 2 ;;
    --message-file) message_file="$2"; shift 2 ;;
    --agent) agent="$2"; shift 2 ;;
    --project) project="$2"; shift 2 ;;
    --dry-run) dry=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --*) echo "unknown option: $1" >&2; exit 2 ;;
    *) [[ "$1" =~ [^[:space:]] ]] || { echo "blank session key or ID" >&2; exit 2; }
       positional+=("$1"); shift ;;
  esac
done

case "$cmd" in
  probe|create|status|archive)
    if ! command -v node >/dev/null || ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 22 ? 0 : 1)'; then
      echo "Team Handoff requires Node.js 22 or newer. Install Node.js on the local Bash PATH and retry." >&2
      exit 2
    fi
    helper_dir="$(printf '%s' "${BASH_SOURCE[0]}" | node -e '
      const fs = require("node:fs");
      const script = fs.realpathSync.native(fs.readFileSync(0), { encoding: "buffer" });
      const dir = script.subarray(0, script.lastIndexOf(0x2f) + 1);
      if (!require("node:buffer").isUtf8(dir)) process.stdout.write("bytes:");
      process.stdout.write(dir);
    ')"
    if [[ "$helper_dir" = bytes:* && ! -d /proc/self/fd ]]; then
      echo "This installation path contains non-UTF-8 bytes. Move Team Handoff to a UTF-8 path." >&2
      exit 2
    fi
    ;;
esac

case "$cmd" in
  probe)
    out="$(gateway_call "$via" health '{}')" || { printf '%s\n' "$out" >&2; exit 1; }
    printf '%s' "$out" | run_helper probe
    ;;
  create)
    [ -n "$label" ] && [ -n "$message_file" ] || { usage; exit 2; }
    [ -n "$project" ] || { echo "no project id: pass --project or set OPENCLAW_HANDOFF_PROJECT" >&2; exit 2; }
    [ -f "$message_file" ] || { echo "no such message file: $message_file" >&2; exit 2; }
    charset="$(message_charset)"
    params="$(printf '%s\0' "$agent" "$project" "$label" "$name" "$base" |
      run_helper create-params "$dry" "$charset" "$message_file" 3< "$message_file")"
    if [ "$dry" = 1 ]; then printf '%s\n' "$params"; exit 0; fi
    [ "$via" = ssh ] || require_url
    out="$(gateway_call "$via" sessions.create "$params")" || { printf '%s\n' "$out" >&2; exit 1; }
    printf '%s' "$out" | run_helper created "$URL" "$via" "$charset" 3< <(printf '%s\0' "$agent" "$label")
    ;;
  status)
    key="${positional[0]:-}"; [ -n "$key" ] || { usage; exit 2; }
    params="$(run_helper status-params "$key")"
    out="$(gateway_call "$via" chat.history "$params")" || { printf '%s\n' "$out" >&2; exit 1; }
    printf '%s' "$out" | run_helper status
    ;;
  archive)
    key="${positional[0]:-}"; sid="${positional[1]:-}"; [ -n "$key" ] && [ -n "$sid" ] || { usage; exit 2; }
    params="$(run_helper archive-params "$key" "$sid")"
    out="$(gateway_call "$via" sessions.patch "$params")" || { printf '%s\n' "$out" >&2; exit 1; }
    printf '%s' "$out" | run_helper archive
    ;;
  *) usage; exit 2 ;;
esac
