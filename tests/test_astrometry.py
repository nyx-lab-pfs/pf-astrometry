# -*- coding: utf-8 -*-
########################################################################################################################

import json
import logging
import pathlib
import shutil
import subprocess
import sys
import time
import unittest.mock as mock

import pytest

########################################################################################################################

import nyx_pipeline_pf as pf

import pf_astrometry.function as function
import pf_astrometry.local as local
import pf_astrometry.web as web
import pf_astrometry.fits as fits

########################################################################################################################

def _collection(directory, names, references = False):
    """Create a local collection or a trusted reference manifest for tests."""

    directory.mkdir(parents = True)

    for name in names:

        path = directory / name
        path.parent.mkdir(parents = True, exist_ok = True)
        path.write_bytes(b'original')

    (directory / 'manifest.json').write_text(json.dumps({
        'schema_version': 2 if references else 1,
        'files': names
    }))

########################################################################################################################

def _products(directory):
    """Resolve output members in manifest order."""

    return [directory / name for name in json.loads((directory / 'manifest.json').read_text())['files']]

########################################################################################################################

def test_descriptor():
    """Check the actual SDK CLI descriptor and repository entry."""

    root = pathlib.Path(__file__).resolve().parents[1]
    result = subprocess.check_output([sys.executable, str(root / 'pfs/astrometry.py'), '--describe'])
    descriptor = json.loads(result)
    manifest = json.loads((root / 'repository.json').read_text())

    assert descriptor['id'] == manifest['processing_functions'][0]['id']
    assert descriptor['parameters']['backend']['choices'] == ['local', 'web']
    assert descriptor['outputs']['images']['extensions'] == ['.fits', '.fit', '.fts']
    assert descriptor['inputs']['images']['type'] == 'files'
    assert descriptor['outputs']['images']['type'] == 'files'
    assert descriptor['parameters']['in_place']['default'] is False
    assert descriptor['parameters']['index_directory']['type'] == 'string'
    assert 'use_header_position' not in descriptor['parameters']

    for name in ('scale_min', 'scale_max'):

        assert descriptor['parameters'][name]['type'] == 'float'
        assert descriptor['parameters'][name]['required'] is False
        assert descriptor['parameters'][name].get('default') is None

    for name in ('center_ra_keyword', 'center_dec_keyword'):

        assert descriptor['parameters'][name]['type'] == 'string'
        assert descriptor['parameters'][name]['required'] is False
        assert descriptor['parameters'][name]['default'] == ''
    assert descriptor['network'] is True
    assert set(descriptor['inputs']) == {'images'}

########################################################################################################################

@pytest.mark.parametrize('values', [
    {'scale_min': 1.0},
    {'scale_min': 2.0, 'scale_max': 1.0},
    {'center_dec': 12.0},
    {'center_ra_keyword': 'RA'},
    {'center_dec_keyword': 'DEC'}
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
        'scale_min': 1.0, 'scale_max': 2.0, 'center_ra': 10.0, 'center_dec': -20.0,
        'index_directory': str(indexes)
    })

    monkeypatch.setattr(local.shutil, 'which', lambda name: '/usr/bin/solve-field')

    with mock.patch.object(local.subprocess, 'run') as run:

        with pytest.raises(RuntimeError, match = 'did not solve'):
            local.solve(source, result, tmp_path, parameters, mock.Mock())

        command = run.call_args.args[0]

        assert command[command.index('--scale-low') + 1] == '1.0'
        assert command[command.index('--dec') + 1] == '-20.0'
        assert '--no-verify' in command
        assert '--fits-image' in command
        assert command[command.index('--wcs') + 1] == str(result)
        assert command[command.index('--new-fits') + 1] == 'none'
        assert run.call_args.kwargs['timeout'] == 600

        (tmp_path / 'solved.flag').write_bytes(b'\x01')
        result.touch()

        local.solve(source, result, tmp_path, parameters, mock.Mock())

########################################################################################################################

