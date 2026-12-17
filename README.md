# Nyx PF — Astrometry.net

An executable Processing Function (PF) for [Nyx Pipeline](https://nyxlib.org/).
It plate-solves one or more astronomical FITS images, independently and in
manifest order, and writes their celestial World Coordinate Systems (WCS) to
new FITS files, or replaces each input in standalone in-place mode. Pixel values
are checked against each input before the result is published. There is no resampling or photometric
calibration.

## Backends

| Backend | Implementation | Requirements |
| --- | --- | --- |
| `local` (default) | Astrometry.net `solve-field` | Executable and suitable local index files |
| `web` | Nova API | API key, network access, and a Nova-compatible server |

For a self-hosted Nova instance, select `web` and set `server_url` to its base URL
(e.g. `http://127.0.0.1:8000`). For a completely offline installation, select
`local`. The web backend sends only the selected image pixels as a temporary FITS to the selected server and
requests non-public visibility and no reuse permissions. This is not a guarantee
of confidentiality or deletion; use the local backend for sensitive images.

## Nyx Pipeline installation

This repository follows the repository manifest and executable PF contract of
Nyx Pipeline **1.0.0**, using the public **nyx-pipeline-pf 0.2.0** SDK.
The SDK and JSON schemas are unchanged from Nyx Pipeline 0.2.77.
The dependency is pinned to 0.2.0, matching the server. No SDK patch is required.
Install the new PF revision and republish workflows to select it; existing
installations are immutable. If the SDK is installed from a local checkout, configure
`sdk_path` to the matching SDK source as usual.
Python 3.12 or later is required.

1. Publish the contents of this repository to GitHub and create a `v1.6.1` tag.
2. Register the Git repository in Nyx Pipeline using its HTTPS URL and tag
   (or a pinned commit), then install the revision.
3. Add the `Astrometry.net` PF to a graph, bind one or more input images, select a backend
   and connect the solved images to downstream PFs (for example via File Glob).

The server installs the Python dependencies from `pyproject.toml` along with the
SDK. It uses `repository.json` to discover `pfs/astrometry.py`; the descriptor
is supplied dynamically through `--describe` rather than duplicated in JSON.

### Server sandbox and credentials

Nyx Pipeline 1.0.0 declares network access statically per PF. Because this PF
supports both backends, its descriptor contains `network: true`. On that server
version, `allow_network: true` must be authorized in the server configuration
for **both** modes; local mode itself performs no HTTP requests. Do not enable
network access globally unless allowed by the administrator. A future server
with per-run network permissions could distinguish the two modes.

Web mode reads the API key exclusively from the `ASTROMETRY_API_KEY`
environment variable. Local mode does not require a key. The key is neither
an input slot nor a PF parameter.

In Nyx Lab, add `ASTROMETRY_API_KEY` in **Configuration → Pipeline → Global
environment variables**, or in the workflow **Environment variables**. Persist
the global configuration or save and publish the workflow as appropriate.
Node-specific values override workflow values, which override global defaults.
No secret file, input slot, or server-side shell configuration is required.

The corresponding workflow-level graph fragment is:

```json
{
    "environment": {
        "ASTROMETRY_API_KEY": {"value": "your-nova-api-key"}
    }
}
```

Nyx Pipeline injects these bindings into the child process environment, including
when sandboxed. The PF reads the value via `context.environment.get('ASTROMETRY_API_KEY')`.
SDK 0.2.0 exposes a read-only snapshot of the effective process environment.
Values are masked in
the editor but are not encrypted by Nyx Pipeline 1.0.0: MQTT, SQLite, run
manifests and full workflow exports may contain the plaintext key. Protect the
broker and server storage and do not share unredacted exports.

For standalone execution only, export the variable in the shell as shown below.
Only send credentials and images to trusted endpoints. Prefer HTTPS (HTTP is
allowed for local services).

The local backend uses `/etc/astrometry.cfg` if the `index_directory` parameter
is empty and that configuration is visible. Otherwise it creates a private
configuration pointing to the chosen directory (default `/usr/share/astrometry`).
The directory must contain `index-*.fits` files at its root. Nyx bubblewrap
mounts `/usr` read-only but does not normally expose arbitrary host paths or
`/etc/astrometry.cfg`. A custom index directory must be visible to the solver;
setting this parameter does not grant filesystem access. The solver must be
installed on the actual worker host, not the client workstation.

## Inputs and outputs

| Slot | Direction | Type | Required |
| --- | --- | --- | --- |
| `images` | Input | Files (`.fits`, `.fit`, `.fts`) | Yes (minimum 1) |
| `images` | Output | Files (`.fits`, `.fit`, `.fts`) | Yes (minimum 1) |

A Nyx `files` slot represents an ordered collection of one or more files. A
single image is a collection with one member; no second slot or mode switch
is needed. File Glob outputs can be connected directly. The SDK 0.2.0 supports only `Files` slots; scalar `file` and `directory`
contracts are no longer supported. Inputs are resolved through `context.files()`.
Both local collections and trusted File Glob reference manifests are supported.
The output contains exactly one solved image per input, in the same order.
Images are stored directly in the SDK-assigned output directory, alongside
`manifest.json`. Original basenames are retained whenever possible; the SDK
resolves collisions (including case-insensitive collisions) with numeric suffixes
starting at `_2`. After every image succeeds, `context.publish()` writes the
ordered schema-version-1 manifest without copying the solved images again.

Each member must contain an ordinary two-dimensional image HDU. By default the
primary image is preferred, then a unique SCI extension, then the only suitable
image extension. If ambiguous, set `image_hdu` to its zero-based index. Cubes
and compressed image HDUs are not supported. Only the selected image is solved;
both backends receive an extracted float32 single-image FITS with non-finite
pixels replaced by the median of finite pixels. All-invalid and constant images
are rejected. This preprocessing never changes the original science pixels.
The local backend requests the WCS only (`--wcs`, `--new-fits none`, `--fits-image`).
The new primary WCS (including SIP when supplied) is merged into a copy of the
original FITS, updating only the selected image HDU. Other extensions are retained
unchanged. The updated HDU has `WCSNAME=Astrometry.net` and existing checksums
are refreshed. The PF validates the pixels
and the celestial WCS before publication. These checks do not constitute an
independent astrometric accuracy test.

## Parameters

| Parameter | Label | Default | Description |
| --- | --- | --- | --- |
| `in_place` | In-place processing | `false` | Replace input only in standalone mode; see below |
| `image_hdu` | Image HDU index | `-1` | Image HDU index; -1 selects automatically |
| `index_directory` | Local index directory | `""` | Optional local index directory |
| `backend` | Solver backend | `local` | `local` or `web` |
| `server_url` | Nova server URL | `https://nova.astrometry.net` | Base URL for the web backend |
| `scale_min` | Minimum pixel scale | `null` | Lower pixel scale bound, arcsec/pixel |
| `scale_max` | Maximum pixel scale | `null` | Upper pixel scale bound, arcsec/pixel |
| `center_ra` | Center RA | `null` | Approximate field center RA, degrees |
| `center_dec` | Center DEC | `null` | Approximate field center Dec, degrees |
| `center_ra_keyword` | Center RA keyword | `""` | Optional FITS keyword for approximate RA, degrees |
| `center_dec_keyword` | Center DEC keyword | `""` | Optional FITS keyword for approximate Dec, degrees |
| `radius` | Search radius | `5.0` | Search radius, degrees, when a center is supplied |
| `downsample` | Downsampling factor | `1` | Source extraction downsampling factor (1–16) |
| `timeout` | Timeout per image | `600` | Solver timeout per image in seconds (10–7200) |

Both scale bounds must be set together, with the lower bound strictly below the
upper bound. RA and Dec must also be set together. Leave hints unset for a blind
solve. No instrument-specific pointing keywords are hardcoded.

If both header keywords are configured, their numeric values in degrees override
fixed RA and Dec for each image, using the selected image HDU first and then the
primary HDU if the pair is not present. Both keywords must be present in the same
header. Missing or invalid values raise an explicit error rather than silently
performing a blind solve. Empty keywords preserve the fixed-coordinate or blind
search behavior. Sexagesimal strings are not interpreted; provide degrees.
For example, set `center_ra_keyword = SCIRA_D` and `center_dec_keyword = SCIDE_D`
if those are the pointing keywords in your files.
Downsampling is a source-extraction hint, not a resampling of the output.
The web timeout includes queue time; HTTP socket timeouts and the deadline are
checked separately, and slow individual transfers can exceed the nominal wall
clock deadline. A remote job may continue after a client timeout or cancellation.
The web upload uses `requests` multipart encoding and buffers the image in RAM.
The local solver CPU limit and subprocess timeout are set from the same parameter.
Adjust Nyx scheduling memory to the image and indexes used (default 2048 MiB).
Images are processed sequentially; memory need not scale
with the number of images. Overall runtime can scale with the number of images.
Progress is reported over the entire collection.

## Output mode

- `in_place = false` (default): publish the solved FITS collection to the SDK-assigned
  output directory; the inputs remain unchanged. The output must be a new directory.
  If any image fails, the new output directory is removed and no partial collection
  is published. The server independently validates and commits the staged output.
- `in_place = true`: standalone only. Bind both `inputs.images` and `outputs.images`
  to the same local collection directory (schema version 1). Each image is solved
  and validated in a private directory before being atomically replaced. Failed
  solving or validation leaves that image intact; successfully replaced earlier
  images are not rolled back if a later image fails. Reference collections and
  shared hard links are rejected in this mode. The replacement preserves the original HDUs and updates the selected WCS.

Nyx Pipeline 1.0.0 assigns a separate staging output to each task and treats
inputs as immutable, including when sandboxing is disabled. Managed runs reject
`in_place = true` before processing. Supporting true in-place updates in managed
runs would require a change to the server's artifact and execution contract.
There is no implicit fallback to copy mode.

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
No index catalogs are bundled with this PF. Prepare an ordered input collection
in the current directory:

```bash
mkdir -p input
cp /path/to/image.fits input/
cp examples/manifest.json input/manifest.json
```

The manifest is a JSON object such as:

```json
{
    "schema_version": 1,
    "files": ["image.fits"]
}
```

For multiple images, copy them into `input/` and list their relative paths in
`files`, in the desired order. Adapt `examples/local.json` to your actual pixel
scale (or omit both bounds for blind solving).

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

The local and web copy examples write a collection at `output/solved/` relative
to the invocation directory. Use a fresh output directory for each run. For
standalone replacement of the FITS files in `input/`, use:

```bash
./pfs/astrometry.py --workdir work/in-place --config examples/in_place.json
```

This intentionally modifies each original file after successful validation.
Use distinct paths for concurrent standalone runs. Nyx-managed runs already
provide private work directories and staging output paths. The PF emits SDK
progress events and returns a nonzero exit code when solving or validation fails.

## Tests

```bash
python -m pip install '.[test]'
python -m pytest -q
```

The tests exercise the SDK descriptor, parameter checking, the local command and
mocked Nova requests, singleton and multi-image collections, File Glob reference
collections, duplicate basenames, and failure handling. FITS/WCS tests use synthetic images; they do not prove that
a real star field is solved successfully. Neither a Nova API key nor local
astrometric index files are needed for these tests. A GitHub Actions workflow is
provided. If the SDK is not available on the configured package index, set the
repository variable `NYX_SDK_SOURCE` to an installable SDK 0.2.0 package URL
(or a `git+https` source URL including the SDK subdirectory and pinned revision).

## GitHub publishing

```bash
git init
git add .
git commit -m "Initial Astrometry.net processing function"
git branch -M main
git tag v1.6.1
git remote add origin https://github.com/YOUR-ACCOUNT/nyx-pf-astrometry.git
git push -u origin main
git push origin v1.6.1
```

## References

- [Nova API](https://astrometry.net/doc/net/api.html)
- [Astrometry.net command-line solver and indexes](https://astrometry.net/doc/readme.html)
- [Astropy WCS](https://docs.astropy.org/en/stable/wcs/)

## License

MIT (see `LICENSE`). Astrometry.net and the Python dependencies are separately
licensed; this repository does not redistribute the solver or index catalogs.
