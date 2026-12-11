---
title: Deploy checklist
tags: [release, platform]
---
# Deploy checklist

Deploys go out on Tuesdays and Thursdays. Every deploy needs two approvals.

## Rollback

The rollback command is `make rollback TAG=previous`. Run it from the release branch.

## Related

Check [[api-keys]] if a rotation is due, and read [[incident-2026-03]] for what went wrong last time.