@pytest.mark.parametrize('backend, key', [('web', 'test-key'), ('web', None), ('web', '  '), ('local', None)])
def test_environment_key(tmp_path, monkeypatch, backend, key):
    """Use only the environment for web credentials and require none locally."""

    monkeypatch.delenv('ASTROMETRY_API_KEY', raising = False)

    if key is not None:
        monkeypatch.setenv('ASTROMETRY_API_KEY', key)

    source = tmp_path / 'input'
    output = tmp_path / 'output'
    _collection(source, ['input.fits'])

    context = pf.Context(
        config = {
            'schema_version': 1,
            'inputs': {'images': str(source)},
            'outputs': {'images': str(output)},
            'parameters': {'backend': backend}
        },
        descriptor = function.Astrometry.DESCRIPTOR,
        workdir = tmp_path,
        logger = logging.getLogger(__name__),
        threads = 1
    )

    assert context.environment.get('ASTROMETRY_API_KEY') == key

    with pytest.raises(TypeError):
        context.environment['ASTROMETRY_API_KEY'] = 'another-key'

    # The PF must use the context snapshot, not read the process environment again.

    monkeypatch.setenv('ASTROMETRY_API_KEY', 'unexpected-key')

    with mock.patch.object(fits, 'prepare_image', side_effect = lambda source, *args: (source, 0)), \
         mock.patch.object(fits, 'merge_solution', side_effect = lambda source, result, output, hdu: shutil.copyfile(result, output)), mock.patch.object(fits, 'check_solution'), \
         mock.patch.object(web, 'solve') as web_solve, mock.patch.object(local, 'solve') as local_solve:

        if backend == 'web' and (key is None or not key.strip()):

            with pytest.raises(ValueError, match = 'Missing ASTROMETRY_API_KEY'):
                function.Astrometry().process(context)

            web_solve.assert_not_called()
            local_solve.assert_not_called()
            assert not output.exists()

        else:

            solver = web_solve if backend == 'web' else local_solve
            solver.side_effect = lambda source, result, *args: result.write_bytes(b'FITS')

            function.Astrometry().process(context)

            assert _products(output)[0].read_bytes() == b'FITS'

            if backend == 'web':
                assert web_solve.call_args.args[2] == key
                local_solve.assert_not_called()

            else:
                local_solve.assert_called_once()
                web_solve.assert_not_called()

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

@pytest.mark.parametrize('in_place, managed, same_path, success', [
    (False, True, False, True),
    (False, False, True, False),
    (True, False, True, True),
    (True, False, False, False),
    (True, True, True, False),
    (True, True, False, False)
])
def test_output_mode(tmp_path, in_place, managed, same_path, success):
    """Check output binding and preserve the original on rejected modes."""

    source = tmp_path / 'input'
    output = source if same_path else tmp_path / 'output'

    _collection(source, ['input.fits'])

    config = {
        'schema_version': 1,
        'inputs': {'images': str(source)},
        'outputs': {'images': str(output)},
        'parameters': {'in_place': in_place}
    }

    if managed:
        config['run_id'] = 'run'

    context = pf.Context(config, function.Astrometry.DESCRIPTOR, tmp_path, logging.getLogger(__name__), 1)

    with mock.patch.object(fits, 'prepare_image', side_effect = lambda source, *args: (source, 0)), \
         mock.patch.object(fits, 'merge_solution', side_effect = lambda source, result, output, hdu: shutil.copyfile(result, output)), mock.patch.object(fits, 'check_solution'), \
         mock.patch.object(local, 'solve') as solver:

        solver.side_effect = lambda source, result, *args: result.write_bytes(b'solved')

        if success:

            function.Astrometry().process(context)

            assert _products(output)[0].read_bytes() == b'solved'
            assert _products(source)[0].read_bytes() == (b'solved' if in_place else b'original')

        else:

            with pytest.raises(ValueError):
                function.Astrometry().process(context)

            solver.assert_not_called()
            assert _products(source)[0].read_bytes() == b'original'

########################################################################################################################

