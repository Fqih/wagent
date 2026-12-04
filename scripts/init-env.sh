#!/usr/bin/env sh
# Create .env with random secrets. Refuses to overwrite an existing one.
set -eu
cd "$(dirname "$0")/.."
[ -e .env ] && { echo ".env already exists, not touching it"; exit 1; }
rand() { od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'; }
admin=$(rand 9)
sed -e "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(rand 24)/" \
    -e "s/^APP_SECRET=.*/APP_SECRET=$(rand 32)/" \
    -e "s/^GATEWAY_TOKEN=.*/GATEWAY_TOKEN=$(rand 24)/" \
    -e "s/^ADMIN_PASSWORD=.*/ADMIN_PASSWORD=$admin/" .env.example > .env
chmod 600 .env
echo "Created .env. First admin password: $admin (change it in the UI)"
