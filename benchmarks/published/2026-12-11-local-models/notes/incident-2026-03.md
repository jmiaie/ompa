---
title: Incident review, March 2026
tags: [incident, billing]
---
# Incident review: billing queue stall

On 2026-03-14 the billing queue stalled for 37 minutes.

## Root cause

The root cause was an expired TLS certificate on the queue broker.

## Follow-up

Certificate expiry alerts now fire 21 days ahead. See [[billing-service]].
