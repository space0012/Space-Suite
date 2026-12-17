#!/usr/bin/env python3
"""Copies each Ink app's newest published release into Space Suite and rebuilds versions.json.

Runs in GitHub Actions (see .github/workflows/mirror.yml). Reads the private app repos with
SUITE_READ_TOKEN (read-only), writes this repo's releases with GITHUB_TOKEN. Only apps listed in
tools/apps.json are copied, and each APK must carry that app's package name and version.
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SUITE = os.environ.get("GITHUB_REPOSITORY", "space0012/Space-Suite")
READ = os.environ.get("SUITE_READ_TOKEN", "").strip()
WRITE = os.environ.get("GITHUB_TOKEN", "").strip()
API = "https://api.github.com"
VERSION = re.compile(r"^v?(\d+(?:\.\d+){1,3})$")


def call(url, token, method="GET", data=None, accept="application/vnd.github+json", ctype=None):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", accept)
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "space-suite-mirror")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if ctype:
        req.add_header("Content-Type", ctype)
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def download_asset(url):
    """Asset bytes. GitHub redirects to a signed address, which must not get the token."""
    req = urllib.request.Request(url)
    req.add_header("Accept", "application/octet-stream")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "space-suite-mirror")
    req.add_header("Authorization", "Bearer " + READ)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=120) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise
        nxt = e.headers.get("Location", "")
        if not nxt.startswith("https://"):
            raise
    with urllib.request.urlopen(urllib.request.Request(nxt, headers={"User-Agent": "space-suite-mirror"}), timeout=300) as r:
        return r.read()


def key(v):
    return tuple(int(x) for x in v.split("."))


def newest_release(repo):
    """The highest x.y(.z) release that isn't a draft and has an .apk."""
    rels = json.loads(call(f"{API}/repos/{repo}/releases?per_page=20", READ))
    best = None
    for r in rels:
        if r.get("draft"):
            continue
        m = VERSION.match(r.get("tag_name", ""))
        if not m:
            continue
        apks = [a for a in r.get("assets", []) if a["name"].lower().endswith(".apk")]
        if not apks:
            continue
        if best is None or key(m.group(1)) > key(best[0]):
            best = (m.group(1), r, apks[0])
    return best


def badging(apk):
    tools = sorted(glob.glob(os.path.join(os.environ.get("ANDROID_HOME", "/usr/local/lib/android/sdk"), "build-tools", "*", "aapt2")))
    if not tools:
        sys.exit("aapt2 not found")
    out = subprocess.run([tools[-1], "dump", "badging", apk], capture_output=True, text=True, check=True).stdout
    m = re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']*)'", out)
    if not m:
        sys.exit("can't read the APK's package line")
    return m.group(1), int(m.group(2)), m.group(3)


def suite_release(tag):
    try:
        return json.loads(call(f"{API}/repos/{SUITE}/releases/tags/{tag}", WRITE))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def main():
    if not READ:
        sys.exit("Add the SUITE_READ_TOKEN secret (read-only access to the Ink app repos) to run the mirror.")
    apps = json.load(open(os.path.join(HERE, "apps.json")))["apps"]
    path = os.path.join(ROOT, "versions.json")
    listing = json.load(open(path)) if os.path.exists(path) else {}
    entries = listing.get("apps", {})
    changed = False
    for app in apps:
        k = app["key"]
        try:
            found = newest_release(app["repo"])
        except urllib.error.HTTPError as e:
            print(f"::warning::{app['name']}: can't read {app['repo']} releases ({e.code}); skipped")
            continue
        if not found:
            print(f"{app['name']}: no published release yet")
            continue
        version, rel, asset = found
        tag = f"{k}-v{version}"
        have = entries.get(k)
        if have and have.get("version") == version and suite_release(tag):
            print(f"{app['name']} {version}: already in Space Suite")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            apk = os.path.join(tmp, "app.apk")
            with open(apk, "wb") as f:
                f.write(download_asset(asset["url"]))
            pkg, code, name = badging(apk)
            if pkg != app["package"]:
                print(f"::error::{app['name']} {version}: APK is {pkg}, expected {app['package']}; skipped")
                continue
            if name.lstrip("v") != version:
                print(f"::error::{app['name']}: APK says {name}, release says {version}; skipped")
                continue
            data = open(apk, "rb").read()
            sha = hashlib.sha256(data).hexdigest()
            file_name = re.sub(r"[^A-Za-z0-9._-]", "_", asset["name"])
            notes = (rel.get("body") or "").strip()
            r = suite_release(tag)
            if r is None:
                r = json.loads(call(f"{API}/repos/{SUITE}/releases", WRITE, "POST", json.dumps({
                    "tag_name": tag, "name": f"{app['name']} {version}", "body": notes,
                    "draft": False, "prerelease": False, "make_latest": "false",
                }).encode(), ctype="application/json"))
            if not any(a["name"] == file_name for a in r.get("assets", [])):
                upload = r["upload_url"].split("{")[0] + "?name=" + file_name
                call(upload, WRITE, "POST", data, ctype="application/vnd.android.package-archive")
            entries[k] = {
                "name": app["name"], "package": pkg, "version": version, "versionCode": code,
                "size": len(data), "sha256": sha,
                "url": f"https://github.com/{SUITE}/releases/download/{tag}/{file_name}",
                "notes": notes[:2000],
            }
            changed = True
            print(f"{app['name']} {version}: copied to Space Suite")
    if changed:
        listing = {"about": "Ink Suite apps: newest version of each, read by the apps' updaters and Spotter INK's Suite tab.",
                   "apps": dict(sorted(entries.items()))}
        with open(path, "w") as f:
            json.dump(listing, f, indent=2)
            f.write("\n")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")


if __name__ == "__main__":
    main()
