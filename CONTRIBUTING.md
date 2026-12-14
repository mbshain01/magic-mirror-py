# Contributing

Thanks for helping. This project is licensed under Apache-2.0, and every
contribution is accepted under that same license.

## Sign-off

Add a `Signed-off-by` line to every commit:

```
Signed-off-by: Your Name <your.email@example.com>
```

`git commit -s` adds it for you. The line means you certify the
[Developer Certificate of Origin 1.1](https://developercertificate.org/): that
you wrote the change or otherwise have the right to submit it under the
project's license. There is no separate contributor license agreement.

## Before you open a pull request

- Run the tests: `python -m pytest`. Add tests for new backend behaviour.
- Keep settings on the Pi. Do not add a project server, telemetry, or an IP
  location lookup.
- Do not commit secrets, tokens, personal data, feed contents, or quote data.
- If you add or change a dependency, update `requirements.in`, regenerate
  `requirements.lock` with `pip-compile --generate-hashes --strip-extras
  --output-file requirements.lock requirements.in`, and update `NOTICE`. A
  dependency that is GPL, AGPL, or unlicensed cannot be accepted.
- Use conventional commit prefixes: `feat`, `fix`, `chore`, `docs`, `refactor`, `test`.

## Reporting bugs

Open an issue with the Pi model, OS version, what you did, what you expected,
and the output of `journalctl -u magic-mirror -n 100`. Remove anything personal
from logs and screenshots first.
