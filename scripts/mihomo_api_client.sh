#!/usr/bin/env sh
set -eu

usage() {
  echo "usage:" >&2
  echo "  $0 list <controller_url|unix:///path/to.sock> [--secret token]" >&2
  echo "  $0 clear <controller_url|unix:///path/to.sock> [--secret token] [--group name]" >&2
  echo "  $0 discover [keyword...]" >&2
  echo "examples:" >&2
  echo "  $0 list http://127.0.0.1:9090" >&2
  echo "  $0 list http://127.0.0.1:9090 --secret mytoken" >&2
  echo "  $0 clear unix:///Users/me/mihomo.sock --secret mytoken" >&2
  echo "  $0 clear http://127.0.0.1:9090 --secret mytoken --group \"My Group\"" >&2
  echo "  $0 discover mihomo-party" >&2
}

if [ "$#" -eq 0 ]; then
  usage
  exit 1
fi

command=$1
shift || true

if [ "$command" = "discover" ]; then
  if [ "$#" -gt 0 ]; then
    keyword=$(printf '%s' "$*" | tr ' ' '|')
  else
    keyword="mihomo|mihomo-party"
  fi

  if command -v lsof >/dev/null 2>&1; then
    tcp_out=$(lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | grep -Ei "$keyword" || true)
    unix_out=$(lsof -nP -U 2>/dev/null | grep -Ei "$keyword" || true)
    if [ -n "$tcp_out$unix_out" ]; then
      echo "tcp_listen:"
      printf '%s\n' "$tcp_out"
      echo "unix_sockets:"
      printf '%s\n' "$unix_out"
      exit 0
    fi
  fi

  if command -v netstat >/dev/null 2>&1; then
    echo "tcp_listen:"
    netstat -an 2>/dev/null | grep LISTEN | grep -Ei "$keyword" || true
    echo "unix_sockets:"
    netstat -an 2>/dev/null | grep -Ei "$keyword" || true
    exit 0
  fi

  echo "error: neither lsof nor netstat is available" >&2
  exit 1
fi

if [ "$#" -lt 1 ]; then
  usage
  exit 1
fi

controller_url=$1
shift || true

secret=""
group_name=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --secret)
      if [ -z "${2-}" ]; then
        echo "error: --secret requires a value" >&2
        exit 1
      fi
      secret=$2
      shift 2
      ;;
    --group)
      if [ -z "${2-}" ]; then
        echo "error: --group requires a value" >&2
        exit 1
      fi
      group_name=$2
      shift 2
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

curl_cmd="curl -fsS"
url_base="$controller_url"

case "$controller_url" in
  unix://*)
    socket_path=${controller_url#unix://}
    url_base="http://localhost"
    curl_cmd="curl -fsS --unix-socket $socket_path"
    ;;
esac

if [ -n "$secret" ]; then
  auth_header="Authorization: Bearer $secret"
  fetch_proxies() {
    $curl_cmd -H "$auth_header" "$url_base/proxies"
  }
  delete_proxy() {
    $curl_cmd -H "$auth_header" -X DELETE "$url_base/proxies/$1"
  }
else
  fetch_proxies() {
    $curl_cmd "$url_base/proxies"
  }
  delete_proxy() {
    $curl_cmd -X DELETE "$url_base/proxies/$1"
  }
fi

case "$command" in
  list)
    fetch_proxies \
      | jq -r '.proxies | keys[]' \
      | sort -u
    ;;
  clear)
    proxies_json=$(fetch_proxies)

    selectors=$(printf '%s' "$proxies_json" | jq -r '.proxies | to_entries[] | select(.value.all != null and .value.type == "Selector") | .key')
    if [ -n "$selectors" ]; then
      echo "warning: Selector groups cannot be cleared via DELETE /proxies/{name}; skipping:" >&2
      echo "$selectors" | sed 's/^/  - /' >&2
    fi

    if [ -n "$group_name" ]; then
      encoded=$(jq -nr --arg v "$group_name" '$v|@uri')
      if delete_proxy "$encoded" >/dev/null; then
        echo "cleared: $group_name"
      else
        echo "failed: $group_name" >&2
      fi
      exit 0
    fi

    printf '%s' "$proxies_json" \
      | jq -r '.proxies | to_entries[] | select(.value.all != null and .value.type != "Selector") | "\(.key)\t\(.key|@uri)"' \
      | while IFS=$'\t' read -r name encoded; do
          if [ -z "$name" ]; then
            continue
          fi

          if delete_proxy "$encoded" >/dev/null; then
            echo "cleared: $name"
          else
            echo "failed: $name" >&2
          fi
        done
    ;;
  *)
    usage
    exit 1
    ;;
esac
