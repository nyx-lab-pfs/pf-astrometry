# -*- coding: utf-8 -*-
########################################################################################################################

import json
import pathlib
import subprocess
import sys
import time
import unittest.mock as mock

import pytest

########################################################################################################################

import pf_astrometry.function as function
import pf_astrometry.local as local
import pf_astrometry.web as web
import pf_astrometry.fits as fits

########################################################################################################################

def test_descriptor():
    """Check the actual SDK CLI descriptor and repository entry."""

    root = pathlib.Path(__file__).resolve().parents[1]
    result = subprocess.check_output([sys.executable, str(root / 'pfs/astrometry.py'), '--describe'])
    descriptor = json.loads(result)
    manifest = json.loads((root / 'repository.json').read_text())

    assert descriptor['id'] == manifest['processing_functions'][0]['id']
    assert descriptor['parameters']['backend']['choices'] == ['local', 'web']
    assert descriptor['outputs']['image']['extensions'] == ['.fits']
    assert descriptor['network'] is True

########################################################################################################################

@pytest.mark.parametrize('values', [
    {'scale_min': 1.0},
    {'scale_min': 2.0, 'scale_max': 1.0},
    {'center_dec': 12.0}
])
def test_invalid_hints(values):
    """Reject partially specified and reversed hints."""

    parameters = function.Astrometry.DESCRIPTOR.effective_parameters(values)

    with pytest.raises(ValueError):
        function._check_parameters(parameters)

########################################################################################################################

def test_blind_hints():
    """Allow a fully blind search with default parameters."""

    function._check_parameters(function.Astrometry.DESCRIPTOR.effective_parameters({}))

########################################################################################################################

def test_local_command(tmp_path, monkeypatch):
    """Verify native command construction and mandatory success marker."""

    source = tmp_path / 'source.fits'
    result = tmp_path / 'solved.fits'
    indexes = tmp_path / 'indexes'
    indexes.mkdir()
    (indexes / 'index-4200.fits').touch()
    source.write_bytes(b'input')

    parameters = function.Astrometry.DESCRIPTOR.effective_parameters({
        'scale_min': 1.0, 'scale_max': 2.0, 'center_ra': 10.0, 'center_dec': -20.0
    })

    monkeypatch.setattr(local.shutil, 'which', lambda name: '/usr/bin/solve-field')

    with mock.patch.object(local.subprocess, 'run') as run:

        with pytest.raises(RuntimeError, match = 'did not solve'):
            local.solve(source, result, tmp_path, indexes, parameters, mock.Mock())

        command = run.call_args.args[0]

        assert command[command.index('--scale-low') + 1] == '1.0'
        assert command[command.index('--dec') + 1] == '-20.0'
        assert '--no-verify' in command
        assert run.call_args.kwargs['timeout'] == 600

        (tmp_path / 'solved.flag').write_bytes(b'\x01')
        result.touch()

        local.solve(source, result, tmp_path, indexes, parameters, mock.Mock())

########################################################################################################################

def test_web_polling(monkeypatch):
    """Poll a queued submission until a job succeeds."""

    payloads = [
        {'jobs': [None], 'processing_finished': None},
        {'jobs': [42], 'processing_finished': 'done'},
        {'status': 'success'}
    ]

    monkeypatch.setattr(web.time, 'sleep', lambda seconds: None)

    with mock.patch.object(web, '_json', side_effect = payloads):

        assert web._wait(mock.Mock(), 'https://nova.example', 5, time.monotonic() + 10) == 42

########################################################################################################################

def test_web_failure():
    """Reject a completed submission with no successful job."""

    with mock.patch.object(web, '_json', side_effect = [
        {'jobs': [42], 'processing_finished': 'done'}, {'status': 'failure'}
    ]):

        with pytest.raises(RuntimeError, match = 'could not solve'):
            web._wait(mock.Mock(), 'https://nova.example', 5, time.monotonic() + 10)

########################################################################################################################

def test_web_upload(tmp_path):
    """Check privacy defaults, authentication and streamed result download."""

    source = tmp_path / 'input.fits'
    result = tmp_path / 'solved.fits'
    source.write_bytes(b'input')
    parameters = function.Astrometry.DESCRIPTOR.effective_parameters({'backend': 'web'})

    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.iter_content.return_value = [b'FITS', b' data']

    with mock.patch.object(web, '_json', side_effect = [
        {'status': 'success', 'session': 'session'}, {'status': 'success', 'subid': 8}
    ]) as api, mock.patch.object(web, '_wait', return_value = 42), \
         mock.patch.object(web, '_request', return_value = response) as download:

        web.solve(source, result, 'key', parameters, mock.Mock())

        settings = json.loads(api.call_args_list[1].kwargs['data']['request-json'])

        assert settings['publicly_visible'] == 'n'
        assert settings['allow_commercial_use'] == 'n'
        assert settings['session'] == 'session'
        assert download.call_args.args[2].endswith('/new_fits_file/42')
        assert result.read_bytes() == b'FITS data'

########################################################################################################################

def test_fits_validation(tmp_path):
    """Accept unchanged pixels with celestial WCS and reject corrupted output."""

    afits = pytest.importorskip('astropy.io.fits')
    awcs = pytest.importorskip('astropy.wcs')
    np = pytest.importorskip('numpy')

    source = tmp_path / 'input.fits'
    result = tmp_path / 'solved.fits'
    data = np.arange(100, dtype = np.int16).reshape(10, 10)

    transform = awcs.WCS(naxis = 2)
    transform.wcs.crpix = [5.0, 5.0]
    transform.wcs.crval = [30.0, 10.0]
    transform.wcs.cdelt = [-0.001, 0.001]
    transform.wcs.ctype = ['RA---TAN', 'DEC--TAN']

    afits.writeto(source, data)
    afits.writeto(result, data, transform.to_header())

    fits.check_image(source)
    fits.check_solution(source, result)

    afits.writeto(result, data + 1, transform.to_header(), overwrite = True)

    with pytest.raises(RuntimeError, match = 'preserve'):
        fits.check_solution(source, result)

    afits.writeto(result, data, overwrite = True)

    with pytest.raises(RuntimeError, match = 'celestial WCS'):
        fits.check_solution(source, result)

########################################################################################################################
