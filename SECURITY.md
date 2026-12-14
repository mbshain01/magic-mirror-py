# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use the repository's
private vulnerability reporting (Security tab, "Report a vulnerability") or
contact the maintainers directly. Include the version, the steps to reproduce,
and the impact. You will get an acknowledgement within a week.

## Scope and design notes

- The dashboard listens on port 8080 on the local network so a phone can open
  the setup page. It has no authentication in phase 1: anyone on the same
  network can change settings or reset the mirror. Do not expose the port to
  the internet.
- Settings and cached data live in `/var/lib/magic-mirror`, readable by the
  `mirror` user only. Nothing is sent to a project server.
- Feed URLs and symbols are validated before they are stored. Feed text is
  rendered as plain text, never as HTML.
- Dependencies are pinned with hashes in `requirements.lock`. Report a
  vulnerable dependency the same way as any other issue.
- Later phases store Gmail refresh tokens and face embeddings on the Pi. A
  cloned SD card contains that data and must be treated as private.
