# Privacy

The mirror keeps everything on the device.

- The place you choose, units, clock format, feed URLs, symbols, orientation,
  rotation, and media widget toggles are stored in
  `/var/lib/magic-mirror/settings.json`.
- API keys and OAuth tokens (YouTube Data API key, TMDB API key, Spotify access
  and refresh tokens) are stored in `/var/lib/magic-mirror/secrets.json` with
  restrictive file permissions (`0600`). They are never returned by the JSON API,
  never embedded in the setup or dashboard pages after you save them, and must
  not be written to the application log.
- To show weather, the mirror sends the chosen latitude and longitude to
  Open-Meteo. To show headlines it requests the feed URLs you entered. To show
  quotes it requests the symbols you entered from Yahoo Finance. Optional media
  widgets call Spotify, Google (YouTube Data API), or TMDB using the keys or
  tokens you provided. Those services see the mirror's IP address, as any web
  request does. Their own privacy terms apply.
- The Spotify panel shows what the signed-in Spotify account is currently
  playing. On a shared mirror that is a privacy choice; a “hide until a face is
  recognized” option is reserved for a later faces phase.
- The mirror does not look up your location from its IP address, does not send
  anything to a server run by this project, and has no analytics.
- The last good weather, headlines, quotes, YouTube stats, and TMDB lists are
  cached on the Pi so the screen survives a network outage or reboot.
- Disconnect for a media widget deletes that service's key or token and its
  cached titles. Reset deletes the settings, all secrets, and the cache.

Later phases store Gmail tokens and face embeddings on the Pi as well. They are
never uploaded, and the owner can delete one user or reset the mirror.
