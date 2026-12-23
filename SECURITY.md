# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| 0.1.x   | Yes       |

## Security Design Boundaries

- **No embedded credentials**: All API keys, SSH targets, CDP URLs, and peer bus URLs must be provided via environment variables or externalized config files outside version control.
- **No automatic secret persistence**: Ledger entries store taskbook SHA-256 hashes and evidence strings, never raw API tokens or private keys.
- **Independent audit isolation**: The `independent_audit_gate` blocks `audit` / `independent` tasks from executing exclusively on the host subagent without an explicit logged override.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.
Instead, use GitHub Security Advisories on `https://github.com/gjx55067hhh/agent-gateway/security/advisories/new` with:
- A clear description of the vulnerability and reproduction steps
- Affected module(s) and Python version
- Potential impact and any suggested remediation

We aim to acknowledge reports within 48 hours and release a fix promptly once verified.
