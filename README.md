# Space Suite

Finished Ink app installs (APKs) and one list, `versions.json`. No code lives here; each app's code stays in its own private repo.

- Each release is tagged with the app and version, like `chores-ink-v0.2.4`.
- `versions.json` gives every app's newest version, download link, size and SHA-256.
- Every Ink app reads that list on launch and about twice a day, downloads its own newer version, checks it, and offers Install. No GitHub token needed.
- Spotter INK's Suite tab reads the same list.

## How releases get here

The **Mirror Ink releases** workflow runs every 30 minutes (or on *Run workflow*). It copies each app's newest published release from its repo, checks the APK's package and version, and updates `versions.json`. Nobody edits this repo by hand.

It needs one repository secret, `SUITE_READ_TOKEN`: a fine-grained GitHub token with **read-only Contents** access to the Ink app repos.
