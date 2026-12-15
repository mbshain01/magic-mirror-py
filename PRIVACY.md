# Privacy

The mirror keeps everything on the device.

## Phase 1 (public screen)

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

## Face recognition (Phase 3)

- Face recognition runs entirely on the Pi using OpenCV YuNet (detector) and
  SFace (recognizer). There are no cloud face APIs and no phone photo upload.
- Enrollment happens only at the mirror, with on-screen prompts. After a face
  is encoded, the temporary photos are deleted. Only embeddings and the person's
  name remain, in `/var/lib/magic-mirror/faces/users.json` with file mode `0600`.
- Unknown faces are never stored. Guests see the public screen only.
- You can rename or delete one person, reset all faces, or reset the whole
  mirror. Resetting the mirror also deletes face data.
- Camera frames are processed locally at a low frame rate and are not uploaded.

## Reset

Reset deletes the settings, the cache, and all face enrollments. The next boot
shows first-run setup.

Later phases store Gmail tokens on the Pi as well. They are never uploaded, and
the owner can delete one user or reset the mirror.
