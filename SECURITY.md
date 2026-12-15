# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use the repository's
private vulnerability reporting (Security tab, "Report a vulnerability") or
contact the maintainers directly. Include the version, the steps to reproduce,
and the impact. You will get an acknowledgement within a week.

## Scope and design notes

- The dashboard listens on port 8080 on the local network so a phone can open
  the setup page. It has no authentication in phase 1: anyone on the same
  network can change settings, enroll or delete faces, or reset the mirror. Do
  not expose the port to the internet.
- Settings and cached data live in `/var/lib/magic-mirror`, readable by the
  `mirror` user only. Face embeddings live under `faces/users.json` with mode
  `0600`. Nothing is sent to a project server.
- **Face match is a convenience gate, not authentication.** It decides whose
  greeting (and, later, whose mail or personal panels) to show on a shared
  household screen. It does not protect the setup page, the LAN API, or any
  account. Do not treat recognition as a login or access-control boundary.
- Feed URLs and symbols are validated before they are stored. Feed text is
  rendered as plain text, never as HTML.
- Dependencies are pinned with hashes in `requirements.lock`. Face model files
  are fetched with pinned SHA-256 checksums. Report a vulnerable dependency the
  same way as any other issue.
- A cloned SD card contains settings, cache, and face embeddings and must be
  treated as private.