def test_failed_in_place(tmp_path):
    """Never overwrite the original if validation fails."""

    source = tmp_path / 'input'
    _collection(source, ['input.fits'])

    config = {
        'schema_version': 1,
        'inputs': {'images': str(source)},
        'outputs': {'images': str(source)},
        'parameters': {'in_place': True}
    }

    context = pf.Context(config, function.Astrometry.DESCRIPTOR, tmp_path, logging.getLogger(__name__), 1)

    with mock.patch.object(fits, 'prepare_image', side_effect = lambda source, *args: (source, 0)), \
         mock.patch.object(fits, 'merge_solution', side_effect = lambda source, result, output, hdu: shutil.copyfile(result, output)), \
         mock.patch.object(fits, 'check_solution', side_effect = RuntimeError('Invalid WCS')), \
         mock.patch.object(local, 'solve') as solver:

        solver.side_effect = lambda source, result, *args: result.write_bytes(b'invalid')

        with pytest.raises(RuntimeError, match = 'Invalid WCS'):
            function.Astrometry().process(context)

    assert _products(source)[0].read_bytes() == b'original'

########################################################################################################################

@pytest.mark.parametrize('references', [False, True])
@pytest.mark.parametrize('basenames, expected', [
    (['image.fits'], ['image.fits']),
    (['image.fits', 'image.fits', 'image.fits'], ['image.fits', 'image_2.fits', 'image_3.fits']),
    (['image.fits', 'image.fits', 'image_2.fits'], ['image.fits', 'image_3.fits', 'image_2.fits']),
    (['image.fits', 'IMAGE.FITS'], ['image.fits', 'IMAGE_2.FITS']),
    (['first.fits', 'second.fit', 'third.fts'], ['first.fits', 'second.fit', 'third.fts'])
])
def test_batch(tmp_path, references, basenames, expected):
    """Solve ordered files, including singleton and external glob collections."""

    source = tmp_path / 'input'
    output = tmp_path / 'output'
    count = len(basenames)
    names = [f'{index}/{name}' for index, name in enumerate(basenames)]

    if references:
        names = [str(tmp_path / 'dataset' / name) for name in names]

    _collection(source, names, references)

    config = {
        'schema_version': 1,
        'inputs': {'images': str(source)},
        'outputs': {'images': str(output)},
        'parameters': {},
        'reference_inputs': ['images'] if references else []
    }

    context = pf.Context(config, function.Astrometry.DESCRIPTOR, tmp_path, logging.getLogger(__name__), 1)

    def solve(image, result, *args):
        """Simulate a separate solve for each image."""

        result.write_bytes(image.parent.name.encode())

    with mock.patch.object(fits, 'prepare_image', side_effect = lambda source, *args: (source, 0)), \
         mock.patch.object(fits, 'merge_solution', side_effect = lambda source, result, output, hdu: shutil.copyfile(result, output)), mock.patch.object(fits, 'check_solution'), \
         mock.patch.object(local, 'solve', side_effect = solve) as solver, \
         mock.patch.object(context, 'progress') as progress:

        function.Astrometry().process(context)

        assert solver.call_count == count
        values = [call.args[0] for call in progress.call_args_list]
        assert values == sorted(values)
        assert values[-1] == 100.0

    pf.check_path(output, function.Astrometry.DESCRIPTOR.outputs['images'])

    assert [path.name for path in _products(output)] == expected
    assert all(path.parent == output for path in _products(output))
    assert [path.read_bytes() for path in _products(output)] == [str(i).encode() for i in range(count)]
    assert all(path.read_bytes() == b'original' for path in _products(source))

########################################################################################################################

