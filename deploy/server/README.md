# Running the Console on a server of your own

These files run the Console on a small always-on computer (Ubuntu, for example a mini-PC) that you reach only through a private network. **You do not need them to use the Console on your own computer**: `openspec-console serve` and `openspec-console ui` are enough there.

They are here, and not under `src/`, because they are not part of the Python package: you copy them into place from a clone of this repo. `pip install openspec-console` does not include them.

| File | Goes to | Does |
|---|---|---|
| `openspec-console.env` | server: `/etc/openspec-console.env` | the services' environment; set your store folders here |
| `openspec-console-engine.service` | server: `/etc/systemd/system/` | runs the engine on loopback |
| `openspec-console-ui.service` | server: `/etc/systemd/system/` | runs the pages on loopback |
| `openspec-console-backup.service`, `.timer` | server: `/etc/systemd/system/` | backs the database up every night |
| `backup.py` | server: `/usr/local/lib/openspec-console/` | the backup itself; needs only Python |
| `openspec-backups-pull.service`, `.timer` | **your computer**: `~/.config/systemd/user/` | downloads the backups every day |
| `pull_backups.py`, `backup.py` | **your computer**: `~/.local/lib/openspec-console/` | the download and its check |

## What the services expect

A user `console` with home `/home/console`, the Console installed in the virtual environment `/home/console/venv`, Claude Code signed in as that user, your stores checked out under `/home/console/openspec/`, and [Tailscale](https://tailscale.com/download) (or another private network) on the server. Edit the unit and env files if yours differ.

## Install on the server

From this folder, as root:

```bash
install -m 644 openspec-console.env /etc/openspec-console.env
install -D -m 644 -t /usr/local/lib/openspec-console backup.py
install -m 644 -t /etc/systemd/system openspec-console-*.service openspec-console-*.timer
systemctl daemon-reload
```

Then create the database as `console`:

```bash
/home/console/venv/bin/openspec-console migrate
```

And as root:

```bash
systemctl enable --now openspec-console-engine openspec-console-ui openspec-console-backup.timer
tailscale serve --bg 8501
tailscale serve status        # shows the address of the pages
```

Anyone who can open the pages can run commands on the server. Never run `tailscale funnel`, which publishes to the internet, and never publish port 8001.

## Download the backups to your computer

The pull service reads from an SSH host named `openspec-backups`, with a key that may only read the backups folder. On your computer, with `SERVER` replaced by the server's name:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/openspec-backups
(printf 'command="rrsync -ro /home/console/backups",restrict '; cat ~/.ssh/openspec-backups.pub) | ssh console@SERVER 'cat >> ~/.ssh/authorized_keys'
printf '\nHost openspec-backups\n  HostName SERVER\n  User console\n  IdentityFile ~/.ssh/openspec-backups\n  IdentitiesOnly yes\n' >> ~/.ssh/config
```

Then from this folder:

```bash
install -D -m 644 -t ~/.local/lib/openspec-console pull_backups.py backup.py
install -D -m 644 -t ~/.config/systemd/user openspec-backups-pull.service openspec-backups-pull.timer
systemctl --user daemon-reload
systemctl --user enable --now openspec-backups-pull.timer
```
