# The Console on your own server

One Linux server, a mini-PC at home or a small rented one, runs the Console, Claude Code and your checkouts for one user. You open its pages from your own devices over a private network. The reasons are in the change `add-hosted-console` in the `ui` store.

```
your devices -- private network (Tailscale) --> HTTPS --> pages 127.0.0.1:8501 --> engine 127.0.0.1:8001 --> claude
```

**Whoever can open the pages can run commands on the server.** The Console has no login. The private network is the lock: only your own devices belong in it, and its account needs two-factor sign-in.

Commands starting with `root#` are typed as root on the server, `console$` as the user `console` on the server, and `you$` on your own computer. Replace names in capitals.

## Part 1: Set up

### 1. Private network

Install [Tailscale](https://tailscale.com/download) on the computers at both locations and sign in to the same account. In its admin console, on the DNS page, enable **MagicDNS** and **HTTPS Certificates**. The names of your machines and network then appear in a public certificate ledger, so choose names that say nothing private.

You should see: both computers in the list of `tailscale status`, and `tailscale ping OTHER-COMPUTER` answers. **If one location does not allow the client, stop here**: this setup does not fit.

### 2. The server

Choose **A** for a computer of your own, such as a mini-PC that stays plugged in at one location, or **B** for a rented server. Both end with `ssh root@openspec` working over the private network and nothing else reaching the server. From step 3 on they are the same.

#### A. Your own computer

8 GB of memory is enough and 16 GB is comfortable. **Installing Ubuntu erases the disk**: first copy what you want to keep.

1. Write the current [Ubuntu Server LTS](https://ubuntu.com/download/server) to a USB stick and start the computer from it. Connect it to the router by cable if you can. In the installer:
   - Storage: use the whole disk, and check the size of the logical volume `ubuntu-lv`; the installer may give it only part of the disk. Set it to the maximum.
   - Disk encryption: off for a computer that stays at home, since an encrypted one asks for its password at every start and cannot come back by itself after a power cut. On if you carry it with you.
   - Server name `openspec`, and your own user name with a strong password.
   - Switch on **Install OpenSSH server**.
2. In the BIOS set the computer to power on when power returns (often called *Restore on AC Power Loss* or *AC Recovery*).
3. Sign in at its screen, or with `ssh YOU@HOME-ADDRESS` (the address `ip -4 addr` shows). Install updates and Tailscale, and switch sleep off:

   ```bash
   sudo -i
   root# apt update && apt upgrade -y
   root# timedatectl set-timezone America/New_York
   root# systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
   root# apt install -y curl ufw && curl -fsSL https://tailscale.com/install.sh | sh
   root# tailscale up                 # prints an address: open it and sign in
   ```

   You should see: `openspec` in `tailscale status`. In the admin console, on the Machines page, choose **Disable key expiry** in the menu of this server, or it drops out of the network after some months.
4. Let your key in, for your own user and for root:

   ```bash
   you$ ssh-copy-id YOU@openspec       # asks for the password once; run ssh-keygen first if you have no key
   root# install -D -m 600 /home/YOU/.ssh/authorized_keys /root/.ssh/authorized_keys
   you$ ssh root@openspec
   ```

   You should see: the server's prompt, without a question for the server's password. Leave this terminal open.
5. Close everything except the private network. Do not forward any port on your router.

   ```bash
   root# ufw default deny incoming && ufw default allow outgoing && ufw allow in on tailscale0 && ufw enable
   ```

   You should see: a new `ssh root@openspec` still works, and `ssh YOU@HOME-ADDRESS` times out. If you lock yourself out, sign in at its screen and keyboard and run `ufw disable`.

The computer keeps its private name and address wherever it is plugged in, so you can take it along. Shut it down with `poweroff` first; running turns end. At a new place a network cable is the simplest, because Wi-Fi has to be set up at its screen.

#### B. A rented server

This describes DigitalOcean. Another provider will do if it has a console that works while SSH is closed, and a firewall outside the server or else `ufw` as in A.

1. In DigitalOcean create a Droplet: a New York region, the current Ubuntu LTS, Basic, 2 vCPU and 4 GB, your SSH key, hostname `openspec`. Switch on weekly backups. Compare the price shown with what you expect.
2. Create a cloud firewall for it whose only inbound rule is SSH (port 22). Keep the outbound rules.
3. Sign in and install updates and Tailscale:

   ```bash
   you$ ssh root@PUBLIC-ADDRESS
   root# passwd                       # for the Recovery Console; keep it in your password manager
   root# apt update && apt upgrade -y
   root# curl -fsSL https://tailscale.com/install.sh | sh
   root# tailscale up                 # prints an address: open it and sign in
   ```

   You should see: `openspec` in `tailscale status`. In the admin console, on the Machines page, choose **Disable key expiry** in the menu of this server, or it drops out of the network after some months.
4. Open a second terminal and check the private way in **before** closing the public one:

   ```bash
   you$ ssh root@openspec
   ```

   You should see: the server's prompt. Leave this terminal open.
5. Delete the SSH rule of the cloud firewall, so that it has no inbound rules.

   You should see: `ssh root@PUBLIC-ADDRESS` times out, and a new `ssh root@openspec` still works.
6. Try the way back in: in the control panel open the Droplet's **Recovery Console** and sign in as root with the password. The ordinary Droplet Console needs port 22 and no longer works.

   You should see: the server's prompt. If not, put the SSH rule back and solve this first.

### 3. Programs and the user `console`

Node.js must be 22.20 or newer, which may be newer than Ubuntu's own.

```bash
root# apt install -y git gh rsync sqlite3 python3-venv
root# curl -fsSL https://deb.nodesource.com/setup_24.x | bash - && apt install -y nodejs
root# npm install -g @fission-ai/openspec
root# adduser --disabled-password --gecos "" console
root# install -d -m 700 -o console -g console /home/console/.ssh
root# install -m 600 -o console -g console /root/.ssh/authorized_keys /home/console/.ssh/authorized_keys
```

Do not add `console` to the groups `sudo` or `docker`: the agent runs as this user.

```bash
you$ ssh console@openspec
console$ python3 -m venv ~/venv
console$ ~/venv/bin/pip install openspec-console
console$ curl -fsSL https://claude.ai/install.sh | bash
console$ echo 'export PATH=$HOME/venv/bin:$HOME/.local/bin:$PATH' >> ~/.profile && . ~/.profile
console$ OPENSPEC_UI_BIND_HOST=0.0.0.0 openspec-console serve
```

You should see: the last command refuses to start and names `OPENSPEC_UI_BIND_HOST`. If it does not, this release (0.1.0 or older) lacks the check: install the current code with `~/venv/bin/pip install --force-reinstall --no-deps git+https://github.com/digital-duck/openspec-console` and try again.

### 4. Claude Code

```bash
console$ claude auth login
console$ claude auth status
```

Open the printed address on your computer, sign in with your own account, and paste the code back if you are asked for one. You should see: `"loggedIn": true`.

If the sign-in cannot be completed over SSH, run `claude setup-token` on your computer and set the token it prints as `CLAUDE_CODE_OAUTH_TOKEN`, both in `~/.profile` and in the environment file of step 7. That file then holds a secret, so give it mode 600. The token is valid for a year.

To work as on your computer, copy your instructions and settings, but not `~/.claude/.credentials.json`. Look through the settings first: every permission allowed there is allowed on the server too, and hooks or files named in them must exist there.

```bash
you$ scp ~/.claude/CLAUDE.md ~/.claude/settings.json console@openspec:.claude/
```

### 5. GitHub

On GitHub, under Settings, Developer settings, create a **fine-grained personal access token**: only the repositories you will work on (with `graph-store` and `openspec-store`), an expiry date, and the repository permissions **Contents: read and write** and **Pull requests: read and write**. The agent can read this token, so give it nothing more.

```bash
console$ gh auth login --hostname github.com --git-protocol https --with-token    # paste the token, Enter, then Ctrl-D
console$ gh auth setup-git
console$ git config --global url."https://github.com/".insteadOf git@github.com:
console$ git config --global user.name "YOUR NAME" && git config --global user.email YOUR-EMAIL
console$ git ls-remote git@github.com:digital-duck/graph-store.git | head -1
```

You should see: one line with a commit, without a question about a password.

### 6. Stores and repos

```bash
console$ mkdir -p ~/openspec ~/projects && cd ~/openspec
console$ git clone git@github.com:digital-duck/graph-store.git
console$ git clone git@github.com:digital-duck/openspec-store.git
console$ for c in graph-store openspec-store; do for r in $c/*/openspec; do r=${r%/openspec}; n=$(basename $r); openspec store register $r --id ${n//_/-} --yes; done; done
console$ openspec store list
```

You should see: the same store ids as `openspec store list` shows on your computer.

Install the skills. `openspec init` also sets up the folder it is given, so give it an empty one:

```bash
console$ openspec init --tools claude --scope global --no-animation $(mktemp -d)
console$ openspec-store install-skill
console$ ln -sfn ~/openspec/graph-store/graph_store/skills/graph-store ~/.claude/skills/graph-store
```

You should see: `openspec-apply-change`, `openspec-store` and `graph-store` in `ls ~/.claude/skills`.

Then, for each repo you work on, clone it and record where it is. Registering a folder gives one checkout, as on your computer; registering a git URL instead gives each change its own worktree.

```bash
console$ git clone git@github.com:OWNER/REPO.git ~/projects/REPO
console$ openspec-store register ~/projects/REPO
console$ openspec-store locations
```

You should see: the repo with its folder. Set up its own tools (virtual environment, packages) as its README says. Clone this repo too, as `~/projects/openspec-ui`: the next step takes files from it.

### 7. Services

```bash
root# cd /home/console/projects/openspec-ui/deploy/server
root# install -m 644 openspec-console.env /etc/openspec-console.env
root# install -D -m 644 -t /usr/local/lib/openspec-console backup.py
root# install -m 644 -t /etc/systemd/system openspec-console-*.service openspec-console-*.timer
root# systemctl daemon-reload
console$ openspec-console migrate
root# systemctl enable --now openspec-console-engine openspec-console-ui openspec-console-backup.timer
root# systemctl start openspec-console-backup
```

You should see: `systemctl status 'openspec-console-*'` shows the engine and the pages as `active (running)`, and `ls /home/console/backups` shows one file. Read the environment file: if your stores are elsewhere, change `OPENSPEC_UI_STORE_DIR`.

### 8. Publish the pages to your devices

```bash
root# tailscale serve --bg 8501
root# tailscale serve status
```

You should see: an address `https://openspec.YOUR-NETWORK.ts.net` that is available within your network only. Open it on your computer: the board appears. The setting survives a restart.

**Never run `tailscale funnel`**: it publishes to the internet. Never publish port 8001.

### 9. Check

- From both locations the pages load, and a short chat turn on one repo runs.
- Start a turn at one location, close the browser, and open the Console at the other: the turn has gone on, and a waiting question can be answered there.
- `you$ for p in 22 8001 8501; do nc -zv -w 5 ADDRESS $p; done` connects to none, where ADDRESS is the server's address in your home network (tried from another computer there) or the public address of a rented server, and `you$ nc -zv -w 5 openspec 8001` does not connect either.
- After `root# reboot` the pages come back without a sign-in to the server. With your own computer also pull the plug once, while no turn runs, and put it back: it powers on by itself.

## Part 2: Operate

### Move your history from your computer (once)

Only pushed work reaches the server. First find what is not pushed, in every checkout:

```bash
you$ for d in ~/openspec/graph-store ~/openspec/openspec-store ~/projects/*/ ~/projects/*/*/; do [ -d "$d/.git" ] || continue; s=$(git -C "$d" status --short; git -C "$d" log --branches --not --remotes --oneline); [ -n "$s" ] && printf '\n%s\n%s\n' "$d" "$s"; done
```

Commit and push what matters, then `git pull` on the server. Stop the Console on your computer, and copy its database and settings:

```bash
you$ python3 deploy/server/backup.py /tmp/console-move        # in your clone of openspec-ui
you$ scp /tmp/console-move/openspec-ui-*.sqlite3 console@openspec:moved.sqlite3
you$ scp ~/openspec/openspec-ui.settings.yaml console@openspec:openspec/      # only if the file exists
```

Then put `~/moved.sqlite3` in place as in [Restore a backup](#restore-a-backup). You should see: the Chat Log lists your earlier conversations. Claude Code's own sessions do not move, so the first message in an old conversation is answered in a new session, and a notice says that the agent does not remember what came before. Leave the Console on your computer stopped, or the two histories drift apart. Its database is untouched.

### Download the backups every day

The server makes a backup each night at 03:30 (server time) and keeps 14. Your computer downloads them, so the server needs no access to where they end up. Make a key that can only read that folder:

```bash
you$ ssh-keygen -t ed25519 -N "" -f ~/.ssh/openspec-backups
you$ (printf 'command="rrsync -ro /home/console/backups",restrict '; cat ~/.ssh/openspec-backups.pub) | ssh console@openspec 'cat >> ~/.ssh/authorized_keys'
you$ printf '\nHost openspec-backups\n  HostName openspec\n  User console\n  IdentityFile ~/.ssh/openspec-backups\n  IdentitiesOnly yes\n' >> ~/.ssh/config
you$ cd deploy/server                                         # in your clone of openspec-ui
you$ install -D -m 644 -t ~/.local/lib/openspec-console backup.py pull_backups.py
you$ install -D -m 644 -t ~/.config/systemd/user openspec-backups-pull.service openspec-backups-pull.timer
you$ systemctl --user daemon-reload && systemctl --user enable --now openspec-backups-pull.timer
you$ systemctl --user start openspec-backups-pull; journalctl --user -u openspec-backups-pull -n 5
```

You should see: `1 new, the newest is openspec-ui-...`, and the file in `~/openspec/backups/server`. The newest 30 are kept. If the computer was off, the download runs after the next sign-in; it may stay off for two weeks without a gap.

The download fails when the server cannot be reached, or when the newest backup is damaged or more than 2 days old. Look now and then: `systemctl --user --failed` lists it. The files hold your conversations, so keep them on an encrypted disk, and if you can at the other location, so that one theft or fire cannot take both. On a computer without systemd run `python3 pull_backups.py openspec-backups:. FOLDER` from its own scheduler.

### Restore a backup

`BACKUP` is a file made by `backup.py`: one in `~/backups` on the server, one you copied there from your computer, or `~/moved.sqlite3`.

```bash
root# systemctl stop openspec-console-ui openspec-console-engine
console$ cd ~/openspec/data/openspec-ui && mkdir -p replaced && mv openspec-ui.sqlite3* replaced/
console$ cp BACKUP openspec-ui.sqlite3 && chmod 600 openspec-ui.sqlite3
console$ openspec-console migrate
root# systemctl start openspec-console-engine openspec-console-ui
```

You should see: `migrate` says that the database is current or was upgraded, and the Chat Log shows the conversations up to the time of the backup. Then delete `replaced`. The `mv` takes the `-wal` and `-shm` files along; an old one beside a restored database would damage it.

### Upgrade

Restarting the engine ends running turns and turns Accept All and Sync Now off, so first look at the board: no change should be marked *agent running* or waiting.

```bash
root# systemctl start openspec-console-backup
root# systemctl stop openspec-console-ui openspec-console-engine
console$ ~/venv/bin/pip install --upgrade openspec-console && openspec-console migrate
root# systemctl start openspec-console-engine openspec-console-ui
```

You should see: both services `active (running)`. If the engine is `failed`, its log says why. After an upgrade also compare `deploy/server/` with the installed service files. Update the system with `apt upgrade`, and Claude Code with `claude update`.

### Look at the logs

```bash
root# journalctl -u openspec-console-engine -u openspec-console-ui --since today
root# systemctl list-timers openspec-console-backup.timer
```

After five failed starts in five minutes a service stays stopped. Correct the cause, then `systemctl reset-failed` and start it.

### Go back to your computer

Stop the services on the server, run the backup once more, download it, and push all work from the server's checkouts. On your computer pull the repos, move `~/openspec/data/openspec-ui/openspec-ui.sqlite3*` aside, copy the downloaded file there under that name, run `openspec-console migrate`, and start the Console as before.

### A device is lost

At once remove the device on the Machines page of the Tailscale admin console; it then cannot reach the server. Remove its key from `~/.ssh/authorized_keys` of `root` and `console`. If it could have been used in the meantime, also revoke the GitHub token and sign Claude Code out of all devices in your account settings.

### The server is lost, stolen or broken

Remove it on the Machines page of the Tailscale admin console. If someone else may have it, revoke the GitHub token and sign Claude Code out of all devices in your account settings: both sign-ins are on its disk, and so are your conversations. Then set up a new server with Part 1 and restore the newest downloaded backup, or go back to your computer as above.

### A sign-in has expired

- **GitHub** (a push or pull is refused): create a new token and repeat the `gh auth login` line of step 5.
- **Claude** (the chat says it is not signed in): `console$ claude auth login`, or a new `claude setup-token` in the environment file followed by a restart of the engine.
