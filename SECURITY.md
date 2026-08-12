# Security policy

## Deployment boundary

Torrent Inbox is designed to listen on `127.0.0.1` and be accessed through Tailscale Serve. It is not designed for direct public-internet exposure. Do not configure router port forwarding or Tailscale Funnel for this application.

Keep qBittorrent's Web UI bound to localhost when both applications run on the same PC. Use a dedicated API key on qBittorrent 5.2+, or a strong unique Web UI password on older versions.

## Secrets

The following are secret and must not be committed, shared, or included in support logs:

- `.env`
- `data/.session-secret`
- qBittorrent credentials or API key
- Jellyfin API key
- Browser session cookies

The app avoids logging raw magnet URIs and uploaded torrent metadata. SQLite stores the normalized info hash, display name, progress information, validated final path, and sanitized integration errors.

## Downloaded content

Torrent Inbox never executes downloaded content. Jellyfin should be pointed only at the completed media directory. Keep qBittorrent's incomplete folder outside every Jellyfin library.

The application does not provide delete operations. Filesystem changes remain under qBittorrent's control, and completed paths are checked against the configured media root before Jellyfin is refreshed.

## Reporting

If adapting this project for broader use, privately report vulnerabilities to the project owner before publishing details. Rotate affected qBittorrent, Jellyfin, and session credentials after any suspected disclosure.

