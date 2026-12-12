# Nyx PF — Astrometry.net

An executable Processing Function (PF) for [Nyx Pipeline](https://nyxlib.org/).
It plate-solves one astronomical FITS image and produces a new FITS image with
its celestial World Coordinate System (WCS). Pixel values are checked against
the input before the result is published. There is no resampling or photometric
calibration.

## Backends

| Backend | Implementation | Requirements |
| --- | --- | --- |
| `local` (default) | Astrometry.net `solve-field` | Executable and suitable local index files |
| `web` | Nova API | API key, network access, and a Nova-compatible server |

For a self-hosted Nova instance, select `web` and set `server_url` to its base URL
(e.g. `http://127.0.0.1:8000`). For a completely offline installation, select
`local`. The web backend sends the original FITS to the selected server and
requests non-public visibility and no reuse permissions. This is not a guarantee
of confidentiality or deletion; use the local backend for sensitive images.

## Nyx Pipeline installation

This repository follows the repository manifest and executable PF contract of
Nyx Pipeline **0.2.7**, using the public **nyx-pipeline-pf 0.1.1** SDK. Python 3.12
or later is required.

1. Publish the contents of this repository to GitHub and create a `v1.0.0` tag.
2. Register the Git repository in Nyx Pipeline using its HTTPS URL and tag
   (or a pinned commit), then install the revision.
3. Add the `Astrometry.net` PF to a graph, bind the input image, select a backend
   and connect the solved image to downstream PFs.

The server installs the Python dependencies from `pyproject.toml` along with the
SDK. It uses `repository.json` to discover `pfs/astrometry.py`; the descriptor
is supplied dynamically through `--describe` rather than duplicated in JSON.

### Server sandbox and credentials

Nyx Pipeline 0.2.7 declares network access statically per PF. Because this PF
supports both backends, its descriptor contains `network: true`. On that server
version, `allow_network: true` must be authorized in the server configuration
for **both** modes; local mode itself performs no HTTP requests. Do not enable
network access globally unless allowed by the administrator. A future server
with per-run network permissions could distinguish the two modes.

For standalone web execution, use the `ASTROMETRY_API_KEY` environment variable
or the optional `api_key_file` input. The production Nyx bubblewrap sandbox
clears custom environment variables, so the file input is necessary in that
version. Bind a protected text file containing only the key. It is an ordinary
Nyx input dataset, **not a dedicated secret store**: its contents may be visible
to users with dataset access, so use it only in a trusted, access-restricted
installation. Never put the key into graph parameters, a Git repository, or
logs. Do not bind a key file when it is not needed. Only send credentials and
images to trusted endpoints. Prefer HTTPS (HTTP is allowed for local services).

The local backend creates its own minimal solver configuration in the workdir.
The system index location is `/usr/share/astrometry`, which is available under
Nyx's read-only `/usr` mount. To use another index location, bind it as the
`index_directory` input. The directory must contain regular `index-*.fits` files
at its root. The server's dataset validation may reject symbolic links. The
solver must be installed on the actual worker host, not the client workstation.

## Inputs and outputs

| Slot | Direction | Type | Required |
| --- | --- | --- | --- |
| `image` | Input | `.fits`, `.fit`, `.fts` | Yes |
| `api_key_file` | Input | `.txt` | No; web only |
| `index_directory` | Input | Directory | No; local only |
| `image` | Output | `.fits` | Yes |

The initial version intentionally accepts only single-HDU, two-dimensional FITS
images. FITS cubes, mosaics with multiple HDUs, compressed FITS and collections
are outside this contract. The original image is never modified. The calibrated
FITS is the native Astrometry.net output, including its WCS (TAN/SIP when the
solver returns it). Non-WCS header metadata is handled by Astrometry.net; exact
header-card preservation is not guaranteed. The PF verifies pixel equality,
image dimensions, celestial WCS, and finite sky coordinates at the center and
corners. These checks do not constitute an independent astrometric accuracy test.

## Parameters

| Parameter | Default | Description |
| --- | --- | --- |
| `backend` | `local` | `local` or `web` |
| `server_url` | `https://nova.astrometry.net` | Base URL for the web backend |
| `scale_min` | `null` | Lower pixel scale bound, arcsec/pixel |
| `scale_max` | `null` | Upper pixel scale bound, arcsec/pixel |
| `center_ra` | `null` | Approximate field center RA, degrees |
| `center_dec` | `null` | Approximate field center Dec, degrees |
| `radius` | `5.0` | Search radius, degrees, when a center is supplied |
| `downsample` | `1` | Source extraction downsampling factor (1–16) |
| `timeout` | `600` | Solver timeout in seconds (10–7200) |

Both scale bounds must be set together, with the lower bound strictly below the
upper bound. RA and Dec must also be set together. Leave hints unset for a blind
solve. Downsampling is a source-extraction hint, not a resampling of the output.
The web timeout includes queue time; HTTP socket timeouts and the deadline are
checked separately, and slow individual transfers can exceed the nominal wall
clock deadline. A remote job may continue after a client timeout or cancellation.
The web upload uses `requests` multipart encoding and buffers the image in RAM.
The local solver CPU limit and subprocess timeout are set from the same parameter.
Adjust Nyx scheduling memory to the image and indexes used (default 2048 MiB).

## Standalone execution

Create a virtual environment and install the repository:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

If the SDK is not published to your package index, first install the SDK from
the Nyx Pipeline source checkout:

```bash
python -m pip install /path/to/nyx-pipeline/sdk
python -m pip install .
```

Inspect the public PF contract without running a solve:

```bash
nyx-pf-astrometry --describe
nyx-pf-astrometry --help
```

### Local backend (Ubuntu/Debian)

```bash
sudo apt install astrometry.net
```

Install the index files appropriate to the field of view of your instrument;
see the [Astrometry.net installation guide](https://astrometry.net/doc/readme.html).
No index catalogs are bundled with this PF. Place an input named `image.fits` in
the current directory and adapt `examples/local.json` to your actual pixel scale
(or omit both bounds for blind solving).

```bash
nyx-pf-astrometry --workdir work/local --config examples/local.json
```

### Web backend

Obtain a key from the Nova account page at the selected service, then enter it
without writing it to shell history:

```bash
read -rs -p 'Nova API key: ' ASTROMETRY_API_KEY; echo
export ASTROMETRY_API_KEY
nyx-pf-astrometry --workdir work/web --config examples/web.json
unset ASTROMETRY_API_KEY
```

Both examples write `output/solved.fits` relative to the invocation directory.
Use distinct paths for concurrent standalone runs. Nyx-managed runs already
provide private work directories and staging output paths. The PF emits SDK
progress events and returns a nonzero exit code when solving or validation fails.

## Tests

```bash
python -m pip install '.[test]'
python -m pytest -q
```

The tests exercise the SDK descriptor, parameter checking, the local command and
mocked Nova requests. FITS/WCS tests use synthetic images; they do not prove that
a real star field is solved successfully. Neither a Nova API key nor local
astrometric index files are needed for these tests. A GitHub Actions workflow is
provided. If the SDK is not available on the configured package index, set the
repository variable `NYX_SDK_SOURCE` to an installable SDK 0.1.1 package URL
(or a `git+https` source URL including the SDK subdirectory and pinned revision).

## GitHub publishing

```bash
git init
git add .
git commit -m "Initial Astrometry.net processing function"
git branch -M main
git tag v1.0.0
git remote add origin https://github.com/YOUR-ACCOUNT/nyx-pf-astrometry.git
git push -u origin main
git push origin v1.0.0
```

## References

- [Nova API](https://astrometry.net/doc/net/api.html)
- [Astrometry.net command-line solver and indexes](https://astrometry.net/doc/readme.html)
- [Astropy WCS](https://docs.astropy.org/en/stable/wcs/)

## License

MIT (see `LICENSE`). Astrometry.net and the Python dependencies are separately
licensed; this repository does not redistribute the solver or index catalogs.
