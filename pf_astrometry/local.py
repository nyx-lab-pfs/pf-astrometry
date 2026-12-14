# -*- coding: utf-8 -*-
########################################################################################################################

import pathlib
import typing
import shutil
import subprocess

########################################################################################################################

import nyx_pipeline_pf as pf

########################################################################################################################

def solve(source: pathlib.Path, result: pathlib.Path, workdir: pathlib.Path,
          parameters: dict, context: pf.Context,
          progress: typing.Callable[[float, str], None] | None = None) -> None:
    """Run the local Astrometry.net executable against installed indexes.

    Parameters
    ----------
    source, result : pathlib.Path
        Input image and private destination for the solved FITS image.
    workdir : pathlib.Path
        Private directory for intermediate files and solver configuration.
    parameters : dict
        Effective solving hints and timeout.
    context : pf.Context
        Task logger and progress reporting.
    progress : callable or None
        Optional per-image progress callback. Defaults to context.progress.

    Raises
    ------
    RuntimeError
        If the executable, indexes or successful solution are unavailable.
    """

    if progress is None:
        progress = context.progress

    ####################################################################################################################
    # PREPARE THE SOLVER                                                                                               #
    ####################################################################################################################

    executable = shutil.which('solve-field')

    if executable is None:
        raise RuntimeError('solve-field is not installed or not available in PATH')

    index_directory = parameters['index_directory'].strip()
    config = pathlib.Path('/etc/astrometry.cfg')

    if index_directory or not config.is_file():

        indexes = pathlib.Path(index_directory or '/usr/share/astrometry').resolve()

        if not indexes.is_dir() or not any(indexes.glob('index-*.fits')):
            raise RuntimeError('No Astrometry.net indexes found; install indexes or set index_directory')

        if any(character in str(indexes) for character in ('\n', '\r')):
            raise ValueError('Invalid index directory name')

        config = workdir / 'astrometry.cfg'
        config.write_text(f'add_path {indexes}\nautoindex\ncpulimit {parameters["timeout"]}\n', encoding = 'utf-8')

    image = workdir / 'image.fits'
    marker = workdir / 'solved.flag'

    shutil.copyfile(source, image)

    ####################################################################################################################
    # BUILD COMMAND                                                                                                    #
    ####################################################################################################################

    command = [
        executable,
        '--config', str(config),
        '--dir', str(workdir),
        '--out', 'field',
        '--no-plots',
        '--no-verify',
        '--overwrite',
        '--new-fits', str(result),
        '--solved', str(marker),
        '--cpulimit', str(parameters['timeout']),
        '--downsample', str(parameters['downsample'])
    ]

    if parameters['scale_min'] is not None:

        command.extend([
            '--scale-units', 'arcsecperpix',
            '--scale-low', str(parameters['scale_min']),
            '--scale-high', str(parameters['scale_max'])
        ])

    if parameters['center_ra'] is not None:

        command.extend([
            '--ra', str(parameters['center_ra'] % 360.0),
            '--dec', str(parameters['center_dec']),
            '--radius', str(parameters['radius'])
        ])

    command.append(str(image))

    ####################################################################################################################
    # EXECUTE AND CHECK SUCCESS                                                                                        #
    ####################################################################################################################

    progress(15.0, 'Running local solve-field')

    # The parent solver writes detailed diagnostics to its stdout/stderr (captured by Nyx).

    try:

        subprocess.run(command, cwd = workdir, timeout = parameters['timeout'], check = True)

    except subprocess.TimeoutExpired:

        raise RuntimeError('Local astrometry timed out') from None

    except subprocess.CalledProcessError as error:

        raise RuntimeError(f'solve-field exited with status {error.returncode}') from None

    if not marker.is_file() or marker.read_bytes() != b'\x01' or not result.is_file():
        raise RuntimeError('Astrometry.net did not solve the field')

    progress(85.0, 'Local solution found')

########################################################################################################################
