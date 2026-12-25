# syntax=docker/dockerfile:1
# Persistent t3os image for Daytona Sandboxes (and local Docker / DevContainers).
# Bakes Ubuntu 26.04, TigerVNC + Openbox + tint2 + noVNC/websockify, Chrome,
# Playwright Chromium, dev tools, Claude Code, Codex, and T3 Code into a single
# fast-booting snapshot, while binding mutable logins/repos/state onto /persist.

ARG UBUNTU_VERSION=26.04
FROM ubuntu:${UBUNTU_VERSION}

ARG DEBIAN_FRONTEND=noninteractive
ARG T3CODE_CHANNEL=latest

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    T3OS_DAYTONA=1 \
    T3OS_PERSIST_DIR=/persist \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    PATH="/home/user/.local/bin:/home/user/.local/share/vite-plus/bin:/home/user/.local/share/pnpm/bin:/home/user/.bun/bin:/home/user/.opencode/bin:/home/user/.vite-plus/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# 1. Core system, agent screen (Xvnc + Openbox + tint2 + noVNC), and dev packages
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl wget gnupg sudo openssh-server locales iproute2 procps \
      psmisc lsof util-linux zstd xz-utils rsync strace \
      git git-lfs jq ripgrep fd-find tmux btop build-essential \
      python3 python3-venv python3-pip python-is-python3 python3-pil python3-pyatspi \
      unzip bc file bsdextrautils dnsutils time xvfb xauth hyperfine imagemagick \
      sqlite3 golang-go ffmpeg cargo rustc libsecret-1-dev pkg-config \
      tigervnc-standalone-server tigervnc-tools tigervnc-viewer \
      openbox tint2 feh xterm xdotool x11-utils x11-xserver-utils dbus-x11 at-spi2-core \
      novnc websockify python3-websockify \
      fonts-noto-core fonts-noto-mono fonts-noto-color-emoji fonts-liberation2 \
      fonts-dejavu-core fonts-dejavu-mono mesa-utils vulkan-tools xdg-utils \
    && locale-gen C.UTF-8 \
    && install -d -m 755 /etc/apt/keyrings \
    && if curl -fsSL -o /etc/apt/keyrings/githubcli-archive-keyring.gpg \
         https://cli.github.com/packages/githubcli-archive-keyring.gpg; then \
         echo "deb [signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
           >/etc/apt/sources.list.d/github-cli.list && apt-get update && apt-get install -y gh; \
       else apt-get install -y gh; fi \
    && ln -sf /usr/bin/fdfind /usr/local/bin/fd \
    && rm -rf /var/lib/apt/lists/*

# 2. Google Chrome (amd64) with Chromium fallback on other architectures
RUN arch="$(dpkg --print-architecture)" && \
    if [ "$arch" = "amd64" ]; then \
      curl -fsSL -o /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb && \
      apt-get update && apt-get install -y /tmp/chrome.deb && rm -f /tmp/chrome.deb; \
    else \
      apt-get update && apt-get install -y chromium || true; \
      [ -x /usr/bin/google-chrome-stable ] || ln -sf "$(command -v chromium || command -v chromium-browser || echo /bin/false)" /usr/bin/google-chrome-stable; \
    fi && \
    rm -rf /var/lib/apt/lists/*

# 3. Non-root `user` with passwordless sudo (the sandbox is the boundary)
RUN if id -u ubuntu >/dev/null 2>&1; then \
      usermod -l user -d /home/user -m -s /bin/bash ubuntu && groupmod -n user ubuntu; \
    elif ! id -u user >/dev/null 2>&1; then \
      useradd -m -u 1000 -s /bin/bash user; \
    fi && \
    usermod -aG sudo,video,render user 2>/dev/null || usermod -aG sudo user && \
    echo "user ALL=(ALL) NOPASSWD:ALL" >/etc/sudoers.d/90-t3os && \
    chmod 0440 /etc/sudoers.d/90-t3os && \
    mkdir -p /persist /opt/ms-playwright /var/lib/t3os /etc/t3os /etc/claude-code /etc/codex /etc/xdg/t3os && \
    chown -R user:user /persist /opt/ms-playwright

# 4. Layer t3os filesystem files, themes, desktop MCP, doctor, and Daytona init
COPY stick/root/etc/claude-code/managed-settings.json /etc/claude-code/managed-settings.json
COPY stick/root/etc/codex/hooks.json /etc/codex/hooks.json
COPY stick/root/etc/gtk-3.0/settings.ini /etc/gtk-3.0/settings.ini
COPY stick/root/etc/gtk-4.0/settings.ini /etc/gtk-4.0/settings.ini
COPY stick/root/etc/t3os/AGENTS.md /etc/t3os/AGENTS.md
COPY stick/root/etc/xdg/t3os/ /etc/xdg/t3os/
COPY stick/root/usr/local/bin/ /usr/local/bin/
COPY stick/root/usr/local/lib/t3os/ /usr/local/lib/t3os/
COPY stick/root/usr/local/share/ /usr/local/share/
COPY stick/root/usr/share/glib-2.0/schemas/90_t3os.gschema.override /usr/share/glib-2.0/schemas/90_t3os.gschema.override
COPY bin/t3os-doctor /usr/local/bin/t3os-doctor
COPY docs/guide.txt /usr/local/share/t3os/guide.txt
COPY stick/install-linux-user.sh /usr/local/share/t3os/install-linux-user.sh
COPY VERSION /etc/t3os/VERSION

# 5. Compile desktop theme, Openbox config, managed Claude/Codex manifests, and Daytona stamp
RUN chmod 0755 /usr/local/bin/* /usr/local/lib/t3os/panel /usr/local/lib/t3os/release \
      /usr/local/lib/t3os/console /usr/local/share/t3os/install-linux-user.sh && \
    touch /etc/t3os/daytona && \
    sed -e 's|<name>Clearlooks</name>|<name>t3os</name>|' \
        -e 's|<titleLayout>.*</titleLayout>|<titleLayout>LIMC</titleLayout>|' \
        -e 's|<name>sans</name>|<name>IBM Plex Sans Condensed Medium</name>|' \
        -e 's|<size>[89]</size>|<size>11</size>|' \
        -e 's|<weight>bold</weight>|<weight>normal</weight>|' \
        -e 's|<animateIconify>yes|<animateIconify>no|' \
        -e 's|<number>4</number>|<number>1</number>|' \
        -e 's|<file>menu.xml</file>|<file>/etc/xdg/t3os/openbox-menu.xml</file>|' \
        -e 's|</keyboard>|<keybind key="W-a"><action name="ShowMenu"><menu>root-menu</menu><position><x>0</x><y>-28</y></position></action></keybind></keyboard>|' \
        -e 's|</applications>|<application name="*t3code*" title="T3 Code*"><maximized>yes</maximized></application></applications>|' \
        /etc/xdg/openbox/rc.xml >/etc/xdg/t3os/openbox-rc.xml && \
    "$(command -v glib-compile-schemas || ls /usr/lib/*/glib-2.0/glib-compile-schemas)" /usr/share/glib-2.0/schemas && \
    ln -sfn /etc/t3os/AGENTS.md /etc/claude-code/CLAUDE.md && \
    python3 -c 'import json; m = open("/etc/t3os/AGENTS.md").read(); open("/etc/codex/managed_config.toml", "w").write(f"developer_instructions = {json.dumps(m)}\n\n[features]\nshell_snapshot = false\n\n[shell_environment_policy.set]\nBASH_ENV = \"/usr/local/lib/t3os/agent-shell.sh\"\nT3OS_AGENT = \"codex\"\n")' && \
    python3 -c 'import datetime, json; kv = dict(l.split("=", 1) for l in open("/etc/t3os/VERSION").read().splitlines() if "=" in l); commit = kv.get("commit", ""); commit = "" if commit.startswith("$") else commit; open("/var/lib/t3os/history.jsonl", "w").write(json.dumps({"kind": "install", "time": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "version": kv.get("version"), "stage": kv.get("stage"), "commit": commit or None, "modified": False, "platform": "daytona"}) + "\n")' && \
    printf '%s\n' \
      'export T3OS_DAYTONA=1' \
      'export PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright' \
      'export PATH="$HOME/.local/bin:$HOME/.local/share/vite-plus/bin:$HOME/.local/share/pnpm/bin:$HOME/.bun/bin:$HOME/.opencode/bin:$HOME/.vite-plus/bin:$PATH"' \
      >/etc/profile.d/t3os-daytona.sh

