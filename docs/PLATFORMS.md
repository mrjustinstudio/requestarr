# Where Requestarr runs: the roadmap

Today Requestarr ships as a Docker image. The aim is to run everywhere Radarr does: Windows, macOS,
Linux, Docker, NAS boxes (Synology, Unraid, TrueNAS) and FreeBSD. This page says what's planned and
in what order. Nothing below the Docker image is built yet, and the order can change with what
people ask for.

## Where it stands

- Requestarr is a Python web server (FastAPI) with the website built into it. The website is built
  once with Node (Vite) into `backend/requestarr/static/`, and the Python package carries it.
- The Docker image is published for x86 (amd64) and ARM (arm64) at
  `ghcr.io/mrjustinstudio/requestarr`, from each version tag.
- Settings come from `REQUESTARR_*` environment variables. Everything it keeps (database, logs,
  profile photos, reports) is in one data folder, `./data` unless `REQUESTARR_DATA_DIR` says otherwise.

## What every other build needs first

1. **A proper data folder for each system,** instead of `./data` beside wherever it was started:
   - Windows: `C:\ProgramData\Requestarr`
   - macOS: `~/Library/Application Support/Requestarr`
   - Linux and FreeBSD packages: `/var/lib/requestarr`
   - Docker: `/data`, as now.

   Plus a `--data` option.
2. **One website build, used everywhere.** CI builds the website once, and every system's build
   takes that result.
3. **A bundled Python for the desktop builds,** so nobody has to install Python: PyInstaller in its
   "one folder" mode (fewer virus-scanner false alarms than "one file"), or a ready-made portable
   Python (`python-build-standalone`) with Requestarr's packages beside it.
4. **A start test for each build:** start it, wait for `/api/system/health`, open the home page,
   the same check the Docker build has.
5. **A "new version" notice in the app,** linking to the download page. Self-updating comes later.

## Each system

### Docker (and so most NAS boxes)
Done: the multi-arch image above, with a `docker-compose.yml` in the README. QNAP, OpenMediaVault and
Asustor all run it too.

### Synology
The Docker image through Container Manager, with a step-by-step guide on the wiki. A native package
(`.spk`, through SynoCommunity) only if people ask: DSM 7 runs those as a limited user, and builds
are per processor family.

### Unraid
A Community Applications template: a small XML file pointing at the image, with the port, the
`/data` folder, `PUID`/`PGID` and the main settings. Listing needs a support thread and an icon.

### TrueNAS
TrueNAS SCALE 24.10 and later runs apps as Docker Compose, so "Install via YAML" with the README's
compose file works now. A listing in the official apps catalog (`truenas/apps`) comes later.

### Windows
An installer (Inno Setup), a `.zip` for people who'd rather not install, and a Windows service so it
runs without anyone signed in. The builds will be unsigned at first, so Windows SmartScreen warns the
first time:

1. In the "Windows protected your PC" box, click **More info**.
2. Click **Run anyway**.

### macOS
`Requestarr.app` in a `.dmg`: it starts the server, opens the browser and adds a menu bar icon
(Open, Stop, Start at login). It needs signing and Apple's notarizing, or macOS refuses to open it.
Apple Silicon first; Intel Macs maybe.

### Linux
1. A self-contained `.tar.gz` for x86 and ARM, with a systemd service file and a short install
   script that makes a `requestarr` user, the data folder and the service.
2. Later, `.deb` and `.rpm` packages, and maybe an AUR entry.
3. For people who like Python tools: `pipx install` of a wheel attached to each release.

### FreeBSD
First the Python package with an `rc.d` service script and a guide; later a FreeBSD port, if there's
interest and a maintainer.

## Order

1. **Public Docker image** (x86 and ARM), with guides for Docker, Synology, Unraid and TrueNAS.
   Done in 0.9.0.
2. **Data folder defaults and the `--data` option,** plus the "new version" notice.
3. **Python wheel on each release,** with the systemd and `rc.d` files.
4. **Windows** installer, zip and service.
5. **macOS** app.
6. **Self-contained Linux** `.tar.gz`, then `.deb`/`.rpm`.
7. **Listings:** Unraid Community Applications, then the TrueNAS catalog.
8. **On request:** a FreeBSD port, a native Synology package.

Want one sooner? Say so in [an issue](https://github.com/mrjustinstudio/requestarr/issues).
