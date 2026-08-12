# Torrent Inbox

Torrent Inbox is a private, self-hosted web interface for sending user-supplied magnet URIs and `.torrent` files to qBittorrent on an always-on Windows PC. It monitors download progress, verifies that completed content is inside a configured media directory, and asks Jellyfin to refresh its library.

It does not search, index, or scrape torrent websites. Use it only for content you are legally authorized to download and share.

## What is implemented

- Password-protected first-run setup and login using Argon2 password hashing.
- Signed, expiring, secure session cookies.
- CSRF protection and in-memory rate limits for authentication and submissions.
- Magnet validation and normalized BitTorrent v1 info-hash deduplication.
- Bounded `.torrent` uploads with a strict bencode parser and exact info-hash calculation.
- qBittorrent Web API support using either its session login or a qBittorrent 5.2+ API key.
- SQLite state, progress monitoring, and restart-safe completion handling.
- Completed-path validation before any Jellyfin action.
- Jellyfin library refresh with retry behavior.
- Responsive dashboard, download details, health checks, and read-only settings display.
- Rotating application logs without raw magnets, passwords, cookies, or uploaded metadata.
- Windows setup, run, test, and startup-task scripts.
- Automated tests for validation, authentication, API protection, client request shapes, path boundaries, and idempotent completion handling.

There are deliberately no delete controls, public sharing mode, torrent-site search, or automatic execution of downloaded content.

## Requirements

- Windows 10/11 or Windows Server 2016+.
- Python 3.12 or newer.
- qBittorrent with its Web UI/API enabled.
- Jellyfin if automatic media-library refresh is desired.
- Tailscale on the host and client devices for private remote access.

All application components can be used without a paid subscription.

## 1. Install the application

Open PowerShell in this directory and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\setup.ps1
```

The script creates `.venv`, installs the locked application and verification dependencies, and copies `.env.example` to `.env` without overwriting an existing configuration.

## 2. Prepare the folders

Choose two different locations, preferably on the same disk:

```text
D:\Downloads\Incomplete
D:\Media\Movies\Inbox
```

The incomplete folder must not be part of a Jellyfin library. Add the completed inbox to the appropriate Jellyfin movie library, or make it a subfolder of an existing movie library.

In qBittorrent:

1. Open **Tools → Options → Downloads**.
2. Enable **Keep incomplete torrents in** and select the incomplete folder.
3. Create a category named `jellyfin-movies` and give it the completed inbox as its save path.

Torrent Inbox also supplies the configured final save path when adding an item. qBittorrent can continue seeding from that completed location.

## 3. Configure qBittorrent

In **Tools → Options → Web UI**:

1. Enable the Web User Interface.
2. Use port `8080`, or update the URL in `.env`.
3. Bind the Web UI to `127.0.0.1` when qBittorrent and Torrent Inbox run on the same PC.
4. Keep CSRF and clickjacking protection enabled.
5. Do not expose the Web UI with router port forwarding.

For qBittorrent 5.2 or newer, generate an API key and configure:

```dotenv
APP_QBITTORRENT_URL=http://127.0.0.1:8080
APP_QBITTORRENT_API_KEY=qbt_replace_with_your_key
APP_QBITTORRENT_PASSWORD=
```

For older versions, configure its Web UI username and password instead:

```dotenv
APP_QBITTORRENT_URL=http://127.0.0.1:8080
APP_QBITTORRENT_USERNAME=admin
APP_QBITTORRENT_PASSWORD=replace_with_your_password
APP_QBITTORRENT_API_KEY=
```

Official reference: [qBittorrent Web API](https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-%28qBittorrent-4.1%29) and [qBittorrent API-key authentication](https://github.com/qbittorrent/qBittorrent/wiki/API-Key-Authentication-%28%E2%89%A5v5.2.0%29).

## 4. Configure Jellyfin

In the Jellyfin administrator dashboard, create an API key for Torrent Inbox. Update `.env`:

```dotenv
APP_FINAL_MEDIA_ROOT=D:/Media/Movies/Inbox
APP_JELLYFIN_URL=http://127.0.0.1:8096
APP_JELLYFIN_WEB_URL=/jellyfin/
APP_JELLYFIN_API_KEY=replace_with_your_jellyfin_key
```

Forward slashes are recommended in Windows paths inside `.env`. If the API key is left blank, downloads still work and refreshes are marked as skipped.

Jellyfin's server API includes the `POST /Library/Refresh` operation used by the application. A running Jellyfin server also exposes its API documentation under `/api-docs/swagger/index.html`.

## 5. Start locally

After saving `.env`, run:

```powershell
.\scripts\run.ps1
```

The application listens only on:

```text
http://127.0.0.1:8787
```

With `APP_SECURE_COOKIES=true`, complete the first-run browser setup through the Tailscale HTTPS address described below. For temporary localhost-only testing, set `APP_SECURE_COOKIES=false`, then restore it to `true` before remote use.

## 6. Make it privately reachable with Tailscale

Install Tailscale on the host PC and the phone or laptop used to submit downloads. Sign the devices into the same tailnet.

Enable unattended operation on Windows:

```powershell
tailscale up --unattended=true
```

Keep Torrent Inbox at the root URL and expose Jellyfin at `/jellyfin`:

1. In Jellyfin, open **Dashboard > Networking**, set **Base URL** to `/jellyfin`, save, and restart Jellyfin.
2. Change `APP_JELLYFIN_URL` in `.env` to `http://127.0.0.1:8096/jellyfin`, then restart Torrent Inbox. Keep `APP_JELLYFIN_WEB_URL=/jellyfin/`.
3. Configure both private routes:

