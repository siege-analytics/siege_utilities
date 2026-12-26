# Security Policy

`siege_utilities` ships credential-handling and SQL-building code and is relied
on as business-critical infrastructure. We take security reports seriously and
appreciate responsible disclosure.

## Supported versions

Security fixes are provided for the latest release of the current major line.
Older majors are not maintained; upgrade to a supported version to receive
fixes.

| Version | Supported          |
| ------- | ------------------ |
| 9.x     | :white_check_mark: |
| < 9.0   | :x:                |

## Reporting a vulnerability

**Please do not report security vulnerabilities through public GitHub issues,
pull requests, or discussions.**

Report privately through either channel:

- **GitHub private vulnerability reporting** (preferred): open a report at
  <https://github.com/siege-analytics/siege_utilities/security/advisories/new>.
  This keeps the discussion private between you and the maintainers.
- **Email**: <dheeraj@siegeanalytics.com> with the subject line
  `siege_utilities security`.

Please include, as far as you can:

- the affected version(s) and module,
- a description of the vulnerability and its impact,
- steps to reproduce or a proof of concept, and
- any suggested remediation.

## What to expect

- We aim to acknowledge a report within **3 business days**.
- We will confirm the issue, determine affected versions, and keep you updated
  on remediation progress.
- Once a fix is available we will coordinate a disclosure timeline with you and
  credit you in the advisory unless you prefer to remain anonymous.

Thank you for helping keep `siege_utilities` and its downstream users safe.
