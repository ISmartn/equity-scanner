# Deploying to the Oracle Cloud Micro VM

Target: `opc@130.210.59.180`, Oracle Linux 9, 1 GB RAM, served at http://130.210.59.180.

Layout on the VM:

| Path | Contents | Owner |
|------|----------|-------|
| `/opt/app/docker-compose.yml` | from `deploy/docker-compose.yml` | root |
| `/opt/app/.env` | production secrets, mode 600 | root |
| `/opt/app/frontend/` | `frontend/dist` | root, SELinux `httpd_sys_content_t` |
| `/opt/app/data/` | `trading.db` and the small data files | uid 10001 (container user) |
| `/opt/app/backend-data/` | order-flow and OI logs | uid 10001 |
| `/etc/nginx/nginx.conf`, `/etc/nginx/conf.d/equity-scan-lab.conf` | from `deploy/nginx/` | root |
| `/etc/cron.d/equity-scan-lab-ingest` | from `deploy/cron/` | root |

Local shell setup used by every step:

```bash
cd ~/self_projects/testing_lab
export KEY=~/.ssh/ssh-key-2026-11-30.key VM=opc@130.210.59.180 DOCKER_CONTEXT=default
vm() { ssh -i "$KEY" "$VM" "$@"; }
```

## 0. Check the VM after a reboot

```bash
vm 'uptime; free -m; swapon --show'
```

Both `/.swapfile` (498 MB) and `/swapfile` (2 GB) should be listed. If `/swapfile` is missing:

```bash
vm 'sudo swapon /swapfile && grep -q "^/swapfile " /etc/fstab || echo "/swapfile none swap defaults 0 0" | sudo tee -a /etc/fstab'
```

## 1. Stop oracle-cloud-agent and background dnf

The agent uses 150–250 MB. Stopping it turns off OCI monitoring metrics, the Bastion plugin and OS Management in the console.

```bash
vm 'sudo systemctl disable --now oracle-cloud-agent oracle-cloud-agent-updater
    sudo systemctl disable --now dnf-makecache.timer
    free -m'
```

To bring them back later: `sudo systemctl enable --now oracle-cloud-agent oracle-cloud-agent-updater dnf-makecache.timer`.

## 2. Install Docker CE and Nginx, watching memory

Open a **second terminal** and leave this running:

```bash
ssh -i ~/.ssh/ssh-key-2026-11-30.key opc@130.210.59.180 'vmstat -S M 5'
```

If `free` drops near 0 and `si`/`so` (swap in/out) stay in the hundreds for minutes, the VM is thrashing; wait rather than starting another SSH command.

In the first terminal, one stage at a time. Only the three repos needed are read, which keeps dnf's metadata small:

```bash
vm 'sudo dnf config-manager --add-repo https://download.docker.com/linux/oracle/docker-ce.repo'

REPOS="--disablerepo='*' --enablerepo=ol9_baseos_latest,ol9_appstream,docker-ce-stable"

vm "sudo dnf $REPOS --setopt=install_weak_deps=False makecache"
vm "sudo dnf $REPOS --setopt=install_weak_deps=False install -y nginx"
vm "sudo dnf $REPOS --setopt=install_weak_deps=False install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin"
vm "sudo dnf $REPOS --setopt=install_weak_deps=False install -y rsync"
```

Enable the services and check versions:

```bash
vm 'sudo systemctl enable --now docker
    sudo systemctl enable nginx
    sudo systemctl enable --now crond
    sudo usermod -aG docker opc
    docker --version; docker compose version; nginx -v; free -m'
```

(`usermod` takes effect on the next SSH login; the steps below use `sudo docker` anyway.)

## 3. Firewall and SELinux

```bash
vm 'sudo firewall-cmd --permanent --add-service=http --add-service=https
    sudo firewall-cmd --reload
    sudo firewall-cmd --list-services
    sudo setsebool -P httpd_can_network_connect 1
    getsebool httpd_can_network_connect'
```

**Also open the ports in OCI itself.** The VM firewall is only half of it: in the OCI Console go to
*Networking → Virtual cloud networks → your VCN → Security Lists → Default Security List → Add Ingress Rules* and add
source `0.0.0.0/0`, TCP, destination port `80` (and `443` if you add TLS later). Without this, step 7's external `curl` times out.

## 4. Copy the image, frontend and database to /opt/app

Build locally (skip if `/tmp/esl-release` is current):

```bash
(cd frontend && npm run build)
docker build -f deploy/Dockerfile.backend -t equity-scan-lab-backend:latest .
mkdir -p /tmp/esl-release
docker save equity-scan-lab-backend:latest | gzip -1 > /tmp/esl-release/backend-image.tar.gz
backend/.venv/bin/python -c "
import sqlite3; s=sqlite3.connect('data/trading.db'); d=sqlite3.connect('/tmp/esl-release/trading.db'); s.backup(d)"
```

`trading.db` is copied with SQLite's backup API because the dev backend keeps writing to it; a plain `cp` can catch it mid-write.

Create the directories on the VM:

```bash
vm 'sudo mkdir -p /opt/app/{frontend,data,backend-data} /opt/app/release
    sudo chown -R opc:opc /opt/app
    sudo chmod 755 /opt/app'
```

Transfer (resumable; the database is 1.6 GB):