```powershell
tailscale serve --bg --https=443 --set-path=/ 8787
tailscale serve --bg --https=443 --set-path=/jellyfin/ 8096
```

The command prints a private address similar to:

```text
https://your-pc.your-tailnet.ts.net
```

That address opens Torrent Inbox, including an **Open Jellyfin** button that is visible before and after sign-in. Jellyfin is available at `https://your-pc.your-tailnet.ts.net/jellyfin/`. Visit **Health** to confirm the local integrations. Tailscale Serve persists across reboots when configured with `--bg`.

When signing in from a Jellyfin phone or TV client, use the complete server address including `/jellyfin`, for example `https://your-pc.your-tailnet.ts.net/jellyfin`.

Do not use `tailscale funnel`; Funnel makes the service public. Tailscale secures access to this web application but does not anonymize qBittorrent traffic.

Official reference: [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) and [Windows unattended mode](https://tailscale.com/docs/how-to/run-unattended).

## 7. Start after Windows sign-in

Once the app works interactively, install the included scheduled task:

```powershell
.\scripts\install-startup-task.ps1
```

The task starts Torrent Inbox in a hidden PowerShell process after the current Windows user signs in and retries transient startup failures. Remove it with:

```powershell
.\scripts\uninstall-startup-task.ps1
```

The task is sign-in based. Running before any user signs in requires installing the application through a dedicated Windows service account or service wrapper, which is intentionally not automated here because that choice affects local permissions.

## Verification

Run the automated suite:

```powershell
.\scripts\test.ps1
```

For a real end-to-end check, use a small freely redistributable torrent, such as an official Linux distribution image. Verify:

1. The item appears in qBittorrent with the `jellyfin-movies` category.
2. Partial data stays outside the Jellyfin library.
3. The dashboard updates its progress.
4. Completed data lands under `APP_FINAL_MEDIA_ROOT`.
5. Jellyfin begins a library refresh.

## Backup and recovery

Stop Torrent Inbox before making a consistent manual backup. Preserve:

```text
.env
data/torrent-inbox.sqlite3
data/.session-secret
```

The log file and its rotated copies are not required for recovery. Raw uploaded `.torrent` files are never stored by Torrent Inbox after submission.

If the SQLite database is lost, active torrents remain in qBittorrent but are no longer tracked by the application. If `.session-secret` is lost, existing browser sessions are invalidated but the administrator password remains usable.

## Operational notes

- The current magnet parser accepts BitTorrent v1 `btih` hashes. Hybrid `.torrent` files work through their v1 info hash; v2-only magnet support can be added later.
- Original torrent folder and filenames are preserved. Radarr-based identification and renaming is intentionally deferred.
- A Jellyfin refresh failure does not mark a completed torrent as failed; the monitor retries it.
- A completed torrent outside the configured media root is marked failed in Torrent Inbox and Jellyfin is not refreshed.
- Application settings are read on startup. Restart after modifying `.env`.

## Project layout

```text
app/
  integrations/       qBittorrent and Jellyfin API clients
  static/              CSS, browser behavior, PWA manifest
  templates/           server-rendered interface
  config.py            environment configuration
  database.py          SQLite persistence
  main.py              FastAPI routes and application lifecycle
  security.py          password, CSRF, session, and rate-limit helpers
  services.py          submission pipeline and completion monitor
  torrent_metadata.py  magnet and bencode validation
scripts/               setup, run, test, and startup helpers
tests/                 automated verification
```
