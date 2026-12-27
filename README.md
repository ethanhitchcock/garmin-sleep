# Garmin sleep

Notices each new night of sleep in Garmin Connect, edits it once, and records whether the edit lasts. It runs until you stop it.

It checks Garmin every 5 minutes from 04:00 to 11:00. As soon as a night appears:

- **Start** moves to 22:30.
- **End** stays at your real wake time, unless the night would then be less than 5 minutes longer than the original. In that case the end moves later to make up the difference.

| Garmin recorded | Becomes | Why |
| --- | --- | --- |
| 23:30 to 06:00 | 22:30 to 06:00 | Late night: the real wake time stays |
| 22:33 to 06:00 | 22:30 to 06:02 | 3 minutes at the start, 2 at the end |
| 21:45 to 05:30 | 22:30 to 06:20 | Early night: the time cut from the start goes on the end |

It looks again after 15 minutes, 1 hour, 6 hours and 24 hours. If Garmin has put the original times back, that is recorded and emailed to you, but the edit is not made again.

## Know before you start

- Garmin has no official way to edit sleep. This uses [python-garminconnect](https://github.com/cyberjunky/python-garminconnect), which calls the private endpoint behind the "Edit sleep" button and signs in the way Garmin's mobile app does. Garmin could block it or restrict the account.
- Only the start and end can be set. Garmin works out time asleep and sleep stages itself, so those may change by a different amount.
- Garmin has no undo. The original times are saved before every edit, and `restore` puts them back.

## Set up

You need Docker with Compose. Check with `docker compose version`; if that fails, [install Docker](https://docs.docker.com/engine/install/).

1. Create the settings file and fill in the email settings:

   ```sh
   cp .env.example .env && chmod 600 .env && nano .env
   ```

2. Build it, then send yourself a test email:

   ```sh
   docker compose build
   docker compose run --rm app test-email
   ```

3. Log in with your normal Garmin Connect email and password. The password is used once and not saved. The session is saved in a Docker volume.

   ```sh
   docker compose run --rm app login
   ```

4. Run the manual test on a night from at least two days ago. It edits the night, checks it, and puts it back. No other night is edited until this passes.

   ```sh
   docker compose run --rm app manual-test 2027-01-10
   ```

5. Start it. The first edit is the next morning.

   ```sh
   docker compose up -d
   ```

## Everyday use

```sh
docker compose exec app garmin-sleep report   # results so far
docker compose logs -f                        # what it is doing
docker compose stop                           # stop editing
docker compose up -d                          # start again
```

Stop it before running `login`, `show`, `manual-test` or `restore`. Two processes sharing one Garmin session can sign each other out.

```sh
docker compose stop
docker compose run --rm app restore 2027-01-12   # put one night back
docker compose up -d
```

`docker compose down -v` also deletes the saved login and the original times, so restore any nights you want back first.

## Development

```sh
uv sync
uv run pytest && uv run ruff check && uv run mypy
```

`garmin.py` is the only file that talks to Garmin, `sleep.py` holds the rule for the new times, and `watcher.py` decides when to act.
