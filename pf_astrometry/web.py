# -*- coding: utf-8 -*-
########################################################################################################################

import json
import pathlib
import typing
import time
import urllib.parse

import requests

########################################################################################################################

import nyx_pipeline_pf as pf

########################################################################################################################

def solve(source: pathlib.Path, result: pathlib.Path, api_key: str,
          parameters: dict, context: pf.Context,
          progress: typing.Callable[[float, str], None] | None = None) -> None:
    """Submit a FITS image to a Nova-compatible API and retrieve its solved FITS.

    Parameters
    ----------
    source, result : pathlib.Path
        Input image and private destination for the solved FITS image.
    api_key : str
        API credential; never logged or serialized in task parameters.
    parameters : dict
        Effective solving hints, service URL and timeout.
    context : pf.Context
        Task logger and progress reporting.
    progress : callable or None
        Optional per-image progress callback. Defaults to context.progress.

    Raises
    ------
    RuntimeError
        If the service rejects the request, fails to solve, or times out.
    """

    if progress is None:
        progress = context.progress

    ####################################################################################################################
    # PREPARE THE REQUEST                                                                                              #
    ####################################################################################################################

    server = parameters['server_url'].strip().rstrip('/')

    if server.endswith('/api'):
        server = server[:-4]

    address = urllib.parse.urlsplit(server)

    if address.scheme not in ('http', 'https') or not address.hostname or address.username is not None or \
       address.query or address.fragment:
        raise ValueError('Invalid Nova server URL')

    if address.scheme == 'http':
        context.logger.warning('Nova connection uses unencrypted HTTP')

    deadline = time.monotonic() + parameters['timeout']

    settings = dict(
        publicly_visible = 'n',
        allow_commercial_use = 'n',
        allow_modifications = 'n',
        downsample_factor = parameters['downsample']
    )

    if parameters['scale_min'] is not None:

        settings.update(
            scale_units = 'arcsecperpix',
            scale_type = 'ul',
            scale_lower = parameters['scale_min'],
            scale_upper = parameters['scale_max']
        )

    if parameters['center_ra'] is not None:

        settings.update(
            center_ra = parameters['center_ra'] % 360.0,
            center_dec = parameters['center_dec'],
            radius = parameters['radius']
        )

    with requests.Session() as session:

        ################################################################################################################
        # AUTHENTICATE AND UPLOAD                                                                                      #
        ################################################################################################################

        login = _json(session, 'POST', server + '/api/login', deadline,
                      data = {'request-json': json.dumps({'apikey': api_key})})

        if login.get('status') != 'success' or not login.get('session'):
            raise RuntimeError('Nova authentication failed')

        settings['session'] = login['session']

        progress(15.0, 'Uploading image to Nova')

        with source.open('rb') as stream:

            submission = _json(session, 'POST', server + '/api/upload', deadline,
                               data = {'request-json': json.dumps(settings)},
                               files = {'file': ('image.fits', stream, 'application/fits')})

        if submission.get('status') != 'success' or type(submission.get('subid')) is not int:
            raise RuntimeError('Nova image submission failed')

        subid = submission['subid']

        progress(30.0, f'Waiting for Nova submission {subid}')

        ################################################################################################################
        # WAIT FOR THE SOLUTION                                                                                        #
        ################################################################################################################

        job = _wait(session, server, subid, deadline)

        progress(75.0, f'Nova job {job} solved; downloading FITS')

        ################################################################################################################
        # DOWNLOAD THE SOLVED IMAGE                                                                                    #
        ################################################################################################################

        with _request(session, 'GET', f'{server}/new_fits_file/{job}', deadline, stream = True) as response:

            with result.open('wb') as stream:

                for chunk in response.iter_content(chunk_size = 1024 * 1024):

                    _remaining(deadline)

                    if chunk:
                        stream.write(chunk)

########################################################################################################################

def _remaining(deadline: float) -> float:
    """Return the positive number of seconds left before the solve deadline."""

    remaining = deadline - time.monotonic()

    if remaining <= 0.0:
        raise RuntimeError('Nova astrometry timed out')

    return remaining

########################################################################################################################

def _request(session: requests.Session, method: str, url: str, deadline: float, **kwargs) -> requests.Response:
    """Perform one bounded HTTP request without following redirects.

    Parameters
    ----------
    session : requests.Session
        Shared HTTP session.
    method, url : str
        HTTP method and API endpoint.
    deadline : float
        Monotonic solve deadline.
    **kwargs
        Additional requests arguments, such as JSON form data or streaming.

    Returns
    -------
    requests.Response
        Successful response; the caller must close it.
    """

    try:

        response = session.request(method, url, timeout = min(60.0, _remaining(deadline)),
                                   allow_redirects = False, **kwargs)

    except requests.RequestException:

        raise RuntimeError('Nova HTTP request failed') from None

    if not 200 <= response.status_code < 300:

        status = response.status_code
        response.close()

        raise RuntimeError(f'Nova HTTP request failed (status {status})')

    return response

########################################################################################################################

def _json(session: requests.Session, method: str, url: str, deadline: float, **kwargs) -> dict:
    """Read an API JSON object without exposing credentials or response bodies."""

    with _request(session, method, url, deadline, **kwargs) as response:

        try:

            payload = response.json()

        except ValueError:

            raise RuntimeError('Nova returned invalid JSON') from None

    if not isinstance(payload, dict):
        raise RuntimeError('Nova returned an invalid response')

    return payload

########################################################################################################################

def _wait(session: requests.Session, server: str, subid: int, deadline: float) -> int:
    """Poll a submission and its jobs until one succeeds or all jobs fail.

    Parameters
    ----------
    session : requests.Session
        Shared HTTP session.
    server : str
        Base URL of the Nova instance.
    subid : int
        Submission identifier returned by the upload endpoint.
    deadline : float
        Monotonic deadline including queue time.

    Returns
    -------
    int
        Identifier of the successful job.
    """

    while True:

        submission = _json(session, 'GET', f'{server}/api/submissions/{subid}', deadline)

        if submission.get('status') in ('error', 'failure'):
            raise RuntimeError('Nova submission failed')

        jobs = [job for job in submission.get('jobs', []) if type(job) is int]
        failures = 0

        for job in jobs:

            status = _json(session, 'GET', f'{server}/api/jobs/{job}', deadline).get('status')

            if status == 'success':
                return job

            if status in ('failure', 'error'):
                failures += 1

        if submission.get('processing_finished') and failures == len(jobs):
            raise RuntimeError('Nova could not solve the field')

        time.sleep(min(5.0, _remaining(deadline)))

########################################################################################################################
