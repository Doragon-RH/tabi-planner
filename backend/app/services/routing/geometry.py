"""Strict, bounded decoding of optional provider route geometry."""

from app.services.routing.contracts import (
    MAX_ROUTE_POINTS,
    MAX_TRANSIT_SEGMENTS,
    RouteGeometry,
    RoutePath,
)


def osrm_geometry(raw: object) -> RouteGeometry | None:
    if not isinstance(raw, dict) or raw.get("type") != "LineString":
        return None
    points = raw.get("coordinates")
    if not isinstance(points, list) or not 2 <= len(points) <= MAX_ROUTE_POINTS:
        return None
    try:
        path = RoutePath.model_validate({"mode": "CAR", "coordinates": points})
        return RouteGeometry(paths=(path,))
    except (ValueError, TypeError):
        return None


def decode_polyline(raw: object) -> tuple[tuple[float, float], ...]:
    """Google encoded polyline (precision 5); output longitude then latitude."""
    if not isinstance(raw, str) or not raw or len(raw) > MAX_ROUTE_POINTS * 12:
        raise ValueError("Invalid encoded route size")
    index = 0

    def delta() -> int:
        nonlocal index
        value = 0
        for shift in range(0, 30, 5):
            if index >= len(raw):
                break
            chunk = ord(raw[index]) - 63
            index += 1
            if not 0 <= chunk <= 63:
                break
            value |= (chunk & 31) << shift
            if chunk < 32:
                return ~(value >> 1) if value & 1 else value >> 1
        raise ValueError("Invalid encoded route")

    lat = lon = 0
    points: list[tuple[float, float]] = []
    while index < len(raw):
        if len(points) >= MAX_ROUTE_POINTS:
            raise ValueError("Route point limit exceeded")
        lat += delta()
        lon += delta()
        if not -8_500_000 <= lat <= 8_500_000 or not -18_000_000 <= lon <= 18_000_000:
            raise ValueError("Route coordinate outside display bounds")
        points.append((lon / 100_000, lat / 100_000))
    if len(points) < 2:
        raise ValueError("Incomplete route")
    return tuple(points)


def otp_geometry(legs: object) -> RouteGeometry | None:
    if not isinstance(legs, list) or not 1 <= len(legs) <= MAX_TRANSIT_SEGMENTS:
        return None
    paths: list[RoutePath] = []
    count = 0
    try:
        for leg in legs:
            if not isinstance(leg, dict):
                return None
            geom = leg.get("legGeometry")
            mode = leg.get("mode")
            if not isinstance(geom, dict) or not isinstance(mode, str):
                return None
            coordinates = decode_polyline(geom.get("points"))
            length = geom.get("length")
            if length is not None and (type(length) is not int or length != len(coordinates)):
                return None
            count += len(coordinates)
            if count > MAX_ROUTE_POINTS:
                return None
            paths.append(RoutePath(mode=mode, coordinates=coordinates))
        return RouteGeometry(paths=tuple(paths))
    except (ValueError, TypeError):
        return None
