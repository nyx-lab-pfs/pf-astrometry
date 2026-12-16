# -*- coding: utf-8 -*-
########################################################################################################################

import json
import os
import pathlib
import shutil
import tempfile

########################################################################################################################

import nyx_pipeline_pf as pf

import pf_astrometry.local as local
import pf_astrometry.web as web
import pf_astrometry.fits as fits

########################################################################################################################

class Astrometry(pf.ProcessingFunction):
    """Solve an ordered list of two-dimensional FITS images with Astrometry.net."""

    DESCRIPTOR = pf.Descriptor(
        id = 'astrometry',
        name = 'Astrometry.net',
        version = '1.5.2',
        category = 'Astrometry',
        description = 'Determine the celestial WCS of one or more FITS images using Astrometry.net.',
        keywords = ['astrometry', 'plate solving', 'FITS', 'WCS'],
        documentation = 'https://astrometry.net/doc/',
        network = True,
        resources = pf.Resources(threads = 1, mem_mb = 2048),
        inputs = {
            'images': pf.Slot(
                type = 'files',
                label = 'Input images',
                description = 'One or more FITS files containing a two-dimensional image.',
                min_items = 1,
                extensions = ['.fits', '.fit', '.fts']
            )
        },
        outputs = {
            'images': pf.Slot(
                type = 'files',
                label = 'Solved images',
                description = 'Solved FITS images in the original order.',
                min_items = 1,
                extensions = ['.fits', '.fit', '.fts']
            )
        },
        parameters = {
            'in_place': pf.Parameter(
                type = 'bool',
                label = 'In-place processing',
                description = 'Replace each original FITS after validation (standalone only).',
                default = False
            ),
            'image_hdu': pf.Parameter(
                type = 'int',
                label = 'Image HDU index',
                description = 'Image HDU index; -1 selects automatically.',
                default = -1,
                min = -1,
                step = 1
            ),
            'index_directory': pf.Parameter(
                type = 'string',
                label = 'Local index directory',
                description = 'Local index directory; leave empty to use the system configuration.',
                default = ''
            ),
            'backend': pf.Parameter(
                type = 'enum',
                label = 'Solver backend',
                choices = ['local', 'web'],
                default = 'local'
            ),
            'server_url': pf.Parameter(
                type = 'string',
                label = 'Nova server URL',
                description = 'Web service URL; a self-hosted Nova instance is also supported.',
                default = 'https://nova.astrometry.net'
            ),
            'scale_min': pf.Parameter(
                type = 'float',
                label = 'Minimum pixel scale',
                unit = 'arcsec/pixel',
                description = 'Lower pixel scale bound; leave both bounds empty for a blind scale search.',
                default = None,
                required = False,
                min = 0.000001
            ),
            'scale_max': pf.Parameter(
                type = 'float',
                label = 'Maximum pixel scale',
                unit = 'arcsec/pixel',
                description = 'Upper pixel scale bound; leave both bounds empty for a blind scale search.',
                default = None,
                required = False,
                min = 0.000001
            ),
            'center_ra': pf.Parameter(
                type = 'float',
                label = 'Center RA',
                unit = 'deg',
                required = False,
                min = 0.0,
                max = 360.0
            ),
            'center_dec': pf.Parameter(
                type = 'float',
                label = 'Center DEC',
                unit = 'deg',
                required = False,
                min = -90.0,
                max = 90.0
            ),
            'center_ra_keyword': pf.Parameter(
                type = 'string',
                label = 'Center RA keyword',
                description = 'Optional FITS keyword containing approximate RA in degrees.',
                default = '',
                required = False
            ),
            'center_dec_keyword': pf.Parameter(
                type = 'string',
                label = 'Center DEC keyword',
                description = 'Optional FITS keyword containing approximate Dec in degrees.',
                default = '',
                required = False
            ),
            'radius': pf.Parameter(
                type = 'float',
                label = 'Search radius',
                unit = 'deg',
                default = 5.0,
                min = 0.000001,
                max = 180.0
            ),
            'downsample': pf.Parameter(
                type = 'int',
                label = 'Downsampling factor',
                default = 1,
                min = 1,
                max = 16,
                step = 1
            ),
            'timeout': pf.Parameter(
                type = 'int',
                label = 'Timeout per image',
                unit = 's',
                default = 600,
                min = 10,
                max = 7200,
                step = 1
            )
        }
    )

    ####################################################################################################################

    def process(self, context: pf.Context) -> None:
        """Solve all input images in order and publish the resulting collection.

        Copy mode publishes the collection only after all images are solved.
        Standalone in-place mode replaces each image after its own validation.
        """

        ################################################################################################################
        # VALIDATE INPUT AND PARAMETERS                                                                                #
        ################################################################################################################

        source = context.inputs['images'].resolve()
        output = context.outputs['images'].resolve()
        parameters = context.parameters
        images = [path.resolve() for path in context.collection('images')]

        _check_parameters(parameters)

        if parameters['in_place']:

            if context.config.get('run_id') is not None or context.config.get('task_id') is not None:
                raise ValueError('In-place astrometry is not supported in managed Nyx runs: inputs are immutable')

            if source != output:
                raise ValueError('In-place astrometry requires the same input and output collection')

            if any(not path.is_relative_to(source) for path in images):
                raise ValueError('In-place astrometry requires collection-owned files')

            if json.loads((source / 'manifest.json').read_text(encoding = 'utf-8'))['schema_version'] != 1:
                raise ValueError('In-place astrometry requires a local collection manifest')

            identities = [(stat.st_dev, stat.st_ino) for stat in (path.stat() for path in images)]

            if len(set(identities)) != len(images) or any(path.stat().st_nlink != 1 for path in images):
                raise ValueError('In-place astrometry does not support shared hard links')

        else:

            if output.exists() or output.is_relative_to(source):
                raise ValueError('Copy mode requires a new output directory outside the input collection')

        api_key = ''

        if parameters['backend'] == 'web':

            api_key = context.environment.get('ASTROMETRY_API_KEY', '').strip()

            if not api_key:
                raise ValueError('Missing ASTROMETRY_API_KEY environment variable')

        ################################################################################################################
        # SOLVE THE COLLECTION                                                                                         #
        ################################################################################################################

        count = len(images)

        context.progress(0.0, f'Solving {count} FITS image(s)')

        if parameters['in_place']:

            for index, image in enumerate(images):

                _solve_image(image, image, api_key, context, index, count)

        else:

            with tempfile.TemporaryDirectory(prefix = '.astrometry-', dir = output.parent) as directory:

                staging = pathlib.Path(directory) / 'collection'
                payload = staging / 'files'
                payload.mkdir(parents = True)

                products = []
                reserved = {image.name for image in images}
                used = set()

                for index, image in enumerate(images):

                    name = image.name
                    suffix = 1

                    if name in used:

                        name = f'{image.stem}_{suffix}{image.suffix}'

                        while name in reserved or name in used:

                            suffix += 1
                            name = f'{image.stem}_{suffix}{image.suffix}'

                    used.add(name)

                    destination = payload / name

                    _solve_image(image, destination, api_key, context, index, count)

                    products.append(destination.relative_to(staging).as_posix())

                (staging / 'manifest.json').write_text(
                    json.dumps(dict(schema_version = 1, files = products), indent = 4) + '\n',
                    encoding = 'utf-8'
                )

                os.replace(staging, output)

        context.progress(100.0, f'{count} solved FITS image(s) written')

