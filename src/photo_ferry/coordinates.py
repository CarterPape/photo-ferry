"""
The one shared location value type: a WGS-84 point in signed decimal degrees.

`geocode` *produces* `Coordinates` (free text → a point via `CLGeocoder` or the recent-locations cache); `gps` *consumes* them (writing the point into a photo's native EXIF GPS IFD). It lives in its own module so neither of those two has to import the other just to name the currency they exchange.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Coordinates:
    """
    A WGS-84 location as signed decimal degrees, as `geocode` produces and the GPS IFD stores.

    `latitude` is positive north / negative south; `longitude` is positive east / negative west. The EXIF GPS IFD instead stores an unsigned magnitude plus a hemisphere ref char, so `gps.write_location` splits the sign off into `GPSLatitudeRef`/`GPSLongitudeRef`.
    """

    latitude: float
    longitude: float
