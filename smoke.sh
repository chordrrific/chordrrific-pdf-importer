#!/usr/bin/env bash
# Smoke tests for the PDF importer provider. Requires curl and python3.
# Usage: ./smoke.sh [base_url]   (default http://127.0.0.1:8099)
set -euo pipefail

BASE="${1:-http://127.0.0.1:8099}"
TOKEN="${PROVIDER_TOKEN:-dev-token}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PASS=0
FAIL=0

check() { # name expected actual
	if [ "$2" = "$3" ]; then
		PASS=$((PASS + 1))
		echo "ok   - $1 ($3)"
	else
		FAIL=$((FAIL + 1))
		echo "FAIL - $1 (expected $2, got $3)"
	fi
}

code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }

check "discovery returns 200" 200 \
	"$(code "$BASE/api")"
check "discovery advertises file importer" "found" \
	"$(curl -s "$BASE/api" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["name"]; assert d["auth"]["versions"] == [0]; assert d["types"]["importer"]["file"]["versions"] == [0]; print("found")')"
check "auth with valid token returns 204" 204 \
	"$(code -H "Authorization: Bearer $TOKEN" "$BASE/api/auth/v0")"
check "auth with wrong token returns 401" 401 \
	"$(code -H "Authorization: Bearer wrong" "$BASE/api/auth/v0")"
check "401 includes WWW-Authenticate" "Bearer" \
	"$(curl -s -D - -o /dev/null -H "Authorization: Bearer wrong" "$BASE/api/auth/v0" | tr -d '\r' | awk -F': ' 'tolower($1)=="www-authenticate"{print $2}')"
check "health with valid token returns 204" 204 \
	"$(code -H "Authorization: Bearer $TOKEN" "$BASE/api/health/v0")"
check "health with wrong token returns 401" 401 \
	"$(code -H "Authorization: Bearer wrong" "$BASE/api/health/v0")"
check "health without token returns 401" 401 \
	"$(code "$BASE/api/health/v0")"
check "formats returns 200" 200 \
	"$(code -H "Authorization: Bearer $TOKEN" "$BASE/api/importer/file/v0/formats")"
check "formats advertises .pdf" ".pdf" \
	"$(curl -s -H "Authorization: Bearer $TOKEN" "$BASE/api/importer/file/v0/formats" | python3 -c 'import json,sys; f=json.load(sys.stdin)["formats"]; assert len(f) == 1; print(f[0]["extensions"][0])')"

check "convert sample.pdf returns 200" 200 \
	"$(code -H "Authorization: Bearer $TOKEN" -F "file=@$DIR/sample.pdf" "$BASE/api/importer/file/v0/convert")"
check "convert without file returns 400" 400 \
	"$(code -X POST -H "Authorization: Bearer $TOKEN" "$BASE/api/importer/file/v0/convert")"
check "convert with wrong token returns 401" 401 \
	"$(code -X POST -H "Authorization: Bearer wrong" -F "file=@$DIR/sample.pdf" "$BASE/api/importer/file/v0/convert")"
check "convert with non-multipart body returns 400" 400 \
	"$(code -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: text/plain" --data "x" "$BASE/api/importer/file/v0/convert")"

: > "$TMP/empty.pdf"
check "convert empty file returns 400" 400 \
	"$(code -H "Authorization: Bearer $TOKEN" -F "file=@$TMP/empty.pdf" "$BASE/api/importer/file/v0/convert")"
printf 'this is not a pdf\n' > "$TMP/not.pdf"
check "convert non-PDF returns 415" 415 \
	"$(code -H "Authorization: Bearer $TOKEN" -F "file=@$TMP/not.pdf" "$BASE/api/importer/file/v0/convert")"
printf '%%PDF-1.4\ngarbage that is not a pdf\n' > "$TMP/corrupt.pdf"
check "convert corrupt PDF returns 422" 422 \
	"$(code -H "Authorization: Bearer $TOKEN" -F "file=@$TMP/corrupt.pdf" "$BASE/api/importer/file/v0/convert")"

check "unknown path returns 404" 404 \
	"$(code "$BASE/nope")"
check "wrong method on convert returns 405" 405 \
	"$(code -X PUT -H "Authorization: Bearer $TOKEN" "$BASE/api/importer/file/v0/convert")"

curl -s -H "Authorization: Bearer $TOKEN" -F "file=@$DIR/sample.pdf" \
	"$BASE/api/importer/file/v0/convert" |
	python3 -c '
import json, sys
response = json.load(sys.stdin)
content = response["content"]
assert isinstance(content, str) and content.strip(), "content must be nonempty"
assert len(content) <= 200_000, "content too long"
assert "{new_song}" not in content.lower(), "content must be a single song"
assert "{title:" in content, "content must have a title"
assert isinstance(response["warnings"], list), "warnings must be a list"
assert all(isinstance(w, str) for w in response["warnings"]), "warnings must be strings"
' && check "convert response shape" "valid" "valid"

echo
echo "passed: $PASS, failed: $FAIL"
[ "$FAIL" -eq 0 ]
