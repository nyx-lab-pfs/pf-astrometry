# -*- coding: utf-8 -*-
########################################################################################################################

import pathlib
import re
import shutil

########################################################################################################################

def check_image(path: pathlib.Path, hdu: int = -1) -> int:
    """Select a two-dimensional image HDU, preferring the primary image and then SCI."""

    import astropy.io.fits as fits

    with fits.open(path, memmap = False) as hdus:

        candidates = [index for index, image in enumerate(hdus)
                      if isinstance(image, (fits.PrimaryHDU, fits.ImageHDU))
                      and not isinstance(image, fits.CompImageHDU)
                      and image.header.get('NAXIS') == 2
                      and min(image.header.get('NAXIS1', 0), image.header.get('NAXIS2', 0)) >= 2]

        if hdu >= 0:

            if hdu in candidates:
                return hdu

        else:

            if 0 in candidates:
                return 0

            science = [index for index in candidates if hdus[index].name.upper() == 'SCI']

            if len(science) == 1:
                return science[0]

            if len(candidates) == 1:
                return candidates[0]

            if candidates:
                raise ValueError(f'{path.name}: multiple 2D image HDUs {candidates}; select image_hdu explicitly')

        details = ', '.join(f'{index}:{image.name} NAXIS={image.header.get("NAXIS", "?")} '
                            f'shape={image.shape}' if hasattr(image, 'shape') else f'{index}:{image.name}'
                            for index, image in enumerate(hdus))

        raise ValueError(f'{path.name}: no suitable uncompressed 2D image for HDU {hdu}; {details}')

########################################################################################################################

def prepare_image(source: pathlib.Path, workdir: pathlib.Path, hdu: int) -> tuple[pathlib.Path, int]:
    """Extract the selected image into a simple FITS for either solver."""

    import astropy.io.fits as fits

    index = check_image(source, hdu)
    image = workdir / 'input.fits'

    with fits.open(source, memmap = False) as hdus:

        fits.writeto(image, hdus[index].data)

    return image, index

########################################################################################################################

def merge_solution(source: pathlib.Path, result: pathlib.Path, output: pathlib.Path, hdu: int) -> None:
    """Copy the original FITS and replace only the selected HDU's primary WCS."""

    import astropy.io.fits as fits
    import astropy.wcs as wcs

    with fits.open(result, memmap = False) as hdus:

        transform = wcs.WCS(hdus[0].header)
        header = transform.to_header(relax = True)

    shutil.copyfile(source, output)

    ####################################################################################################################
    # REPLACE THE OLD WCS WITHOUT RESCALING THE ORIGINAL PIXELS                                                         #
    ####################################################################################################################

    pattern = re.compile(r'(?:WCSAXES|WCSNAME|RADESYS|RADECSYS|EQUINOX|LONPOLE|LATPOLE|'
                         r'(?:CRPIX|CRVAL|CTYPE|CUNIT|CDELT|CROTA|CNAME|CRDER|CSYER)\d+|'
                         r'(?:PC|CD|PV|PS)\d+_\d+|(?:A|B|AP|BP)_(?:ORDER|DMAX|\d+_\d+)|'
                         r'(?:CPDIS|CQDIS|CPERR|CQERR|D2IMDIS|D2IMERR)\d+|(?:DP|DQ|D2IM)\d+(?:\..*)?)')

    with fits.open(output, mode = 'update', memmap = False, do_not_scale_image_data = True) as hdus:

        image = hdus[hdu]

        for key in list(image.header):

            if pattern.fullmatch(key) and key in image.header:
                del image.header[key]

        image.header.update(header)

        if 'CHECKSUM' in image.header or 'DATASUM' in image.header:
            image.add_checksum()

########################################################################################################################

def check_solution(source: pathlib.Path, result: pathlib.Path,
                   source_hdu: int = 0, result_hdu: int = 0) -> None:
    """Verify that the solved FITS contains a valid WCS and unchanged pixel values.

    Parameters
    ----------
    source, result : pathlib.Path
        Original and solved FITS files.

    Raises
    ------
    RuntimeError
        If the result has altered pixels, a different image shape or invalid WCS.
    """

    import numpy as np

    import astropy.io.fits as fits
    import astropy.wcs as wcs

    ####################################################################################################################
    # VALIDATE IMAGE DATA                                                                                              #
    ####################################################################################################################

    check_image(result, result_hdu)

    with fits.open(source, memmap = False) as original, fits.open(result, memmap = False) as solved:

        before = original[source_hdu].data
        after = solved[result_hdu].data

        if before.shape != after.shape or not np.array_equal(before, after, equal_nan = True):
            raise RuntimeError('Solved FITS does not preserve the original image pixels')

        ################################################################################################################
        # VALIDATE CELESTIAL WCS                                                                                       #
        ################################################################################################################

        transform = wcs.WCS(solved[result_hdu].header)

        if not transform.has_celestial or transform.pixel_n_dim != 2 or transform.world_n_dim != 2:
            raise RuntimeError('Solved FITS has no two-dimensional celestial WCS')

        matrix = transform.pixel_scale_matrix

        if not np.all(np.isfinite(matrix)) or not np.isfinite(np.linalg.det(matrix)) or np.linalg.det(matrix) == 0:
            raise RuntimeError('Solved FITS has an invalid pixel scale matrix')

        height, width = after.shape

        points = np.array([
            [0.0, 0.0],
            [width - 1.0, 0.0],
            [0.0, height - 1.0],
            [width - 1.0, height - 1.0],
            [(width - 1.0) / 2.0, (height - 1.0) / 2.0]
        ])

        world = transform.all_pix2world(points, 0)

        if not np.all(np.isfinite(world)):
            raise RuntimeError('Solved WCS is not finite over the image')

########################################################################################################################
