#!/bin/sh
# Copy the current commit to the VPS and restart the service.
# Usage: deploy/deploy.sh <ssh-host>
set -e
HOST="$1"
REV=$(git rev-parse --short HEAD)
git archive --format=tar.gz -o /tmp/nw.tar.gz HEAD
scp -q /tmp/nw.tar.gz "$HOST":/tmp/nw.tar.gz
ssh "$HOST" "set -e
rm -rf /opt/night-watch/app-src.new && mkdir -p /opt/night-watch/app-src.new
tar -xzf /tmp/nw.tar.gz -C /opt/night-watch/app-src.new && echo $REV > /opt/night-watch/app-src.new/DEPLOYED_COMMIT
/opt/night-watch/venv/bin/pip install -q -r /opt/night-watch/app-src.new/requirements.txt
rm -rf /opt/night-watch/app-src.old && mv /opt/night-watch/app-src /opt/night-watch/app-src.old
mv /opt/night-watch/app-src.new /opt/night-watch/app-src && chown -R nightwatch:nightwatch /opt/night-watch
systemctl restart night-watch && sleep 2 && curl -s http://127.0.0.1:8100/health && echo && cat /opt/night-watch/app-src/DEPLOYED_COMMIT"
