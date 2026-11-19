# Update Workbench

## Rebuild from source

Select the revision you want in your local checkout. Finish active work, stop the gateway, then run these commands from the checkout with its Python environment active.

```sh
python -m nanobot update --dev
python -m nanobot webui
```

Start the same gateway profile again and check its running version and commit in **Settings → About**. Workbench builds the browser assets and reinstalls the package from the selected checkout. This build has no online release feed.

## Check a saved update

If the browser remembers a pending job from a previous installation, open **Settings → About → View details** to read its status. **Check again** reads the same job. From a working gateway environment, you can also inspect the saved job with `python -m nanobot update --job <job-id>`.

If an update has already changed package files and service recovery has failed, use the saved job's standalone recovery command before rebuilding. Keep the original job directory and backup until recovery is verified.

## Standalone recovery

When automatic recovery is unavailable or reports failure, the WebUI can show a repair command containing the saved job ID and exact Python and launcher paths. Copy that command and run it **on the gateway computer, as the original OS user**. It does not require a working nanobot environment, but it does need the original base Python.

The following examples assume the gateway uses your terminal's normal home directory and a Python 3.11+ command. Prefer the exact paths shown by the WebUI when they differ.

macOS / Linux:

```sh
python3 -I -S ~/.nanobot/updates/recover.py <job-id>
python3 -I -S ~/.nanobot/updates/recover.py <job-id> --repair
```

Windows PowerShell:

```powershell
python -I -S "$env:USERPROFILE\.nanobot\updates\recover.py" <job-id>
python -I -S "$env:USERPROFILE\.nanobot\updates\recover.py" <job-id> --repair
```

The first command only inspects the job. `--repair` shows its saved version, environment and backup, then asks for confirmation; `--yes` skips that prompt only when used with `--repair`. Repair reuses the same verified files without downloading another release. If installation finished but restart failed, it retries restart rather than reinstalling packages. Merely preparing files does not make a job eligible for repair.

Keep the original job directory and backup until recovery is verified. Missing or changed files and an independently modified environment require operator repair. Do not restore backups over live data. Downgrading and restoring user data are separate, owner-managed operations.

For the saved-job and release-enabled gateway interfaces, see the [update protocol](update-protocol.md).