```bash
RSYNC="rsync -avP --partial -e \"ssh -i $KEY\""
eval $RSYNC /tmp/esl-release/backend-image.tar.gz $VM:/opt/app/release/
eval $RSYNC --delete frontend/dist/ $VM:/opt/app/frontend/
eval $RSYNC /tmp/esl-release/trading.db $VM:/opt/app/data/
eval $RSYNC --exclude 'trading.db*' --exclude 'timeline.db' --exclude '*.log' \
     --exclude '*.session' --exclude 'mtf_rsi_cache/' data/ $VM:/opt/app/data/
eval $RSYNC --exclude 'logs/' --exclude '*.log' backend/data/ $VM:/opt/app/backend-data/
scp -i "$KEY" deploy/docker-compose.yml $VM:/opt/app/docker-compose.yml
scp -i "$KEY" deploy/nginx/nginx.conf deploy/nginx/equity-scan-lab.conf deploy/cron/equity-scan-lab-ingest $VM:/opt/app/release/
```

Load the image and set ownership and SELinux labels:

```bash
vm 'gunzip -c /opt/app/release/backend-image.tar.gz | sudo docker load
    sudo docker images equity-scan-lab-backend
    sudo chown -R 10001:10001 /opt/app/data /opt/app/backend-data
    sudo chown -R root:root /opt/app/frontend /opt/app/docker-compose.yml
    sudo semanage fcontext -a -t httpd_sys_content_t "/opt/app/frontend(/.*)?"
    sudo restorecon -Rv /opt/app/frontend | tail -2
    df -h / ; free -m'
```

## 5. Production .env

Get fresh Upstox access tokens first (they expire every day at about 03:30 IST). Then, locally:

```bash
python3 deploy/make-prod-env.py /tmp/esl-release/prod.env
scp -i "$KEY" /tmp/esl-release/prod.env $VM:/tmp/prod.env
vm 'sudo install -m 600 -o root -g root /tmp/prod.env /opt/app/.env && rm -f /tmp/prod.env
    sudo ls -l /opt/app/.env'
rm -f /tmp/esl-release/prod.env
```

The script prompts for the tokens with hidden input, drops the local-only `TIMESFM_FIN_*` paths, and writes the file with mode 600. It never prints values.

**Daily token refresh** (until there is an automated login): edit the two token lines, then recreate the container, since `restart` does not re-read `env_file`:

```bash
vm 'sudo vi /opt/app/.env && sudo docker compose -f /opt/app/docker-compose.yml up -d --force-recreate backend'
```

## 6. Start the backend and Nginx

```bash
vm 'cd /opt/app && sudo docker compose up -d
    sleep 30
    sudo docker compose ps
    sudo docker logs --tail 30 equity-scan-lab-backend
    curl -fsS http://127.0.0.1:9000/api/health'
```

Nginx:

```bash
vm 'sudo cp -n /etc/nginx/nginx.conf /etc/nginx/nginx.conf.orig
    sudo install -m 644 /opt/app/release/nginx.conf /etc/nginx/nginx.conf
    sudo install -m 644 /opt/app/release/equity-scan-lab.conf /etc/nginx/conf.d/equity-scan-lab.conf
    sudo nginx -t && sudo systemctl restart nginx
    systemctl is-active nginx'
```

## 7. Midnight cron job

Runs `scripts/ingest_daily.py` in a throwaway container at 00:00 IST, against the same `/opt/app/data`. The Upstox token from that day is still valid at midnight. `flock` keeps two runs from overlapping.

```bash
vm 'sudo install -m 644 -o root -g root /opt/app/release/equity-scan-lab-ingest /etc/cron.d/equity-scan-lab-ingest
    sudo restorecon -v /etc/cron.d/equity-scan-lab-ingest
    systemctl is-active crond
    cat /etc/cron.d/equity-scan-lab-ingest'
```

Test it once by hand (takes a few minutes on this VM):

```bash
vm 'sudo docker compose -f /opt/app/docker-compose.yml --profile jobs run --rm ingest 2>&1 | tail -20'
```

Next morning, check: `vm 'sudo tail -30 /var/log/equity-scan-lab-ingest.log'`.

## 8. Verify end to end

On the VM:

```bash
vm 'curl -s -o /dev/null -w "frontend %{http_code}\n" http://127.0.0.1/
    curl -s -o /dev/null -w "spa route %{http_code}\n" http://127.0.0.1/order-flow
    curl -fsS http://127.0.0.1/api/health; echo
    curl -fsS http://127.0.0.1/api/order-flow/status; echo
    sudo docker stats --no-stream; free -m'
```

From your machine:

```bash
curl -s -o /dev/null -w "frontend %{http_code}\n" http://130.210.59.180/
curl -fsS http://130.210.59.180/api/health; echo
```

Then open http://130.210.59.180/live-scan and press start. Expect `438` subscribed keys (F&O only).

## Expected resource use

Measured locally under the same 900 MB cap: backend about 180–210 MB idle, about 265 MB with live scan being viewed, under about 350 MB during a momentum scan. The cash segment of live scan is empty on the server by design (`LIVE_SCAN_UNIVERSE=fno`); the Forecast page returns 503 because the image is built without torch.

## Rollback

```bash
vm 'cd /opt/app && sudo docker compose down
    sudo cp /etc/nginx/nginx.conf.orig /etc/nginx/nginx.conf && sudo rm -f /etc/nginx/conf.d/equity-scan-lab.conf
    sudo rm -f /etc/cron.d/equity-scan-lab-ingest
    sudo systemctl restart nginx'
```
