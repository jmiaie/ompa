---
title: API key rotation
tags: [security, platform]
---
# API key rotation

API keys are rotated every 45 days. The platform team runs the rotation with the script `rotate_keys.sh`.

## Staging

Staging keys use the prefix `stg_` and are rotated on the same schedule. See [[deploy-checklist]] before rotating during a release week.
