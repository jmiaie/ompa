---
title: Billing service
tags: [billing, architecture]
---
# Billing service

The billing service stores its data in PostgreSQL 16. Invoices are generated every night at 02:00 UTC.

## Owners

The billing service is owned by the payments team. Past outages are in [[incident-2026-03]].
