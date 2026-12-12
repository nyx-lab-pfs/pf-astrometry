# -*- coding: utf-8 -*-
########################################################################################################################

import pathlib

########################################################################################################################

def check_image(path: pathlib.Path) -> None:
    """Require an ordinary two-dimensional single-HDU FITS image.

    Parameters
    ----------
    path : pathlib.Path
        Input FITS file. Multi-extension images and cubes are not supported.
    """

    import astropy.io.fits as fits

    with fits.open(path, memmap = False) as hdus:

        if len(hdus) != 1 or hdus[0].header.get('NAXIS') != 2 or hdus[0].data is None:
            raise ValueError('Expected a single-HDU, two-dimensional FITS image')

        if min(hdus[0].data.shape) < 2:
            raise ValueError('Input image is too small')

########################################################################################################################

def check_solution(source: pathlib.Path, result: pathlib.Path) -> None:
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

    check_image(result)

    with fits.open(source, memmap = False) as original, fits.open(result, memmap = False) as solved:

        before = original[0].data
        after = solved[0].data

        if before.shape != after.shape or not np.array_equal(before, after, equal_nan = True):
            raise RuntimeError('Solved FITS does not preserve the original image pixels')

        ################################################################################################################
        # VALIDATE CELESTIAL WCS                                                                                       #
        ################################################################################################################

        transform = wcs.WCS(solved[0].header)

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
