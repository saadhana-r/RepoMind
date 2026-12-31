#!/bin/sh
# Starts RepoMind in Docker. Safe to run again at any time.
#   ./start.sh              the app
#   ./start.sh --local-ai   also a local model that writes answers without an account (5 GB download)
# Stop it with: docker compose --profile full --profile local-ai stop
set -eu
cd "$(dirname "$0")"
fail() { echo "$1" >&2; exit 1; }

command -v docker >/dev/null || fail "Docker is needed: https://docs.docker.com/get-docker/"
docker info >/dev/null 2>&1 || fail "Docker is installed but not running. Start it and run this again."

if [ ! -f .env ]; then
  [ -z "$(docker volume ls -q --filter 'name=^repomind_postgres_data$')" ] ||
    fail "A RepoMind database exists, but its .env file with the password is missing. Restore .env and run this again."
  password=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
  (umask 077; sed "s/change-me/$password/" .env.example > .env)
  echo "Created .env with a random database password."
fi

set -- "${1:-}"
stale=
profiles="--profile full"
[ "$1" != "--local-ai" ] || profiles="$profiles --profile local-ai"
echo "Starting RepoMind. The first start takes several minutes."
if ! docker compose --profile full build; then
  [ -n "$(docker images -q repomind-app)" ] || fail "RepoMind could not be built. Check the internet connection and run this again."
  stale=1
fi
docker compose $profiles up -d --no-build --wait ||
  fail "RepoMind did not start. The lines above say why. If a port is taken, set REPOMIND_PORT or POSTGRES_PORT in .env."
if [ "$1" = "--local-ai" ]; then
  # A dropped connection is common in a download this size. Each try continues where the last one stopped.
  tries=0
  until docker compose --profile local-ai exec -T ollama ollama pull qwen2.5-coder:1.5b; do
    tries=$((tries + 1))
    [ "$tries" -lt 5 ] || fail "The local model could not be downloaded. Check the internet connection and run this again."
    sleep 5
  done
  echo 'To use the local model, open AI settings and choose "Local model (Ollama)".'
fi
echo "RepoMind is running at http://$(docker compose --profile full port app 8000)"
if [ -n "$stale" ]; then echo "The update could not be built, so the version built earlier is running. Check the internet connection, then run this again." >&2; fi
