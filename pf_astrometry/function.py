# -*- coding: utf-8 -*-
########################################################################################################################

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
    """Solve a two-dimensional FITS image with Astrometry.net."""

    DESCRIPTOR = pf.Descriptor(
        id = 'astrometry',
        name = 'Astrometry.net',
        version = '1.1.0',
        category = 'Astrometry',
        description = 'Determine the celestial WCS of a FITS image using Astrometry.net.',
        keywords = ['astrometry', 'plate solving', 'FITS', 'WCS'],
        documentation = 'https://astrometry.net/doc/',
        network = True,
        resources = pf.Resources(threads = 1, mem_mb = 2048),
        inputs = {
            'image': pf.Slot(
                type = 'file',
                label = 'Input image',
                description = 'Two-dimensional FITS image in the primary HDU.',
                extensions = ['.fits', '.fit', '.fts']
            )
        },
        outputs = {
            'image': pf.Slot(
                type = 'file',
                label = 'Solved image',
                description = 'FITS image with a validated celestial WCS.',
                extensions = ['.fits', '.fit', '.fts']
            )
        },
        parameters = {
            'in_place': pf.Parameter(
                type = 'bool',
                label = 'In place',
                description = 'Replace the original FITS after validation (standalone only).',
                default = False
            ),
            'index_directory': pf.Parameter(
                type = 'string',
                label = 'Index directory',
                description = 'Local index directory; leave empty to use the system configuration.',
                default = ''
            ),
            'backend': pf.Parameter(
                type = 'enum',
                label = 'Backend',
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
                description = 'Leave unset for a blind search.',
                required = False,
                min = 0.000001
            ),
            'scale_max': pf.Parameter(
                type = 'float',
                label = 'Maximum pixel scale',
                unit = 'arcsec/pixel',
                required = False,
                min = 0.000001
            ),
            'center_ra': pf.Parameter(
                type = 'float',
                label = 'Approximate right ascension',
                unit = 'deg',
                required = False,
                min = 0.0,
                max = 360.0
            ),
            'center_dec': pf.Parameter(
                type = 'float',
                label = 'Approximate declination',
                unit = 'deg',
                required = False,
                min = -90.0,
                max = 90.0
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
                label = 'Timeout',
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
        """Resolve input and parameters, solve the image and publish the result.

        Parameters
        ----------
        context : pf.Context
            Validated task configuration, paths, environment, logger and progress reporting.

        Raises
        ------
        ValueError
            If the parameters or input image are inconsistent.
        RuntimeError
            If solving fails or the resulting WCS is invalid.
        """

        ################################################################################################################
        # VALIDATE INPUT AND PARAMETERS                                                                                #
        ################################################################################################################

        source = context.inputs['image'].resolve()
        output = context.outputs['image'].resolve()
        parameters = context.parameters

        if parameters['in_place']:

            if context.config.get('run_id') is not None or context.config.get('task_id') is not None:
                raise ValueError('In-place astrometry is not supported in managed Nyx runs: inputs are immutable')

            if source != output:
                raise ValueError('In-place astrometry requires the input and output to be the same file')

        else:

            if source == output or (output.exists() and source.samefile(output)):
                raise ValueError('Copy mode requires different input and output files')

        _check_parameters(parameters)
        fits.check_image(source)

        context.progress(5.0, 'Input validated')

        ################################################################################################################
        # SOLVE IN A PRIVATE DIRECTORY                                                                                 #
        ################################################################################################################

        with tempfile.TemporaryDirectory(prefix = 'astrometry-', dir = context.workdir.resolve()) as directory:

            workdir = pathlib.Path(directory)
            result = workdir / 'solved.fits'

            if parameters['backend'] == 'local':

                local.solve(source, result, workdir, parameters, context)

            else:

                api_key = context.environment.get('ASTROMETRY_API_KEY', '').strip()

                if not api_key:
                    raise ValueError('Missing ASTROMETRY_API_KEY environment variable')

                web.solve(source, result, api_key, parameters, context)

            ############################################################################################################
            # VALIDATE AND PUBLISH THE SOLVED IMAGE                                                                    #
            ############################################################################################################

            context.progress(90.0, 'Validating celestial WCS and image pixels')

            fits.check_solution(source, result)

            with tempfile.NamedTemporaryFile(dir = output.parent, suffix = '.fits', delete = False) as stream:

                temporary = pathlib.Path(stream.name)

            try:

                shutil.copyfile(result, temporary)
                shutil.copymode(source, temporary)

                os.replace(temporary, output)

            finally:

                temporary.unlink(missing_ok = True)

        context.progress(100.0, 'Solved FITS image written')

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

    if (lower is None) != (upper is None):
        raise ValueError('Provide both scale_min and scale_max, or neither')

    if lower is not None and lower >= upper:
        raise ValueError('scale_min must be smaller than scale_max')

    if (ra is None) != (dec is None):
        raise ValueError('Provide both center_ra and center_dec, or neither')

########################################################################################################################

def main() -> int:
    """Run the standard Nyx PF command line and return its exit status."""

    return Astrometry().main()

########################################################################################################################
