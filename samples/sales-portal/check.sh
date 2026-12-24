#!/bin/bash
# 仮想マシンの中で動かす確認（実行コマンド）。結果を 1 行の JSON で出す。判定はワークフローが行う。
#
# 引数: ストレージアカウントの名前
#
# - web: 自分の Web サーバーが応答する
# - dns: ストレージの名前が、プライベート エンドポイントの IP（プライベートなアドレス）に解決される
# - write / read: マネージド ID で、プライベート エンドポイント経由で、BLOB を書いて読める（共有キーは使わない）
# - internet: 許可していないインターネットの宛先には、出られない（corp のスポークは、ファイアウォールか、出口なし）
set -u
storage="$1"
host="${storage}.blob.core.windows.net"

json_get() { python3 -c 'import json, sys; print(json.load(sys.stdin).get(sys.argv[1], ""))' "$1"; }

# 起動直後は、Web サーバーと名前解決の登録（基盤のポリシー）が、まだのことがある。少し待つ。
web=0
for _ in $(seq 1 30); do
  if curl -fsS --max-time 5 http://127.0.0.1:8080/ | grep -q 'sample is running'; then web=1; break; fi
  sleep 10
done

address=""
for _ in $(seq 1 60); do
  address="$(getent hosts "$host" | awk '{print $1; exit}')"
  case "$address" in 10.* | 172.1[6-9].* | 172.2[0-9].* | 172.3[01].* | 192.168.*) break ;; esac
  sleep 15
done

token="$(curl -fsS -H Metadata:true --max-time 10 \
  'http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https://storage.azure.com/' |
  json_get access_token)"

# 権限の割り当ては、効くまで数分かかる。
stamp="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
write=000
for _ in $(seq 1 20); do
  write="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 15 -X PUT \
    -H "Authorization: Bearer ${token}" -H 'x-ms-version: 2023-11-03' -H 'x-ms-blob-type: BlockBlob' \
    --data "checked at ${stamp}" "https://${host}/data/check.txt")"
  [ "$write" = 201 ] && break
  sleep 15
done
read_back="$(curl -sS --max-time 15 -H "Authorization: Bearer ${token}" -H 'x-ms-version: 2023-11-03' \
  "https://${host}/data/check.txt")"
read=0
[ "$read_back" = "checked at ${stamp}" ] && read=1

internet="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 https://www.microsoft.com/ 2>/dev/null)"

printf '{"web": %s, "dns": "%s", "write": "%s", "read": %s, "internet": "%s"}\n' \
  "$web" "$address" "$write" "$read" "${internet:-000}"
