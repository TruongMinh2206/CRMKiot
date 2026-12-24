# CRM VPS

Only the host-owned copy of this directory controls releases. Do not run this
from a checkout with production secrets. Keep the controller in /opt/lbglobal/v3
owned by root, mode 0700. Review and install controller changes separately.
No VPS credentials are stored in GitHub. The repository must remain accessible
to the host. The public API is queried only when main differs from current.sha.

## Before migration
Leave lb-v3.timer disabled and /opt/lbglobal/enable-deploy absent. Keep the
maintenance site active. No live database, credentials or sync endpoints are
needed for CI. Run python3 -m unittest discover -s deploy/vps from the repo.
On an isolated Docker host with a main checkout at v3/src and its image tagged
lb-crm:<full SHA>, run python3 verify.py from v3. This uses project lbverify,
temporary synthetic data, no network and no published port. Do not run two
verification jobs concurrently.

## After a separate migration and go-live approval only
- Stop other writers. Verify a consistent SQLite backup and files together,
  test restoration, provision data/crm.db and data/files writable by UID 10001.
  Maintain off-host backups. Check free space for another complete copy.
- Supply root-only crm.env with CRM_ENV=prod, strong SECRET_KEY, ADMIN_PASSWORD
  and reviewed integration settings. DATABASE_URL is forced empty to prevent
  restoration from an old environment. Audit seeded accounts before exposure.
- Install lb-v3.service and lb-v3.timer in /etc/systemd/system and reload systemd.
  Create the enable-deploy marker only when ready. Start the service once.
  Verify health and authentication locally before switching Caddy to reverse
  proxy 127.0.0.1:8000. Then enable the timer if automatic rollout is approved.
- Every five minutes, only a successful push workflow for the exact main SHA
  qualifies. Protect main and review workflow, Dockerfile and migration changes.
  Builds happen before downtime. The host rechecks main before switching.
  The service holds an exclusive lock. Keep all other writers stopped.
- The old container stops before a full local data snapshot. A failed update
  blocks the timer via the blocked marker. Automatic fallback uses the prior
  image only if SQLite passes quick_check with unchanged schema. This does
  not prove semantic compatibility. Pause the timer and remove enable-deploy
  before incompatible changes. Never automatically overwrite live data.
- On failure check journalctl -u lb-v3.service, current.sha, blocked, the
  app logs and snapshots. Resolve migrations manually, verify files and
  business data, then clear blocked only after review. Monitor disk space
  for snapshots and images. No automatic deletion of backups.