def test_repeated_references(tmp_path):
    """Preserve repeated Merge inputs and publish without copying products again."""

    source = tmp_path / 'input'
    output = tmp_path / 'output'
    image = tmp_path / 'dataset' / 'image.fits'

    _collection(source, [str(image), str(image)], references = True)

    context = pf.Context({
        'schema_version': 1,
        'inputs': {'images': str(source)},
        'outputs': {'images': str(output)},
        'parameters': {},
        'reference_inputs': ['images']
    }, function.Astrometry.DESCRIPTOR, tmp_path, logging.getLogger(__name__), 1)

    def solve(source, destination, api_key, context, index, count):
        """Simulate a validated product without reading astronomical data."""

        destination.write_bytes(str(index).encode())

    with mock.patch.object(function, '_solve_image', side_effect = solve) as solver, \
         mock.patch.object(context, 'publish', wraps = context.publish) as publish, \
         mock.patch.object(shutil, 'copy2', side_effect = AssertionError('Unexpected output copy')):

        function.Astrometry().process(context)

    assert solver.call_count == 2
    publish.assert_called_once()
    assert _products(output) == [output / 'image.fits', output / 'image_2.fits']
    assert [path.read_bytes() for path in _products(output)] == [b'0', b'1']
    assert image.read_bytes() == b'original'
    pf.check_path(output, function.Astrometry.DESCRIPTOR.outputs['images'])

########################################################################################################################

def test_publish_failure(tmp_path):
    """Remove a failed output directory even when solving itself succeeds."""

    source = tmp_path / 'input'
    output = tmp_path / 'output'
    _collection(source, ['image.fits'])

    context = pf.Context({
        'schema_version': 1,
        'inputs': {'images': str(source)},
        'outputs': {'images': str(output)},
        'parameters': {}
    }, function.Astrometry.DESCRIPTOR, tmp_path, logging.getLogger(__name__), 1)

    with mock.patch.object(function, '_solve_image', side_effect = lambda source, destination, *args:
                           destination.write_bytes(b'solved')), \
         mock.patch.object(context, 'publish', side_effect = OSError('Manifest write failed')):

        with pytest.raises(OSError, match = 'Manifest write failed'):
            function.Astrometry().process(context)

    assert not output.exists()
    assert (source / 'image.fits').read_bytes() == b'original'

########################################################################################################################

@pytest.mark.parametrize('in_place', [False, True])
def test_batch_failure(tmp_path, in_place):
    """Never publish a partial copy or replace a failed original."""

    source = tmp_path / 'input'
    output = source if in_place else tmp_path / 'output'
    _collection(source, ['first.fits', 'second.fits'])

    context = pf.Context({
        'schema_version': 1,
        'inputs': {'images': str(source)},
        'outputs': {'images': str(output)},
        'parameters': {'in_place': in_place}
    }, function.Astrometry.DESCRIPTOR, tmp_path, logging.getLogger(__name__), 1)

    def solve(image, result, *args):
        """Simulate a successful first solve and a failed second solve."""

        if image.name == 'second.fits':
            raise RuntimeError('No solution')

        result.write_bytes(b'solved')

    with mock.patch.object(fits, 'prepare_image', side_effect = lambda source, *args: (source, 0)), \
         mock.patch.object(fits, 'merge_solution', side_effect = lambda source, result, output, hdu: shutil.copyfile(result, output)), mock.patch.object(fits, 'check_solution'), \
         mock.patch.object(local, 'solve', side_effect = solve):

        with pytest.raises(RuntimeError, match = 'No solution'):
            function.Astrometry().process(context)

    assert (source / 'first.fits').read_bytes() == (b'solved' if in_place else b'original')
    assert (source / 'second.fits').read_bytes() == b'original'
    assert output.exists() == in_place
    assert not list(tmp_path.glob('.astrometry-*'))

########################################################################################################################