########################################################################################################################

def _solve_image(source: pathlib.Path, output: pathlib.Path, api_key: str,
                 context: pf.Context, index: int, count: int) -> None:
    """Solve and validate one FITS image, then atomically publish it."""

    parameters = dict(context.parameters)

    def progress(percent: float, message: str = '') -> None:
        """Map per-image solver progress onto collection progress."""

        context.progress((index * 100.0 + percent) / count, f'[{index + 1}/{count}] {source.name}: {message}')

    ####################################################################################################################
    # VALIDATE AND SOLVE                                                                                               #
    ####################################################################################################################

    with tempfile.TemporaryDirectory(prefix = 'astrometry-', dir = context.workdir.resolve()) as directory:

        workdir = pathlib.Path(directory)
        result = workdir / ('solution.wcs' if parameters['backend'] == 'local' else 'solved.fits')
        image, hdu = fits.prepare_image(source, workdir, parameters['image_hdu'])

        progress(5.0, f'Input validated (HDU {hdu})')

        ra_keyword = (parameters['center_ra_keyword'] or '').strip()
        dec_keyword = (parameters['center_dec_keyword'] or '').strip()

        if ra_keyword and dec_keyword:

            parameters['center_ra'], parameters['center_dec'] = fits.read_position(
                source, hdu, ra_keyword, dec_keyword
            )

        if parameters['center_ra'] is not None:

            context.logger.info(f'{source.name}: search center RA={parameters["center_ra"]:.8f} deg, '
                                f'Dec={parameters["center_dec"]:.8f} deg, radius={parameters["radius"]} deg')

        if parameters['backend'] == 'local':

            local.solve(image, result, workdir, parameters, context, progress)

        else:

            web.solve(image, result, api_key, parameters, context, progress)

        ################################################################################################################
        # VALIDATE AND PUBLISH THE SOLVED IMAGE                                                                         #
        ################################################################################################################

        progress(90.0, 'Validating celestial WCS and image pixels')

        if parameters['backend'] == 'web':

            fits.check_solution(image, result)

        with tempfile.NamedTemporaryFile(dir = output.parent, suffix = '.fits', delete = False) as stream:

            temporary = pathlib.Path(stream.name)

        try:

            fits.merge_solution(source, result, temporary, hdu)
            fits.check_solution(source, temporary, hdu, hdu)
            shutil.copymode(source, temporary)

            os.replace(temporary, output)

        finally:

            temporary.unlink(missing_ok = True)

    progress(99.0, 'Image solved')

########################################################################################################################

def _check_parameters(parameters: dict) -> None:
    """Check paired hints and their ordering after SDK type validation.

    Parameters
    ----------
    parameters : dict
        Effective, SDK-validated parameter values.

    Raises
    ------
    ValueError
        If only half of a hint is provided or the scale range is invalid.
    """

    lower = parameters['scale_min']
    upper = parameters['scale_max']
    ra = parameters['center_ra']
    dec = parameters['center_dec']
    ra_keyword = (parameters['center_ra_keyword'] or '').strip()
    dec_keyword = (parameters['center_dec_keyword'] or '').strip()

    if (lower is None) != (upper is None):
        raise ValueError('Provide both scale_min and scale_max, or neither')

    if lower is not None and lower >= upper:
        raise ValueError('scale_min must be smaller than scale_max')

    if bool(ra_keyword) != bool(dec_keyword):
        raise ValueError('Provide both center_ra_keyword and center_dec_keyword, or neither')

    if not ra_keyword and (ra is None) != (dec is None):
        raise ValueError('Provide both center_ra and center_dec, or neither')

########################################################################################################################

def main() -> int:
    """Run the standard Nyx PF command line and return its exit status."""

    return Astrometry().main()

########################################################################################################################
