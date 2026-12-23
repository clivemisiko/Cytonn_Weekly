# Deploying api and web from ghcr.io

## The flow

1. Merge a pull request into `main`.
2. Wait for the **Publish images** run on the Actions tab to go green. It builds two images and
   tags each with `sha-<short commit>` and `latest`:
   - `ghcr.io/clivemisiko/cytonn-weekly-api`
   - `ghcr.io/clivemisiko/cytonn-weekly-web`
3. On the server:

   ```sh
   cd ~/cytonn-weekly
   ./deploy.sh
   ```

   It pulls the compose files with `git pull --ff-only` if the folder is a git clone (on a plain
   copy it skips that, so copy changed compose files or the Caddyfile by hand). Then it pulls the
   two images, recreates `api` and `web`, prunes dangling images and prints `docker compose ps`.
   The proxy is not recreated, so its certificate is left alone. After a change to the Caddyfile, restart it by hand:
   `docker compose -f docker-compose.yml -f docker-compose.server.yml restart proxy` (the certificate lives in a volume, so this is safe).

Nothing is built on the server: `build` is reset for both services in `docker-compose.server.yml`.

## The assistant (agentic)

A third image, `cytonn-weekly-agentic`, is built with the other two (from the repository root, `agentic/Dockerfile`) and
runs as the `agentic` service, published on `127.0.0.1:8020` only. It uses the same hosted database and `.env` as the api
(`CYTONN_AGENTIC_SHARED_DB=1`, set by the compose file), so the same people sign in with the same roles and assignments. It
keeps its drafts, chat history, Word downloads and uploaded files in `./agentic-data` next to the compose files, which the
deploy user must own (uid 1007).

Try it before anyone else does: `ssh -L 8020:127.0.0.1:8020 <deploy-user>@<production-host>`, then open
`http://127.0.0.1:8020`. The public address still shows the old pages.

To make it the public app, change `reverse_proxy web:3000` in `Caddyfile` to `reverse_proxy agentic:8010` and restart the
proxy (see above). Roll back by changing it back. Before switching:

- Drafts use the old app's seats and queue: `CYTONN_DRAFT_CONCURRENCY` (default 3) at once, `CYTONN_DRAFT_QUEUE_MAX` (default 20) waiting. The two services each have their own seats, so lower the api's if memory is short.
- Automatic work belongs to one of the two services. The assistant ignores `CYTONN_AUTO_DRAFT_ENABLED` in `.env` and
  follows `AGENTIC_AUTO_DRAFT` (default 0), so starting it changes nothing for the api. At the swap, set
  `AGENTIC_AUTO_DRAFT=1` and `CYTONN_AUTO_DRAFT_ENABLED=0` in `.env` (the assistant also reads the old app's `./backend/data`, so its inputs, fund list and sent-notice log carry over), then
  `docker compose -f docker-compose.yml -f docker-compose.server.yml up -d --force-recreate api agentic`.
  Doing only one of the two means either no automatic work or everyone emailed twice.
- The sign-in limit works with no setting: each account has its own. To limit by visitor address as well, set
  `CYTONN_FRONT_PROXIES` in `.env` to the public address of every proxy or load balancer in front of the server, separated by
  commas, or `none` when nothing is in front. Set it only once it is confirmed that each of them adds the visitor's address to
  the end of `X-Forwarded-For`; nginx does with `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`, Caddy by itself.
  A load balancer left out of the list would look like one visitor, and one person's mistakes would hold up everyone.
- Set `CYTONN_APP_BASE_URL` to the public address, so the links in emails open the assistant.

## Rolling back

Find the commit on the Actions tab or with `git log`, then:

```sh
./deploy.sh sha-abc1234
```

That tag stays in use until the next `./deploy.sh` with no argument, which goes back to `latest`.

## One-time: make the packages public

After the first run, both packages exist but are private. For each of `cytonn-weekly-api` and
`cytonn-weekly-web`: GitHub profile, **Packages**, the package, **Package settings**,
**Change visibility**, Public. The images hold the built app only, no secrets.

If they stay private instead, the owner logs the server in once with a personal access token that
has only `read:packages`:

```sh
docker login ghcr.io -u clivemisiko
```

and pastes the token at the prompt. The token is never written into this repo, a script or a
compose file.

## Secrets

`.env` and `.env.proxy` live only on the server. They are not part of any image (both
`.dockerignore` files exclude them, and CI builds from a clean checkout that never has them), and a
deploy never reads, copies or changes them.
