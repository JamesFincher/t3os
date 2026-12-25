# Run t3os in Daytona

You can run t3os inside a persistent [Daytona](https://www.daytona.io) sandbox instead
of erasing a spare PC.

## How it adapts t3os for Daytona

- **Pre-baked Daytona Image (`Dockerfile` + `.devcontainer`):** Ubuntu 26.04, dev tools,
  Google Chrome, Playwright Chromium (`/opt/ms-playwright`), TigerVNC, Openbox, tint2,
  noVNC/websockify, Claude Code, Codex, and T3 Code are baked into the image so sandboxes
  start in seconds without `t3os-firstboot`.
- **Two-layer persistence (`persistent=True` + Daytona Volume at `/persist`):**
  `t3os-daytona-init` symlinks `~/Code`, `~/.t3`, `~/.claude`, `~/.claude.json`,
  `~/.codex`, `~/.config/gh`, `~/.config/t3os` (VNC password), `~/.config/google-chrome`
  (signed-in Chrome sessions), `~/.gitconfig`, `~/.ssh`, and `~/.cache` onto `/persist`.
  All repos, caches, and T3 worktrees live on one volume so hard links work and logins
  survive image rebuilds.
- **No `systemd` required:** `t3os-daytona-init` supervises `:99`, Openbox, the panel,
  `t3os-space`, and T3 Code directly, and `t3os-space` isolates per-agent GUI sessions
  using dedicated process groups when `systemd --user` is absent.
- **Browser-ready screens via Daytona Preview URLs + noVNC:**
  - Port `6080`: main `:99` desktop (`/vnc.html?autoconnect=true&resize=scale`)
  - Ports `6011..6050`: private per-agent session screens (`space 1..40`)
  - T3 Code server port: signed preview URL printed by `bin/t3os-daytona urls`

## Quick start

1. Install the Daytona Python SDK (`2.20.0+`) and set your API key:

   ```sh
   pip install "daytona>=2.20.0"
   export DAYTONA_API_KEY="your-daytona-api-key"
   ```

2. Build the reusable `t3os` image once in Daytona:

   ```sh
   bin/t3os-daytona build --follow
   ```

3. Create (or resume) your persistent sandbox with a persistent `/persist` Volume:

   ```sh
   bin/t3os-daytona up --name t3os --volume t3os-persist
   ```

   This prints signed browser preview links for the main `:99` noVNC desktop (port `6080`),
   any active agent spaces (`6011+`), the T3 Code server, and your generated VNC password.

4. Sign in once inside the sandbox (persisted on `/persist` across stops and image rebuilds):

   ```sh
   claude auth login
   codex login --device-auth
   gh auth login --hostname github.com --git-protocol https --web
   t3 connect --for you@example.com
   ```

## Day-to-day commands

```sh
# Print fresh signed preview URLs for :99, live agent spaces, and T3 Code
bin/t3os-daytona urls --name t3os

# Check runtime health and run t3os-doctor inside the sandbox
bin/t3os-daytona status --name t3os --doctor

# Stop compute while retaining the persistent disk and /persist Volume
bin/t3os-daytona stop --name t3os

# Start again (or rely on wake_on_request when hitting SSH / preview URLs)
bin/t3os-daytona start --name t3os
```

## Updating the base image without losing state

Rebuild the `t3os` image with `bin/t3os-daytona build`, delete or rename the old
compute sandbox, and create a new sandbox pointing at the same `--volume t3os-persist`.
`t3os-daytona-init` re-attaches your repos, logins, Chrome profile, VNC password, and
T3 Code state automatically.
