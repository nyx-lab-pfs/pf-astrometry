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
        version = '1.0.0',
        category = 'Astrometry',
        description = 'Determine the celestial WCS of a FITS image using Astrometry.net.',
        keywords = ['astrometry', 'plate solving', 'FITS', 'WCS'],
        documentation = 'https://astrometry.net/doc/',
        network = True,
        resources = pf.Resources(threads = 1, mem_mb = 2048),
        inputs = {
            'image': pf.Slot(
                label = 'Input image',
                description = 'Two-dimensional FITS image in the primary HDU.',
                extensions = ['.fits', '.fit', '.fts']
            ),
            'api_key_file': pf.Slot(
                label = 'API key file',
                description = 'Optional protected text file containing the Nova API key (web mode only).',
                extensions = ['.txt'],
                required = False
            ),
            'index_directory': pf.Slot(
                type = 'directory',
                label = 'Index directory',
                description = 'Optional directory of Astrometry.net index FITS files (local mode only).',
                required = False
            )
        },
        outputs = {
            'image': pf.Slot(
                label = 'Solved image',
                description = 'FITS image with a validated celestial WCS.',
                extensions = ['.fits']
            )
        },
        parameters = {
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
            Validated task configuration, paths, logger and progress reporting.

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

        if source == output:
            raise ValueError('Input and output paths must be different')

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

                local.solve(source, result, workdir, context.inputs['index_directory'], parameters, context)

            else:

                key_file = context.inputs['api_key_file']
                if key_file is not None:

                    api_key = key_file.read_text(encoding = 'utf-8').strip()

                else:

                    api_key = os.getenv('ASTROMETRY_API_KEY', '').strip()

                if not api_key:
                    raise ValueError('Missing Nova API key: bind api_key_file or set ASTROMETRY_API_KEY')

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