# 6. Install user-level dev tools, Node/Vite+, uv, Playwright Chromium, Claude Code, Codex, and T3 Code
USER user
WORKDIR /home/user

RUN grep -Fq 't3os-daytona.sh' /home/user/.bashrc || \
      sed -i '1i . /etc/profile.d/t3os-daytona.sh' /home/user/.bashrc && \
    printf '\n[[ $- == *i* ]] && /usr/local/bin/t3os-daytona-init --ensure >/dev/null 2>&1 || true\n' >>/home/user/.bashrc && \
    (curl -fsSL https://astral.sh/uv/install.sh | UV_NO_MODIFY_PATH=1 sh) && \
    (curl -fsSL https://vite.plus | bash) && \
    if [ "$(uname -m)" = "x86_64" ]; then bash /usr/local/share/t3os/install-linux-user.sh; fi && \
    # Vendor CLI CDNs block some datacenter build IPs (see t3os-firstboot); t3os-update-agents retries at runtime
    (curl -fsSL https://downloads.claude.ai/claude-code-releases/bootstrap.sh | bash -s latest || true) && \
    (curl -fsSL https://chatgpt.com/codex/install.sh | CODEX_NON_INTERACTIVE=1 sh || true) && \
    (curl -fsSL https://t3.codes/install.sh | T3CODE_CHANNEL=${T3CODE_CHANNEL} sh || true) && \
    if command -v npx >/dev/null 2>&1; then \
      sudo env PATH="$PATH" npx -y playwright@latest install-deps chromium && \
      PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright npx -y playwright@latest install chromium; \
    fi && \
    # Symlink user-installed binaries into /usr/local/bin so plain non-login exec finds them
    for bin in /home/user/.local/bin/* /home/user/.vite-plus/bin/* /home/user/.local/share/pnpm/bin/* /home/user/.bun/bin/*; do \
      [ -e "$bin" ] && [ ! -e "/usr/local/bin/$(basename "$bin")" ] && sudo ln -sf "$bin" "/usr/local/bin/$(basename "$bin")" || true; \
    done && \
    command -v uv >/dev/null && command -v rg >/dev/null && command -v jq >/dev/null && command -v fd >/dev/null && \
    /usr/local/bin/t3os-daytona-init --setup-only --skip-vnc && \
    ! [ -e /home/user/.config/t3os/vnc-password ] && ! [ -e /home/user/.config/t3os/vncpasswd ]

# 6080: main :99 noVNC, 6011-6050: per-agent space noVNC, 3773: T3 Code server
EXPOSE 6080 6011-6050 3773

ENTRYPOINT ["/usr/local/bin/t3os-daytona-init"]