def test_multi_hdu(tmp_path):
    """Solve a science extension without altering other HDUs or scaled pixels."""

    afits = pytest.importorskip('astropy.io.fits')
    awcs = pytest.importorskip('astropy.wcs')
    np = pytest.importorskip('numpy')

    source = tmp_path / 'original.fits'
    result = tmp_path / 'solved.fits'
    output = tmp_path / 'output.fits'
    data = np.arange(100, dtype = np.uint16).reshape(10, 10)

    science = afits.ImageHDU(data, name = 'SCI')
    science.header['EXPTIME'] = 30.0
    science.header['CD1_1'] = 0.1
    science.header['A_ORDER'] = 2
    science.header['A_2_0'] = 0.01

    afits.HDUList([
        afits.PrimaryHDU(), science,
        afits.ImageHDU(data + 1, name = 'MASK'),
        afits.ImageHDU(data + 2, name = 'DQ'),
        afits.ImageHDU(data + 3, name = 'VARIANCE')
    ]).writeto(source)

    image, index = fits.prepare_image(source, tmp_path, -1)

    assert index == 1
    assert fits.check_image(source, 2) == 2

    transform = awcs.WCS(naxis = 2)
    transform.wcs.crpix = [5.0, 5.0]
    transform.wcs.crval = [30.0, 10.0]
    transform.wcs.cdelt = [-0.001, 0.001]
    transform.wcs.ctype = ['RA---TAN', 'DEC--TAN']

    afits.writeto(result, data, transform.to_header())
    fits.check_solution(image, result)

    # The local backend returns a header-only FITS WCS file.

    afits.PrimaryHDU(header = transform.to_header()).writeto(result, overwrite = True)
    fits.merge_solution(source, result, output, index)
    fits.check_solution(source, output, index, index)

    with afits.open(output) as hdus:

        assert len(hdus) == 5
        assert hdus[1].header['EXPTIME'] == 30.0
        assert 'CD1_1' not in hdus[1].header
        assert 'A_ORDER' not in hdus[1].header
        assert np.array_equal(hdus[2].data, data + 1)
        assert hdus[1].header['WCSNAME'] == 'Astrometry.net'
        assert awcs.WCS(hdus[1].header).has_celestial

        for index in (2, 3, 4):

            assert 'WCSNAME' not in hdus[index].header
            assert 'CTYPE1' not in hdus[index].header

        assert np.array_equal(hdus[3].data, data + 2)
        assert np.array_equal(hdus[4].data, data + 3)

########################################################################################################################

def test_hdu_selection(tmp_path):
    """Prefer the primary HDU and reject ambiguous selections and cubes."""

    afits = pytest.importorskip('astropy.io.fits')
    np = pytest.importorskip('numpy')

    source = tmp_path / 'input.fits'
    data = np.zeros((10, 10), dtype = np.int16)

    afits.HDUList([afits.PrimaryHDU(data), afits.ImageHDU(data)]).writeto(source)
    assert fits.check_image(source) == 0

    afits.HDUList([afits.PrimaryHDU(), afits.ImageHDU(data), afits.ImageHDU(data)]).writeto(source, overwrite = True)

    with pytest.raises(ValueError, match = 'multiple 2D'):
        fits.check_image(source)

    afits.writeto(source, np.zeros((2, 10, 10)), overwrite = True)

    with pytest.raises(ValueError, match = 'no suitable uncompressed 2D'):
        fits.check_image(source)

########################################################################################################################

def test_nonfinite_pixels(tmp_path):
    """Sanitize only the temporary input; preserve original NaN and Inf pixels."""

    afits = pytest.importorskip('astropy.io.fits')
    np = pytest.importorskip('numpy')

    source = tmp_path / 'science.fits'
    data = np.array([[1., 3., np.nan], [5., np.inf, -np.inf]], dtype = np.float64)

    afits.writeto(source, data)

    image, index = fits.prepare_image(source, tmp_path, -1)
    cleaned = afits.getdata(image)

    assert index == 0
    assert cleaned.dtype.kind == 'f' and cleaned.dtype.itemsize == 4
    assert np.array_equal(cleaned, [[1., 3., 3.], [5., 3., 3.]])
    assert np.array_equal(afits.getdata(source), data, equal_nan = True)

########################################################################################################################

