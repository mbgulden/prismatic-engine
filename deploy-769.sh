#!/bin/bash
set -e
cd /home/ubuntu/work/prismatic-engine-site

# Read oauth_token from prismatic-engine wrangler config
TOKEN_VAL=$(grep oauth_token /home/ubuntu/work/prismatic-engine/.wrangler/config/default.toml | sed 's/oauth_token = "//;s/"$//')
echo "TOKEN_LEN=${#TOKEN_VAL}"
export CLOUDFLARE_API_TOKEN="$TOKEN_VAL"
export CLOUDFLARE_ACCOUNT_ID="196c1798da487413b0281ccc570f05a1"

# Deploy with the clean directory
npx wrangler pages deploy deploy-769-outcome --project-name=prismatic-engine --branch=kai/pool-prismatic-769-outcome --commit-dirty=true 2>&1 | tee deploy-769.log