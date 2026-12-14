# Privacy

Phase 1 of the mirror keeps everything on the device.

- The place you choose, units, clock format, feed URLs, symbols, orientation,
  and rotation are stored in `/var/lib/magic-mirror/settings.json`.
- To show weather, the mirror sends the chosen latitude and longitude to
  Open-Meteo. To show headlines it requests the feed URLs you entered. To show
  quotes it requests the symbols you entered from Yahoo Finance. Those services
  see the mirror's IP address, as any web request does. Their own privacy terms
  apply.
- The mirror does not look up your location from its IP address, does not send
  anything to a server run by this project, and has no analytics.
- The last good weather, headlines, and quotes are cached on the Pi so the
  screen survives a network outage or reboot.
- Reset deletes the settings and the cache.

Later phases store Gmail tokens and face embeddings on the Pi as well. They are
never uploaded, and the owner can delete one user or reset the mirror.