@pytest.mark.parametrize('value, message', [(float('nan'), 'no finite'), (1.0, 'constant')])
def test_unusable_image(tmp_path, value, message):
    """Report unusable images before invoking the solver."""

    afits = pytest.importorskip('astropy.io.fits')
    np = pytest.importorskip('numpy')

    source = tmp_path / 'science.fits'
    afits.writeto(source, np.full((10, 10), value))

    with pytest.raises(ValueError, match = message):
        fits.prepare_image(source, tmp_path, -1)

########################################################################################################################

@pytest.mark.parametrize('backend', ['local', 'web'])
def test_per_image_pointing(tmp_path, monkeypatch, backend):
    """Resolve header hints independently per image without mutating the context."""

    monkeypatch.setenv('ASTROMETRY_API_KEY', 'test-key')

    source = tmp_path / 'input'
    output = tmp_path / 'output'
    _collection(source, ['first.fits', 'second.fits'])

    context = pf.Context(
        config = {
            'schema_version': 1,
            'inputs': {'images': str(source)},
            'outputs': {'images': str(output)},
            'parameters': {
                'backend': backend,
                'center_ra': 10.0, 'center_dec': 20.0,
                'center_ra_keyword': 'RA', 'center_dec_keyword': 'DEC',
                'scale_min': 0.42, 'scale_max': 0.52
            }
        },
        descriptor = function.Astrometry.DESCRIPTOR,
        workdir = tmp_path,
        logger = logging.getLogger(__name__),
        threads = 1
    )

    with mock.patch.object(fits, 'prepare_image', side_effect = lambda source, *args: (source, 0)), \
         mock.patch.object(fits, 'read_position', side_effect = [(30.0, -10.0), (40.0, -20.0)]) as read, \
         mock.patch.object(fits, 'merge_solution', side_effect = lambda source, result, output, hdu: shutil.copyfile(result, output)), \
         mock.patch.object(fits, 'check_solution'), \
         mock.patch.object(local if backend == 'local' else web, 'solve') as solve:

        solve.side_effect = lambda source, result, *args: result.write_bytes(b'FITS')

        function.Astrometry().process(context)

        assert read.call_count == 2
        assert solve.call_count == 2

        for call, position in zip(solve.call_args_list, [(30.0, -10.0), (40.0, -20.0)]):

            parameters = call.args[3]

            assert (parameters['center_ra'], parameters['center_dec']) == position
            assert (parameters['scale_min'], parameters['scale_max']) == (0.42, 0.52)

        assert context.parameters['center_ra'] == 10.0
        assert context.parameters['center_dec'] == 20.0

########################################################################################################################

@pytest.mark.parametrize('extension', [False, True])
def test_header_pointing(tmp_path, extension):
    """Read a complete pair from the selected header, or from the primary header."""

    afits = pytest.importorskip('astropy.io.fits')
    source = tmp_path / 'pointing.fits'
    primary = afits.PrimaryHDU()
    science = afits.ImageHDU(name = 'SCI')

    primary.header['RA'] = 40.0
    primary.header['DEC'] = -5.0

    if extension:

        science.header['RA'] = 70.0
        science.header['DEC'] = 15.0

    afits.HDUList([primary, science]).writeto(source)

    assert fits.read_position(source, 1, 'RA', 'DEC') == ((70.0, 15.0) if extension else (40.0, -5.0))

    with pytest.raises(ValueError, match = 'missing pointing keywords'):
        fits.read_position(source, 1, 'RA', 'UNKNOWN')

########################################################################################################################

@pytest.mark.parametrize('ra, dec', [('invalid', 1.0), (15.0, 91.0), (-1.0, 1.0), ('NaN', 1.0)])
def test_invalid_header_pointing(tmp_path, ra, dec):
    """Reject nonnumeric and out-of-range values before starting the solver."""

    afits = pytest.importorskip('astropy.io.fits')
    source = tmp_path / 'pointing.fits'
    primary = afits.PrimaryHDU()

    primary.header['RA'] = ra
    primary.header['DEC'] = dec
    primary.writeto(source)

    with pytest.raises(ValueError, match = 'pointing'):
        fits.read_position(source, 0, 'RA', 'DEC')

########################################################################################################################
