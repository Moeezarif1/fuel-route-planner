import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from planner.services.geo import decode_polyline, encode_polyline, haversine_miles, resample


def test_decode_reference_polyline():
    # The worked example from Google's polyline algorithm documentation (precision 5).
    coords = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5)
    np.testing.assert_allclose(coords, [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]])


@given(
    st.lists(
        st.tuples(st.floats(-89.9, 89.9), st.floats(-179.9, 179.9)),
        min_size=1,
        max_size=50,
    )
)
def test_encode_decode_round_trip(points):
    decoded = decode_polyline(encode_polyline(np.array(points)))
    np.testing.assert_allclose(decoded, np.array(points), atol=1e-6)


@pytest.mark.parametrize("bad", ["_p~iF~ps|U_", "abc\x01", "_p~iF"])
def test_decode_rejects_malformed_input(bad):
    with pytest.raises(ValueError):
        decode_polyline(bad)


def test_decode_empty():
    assert decode_polyline("").shape == (0, 2)


def test_haversine_new_york_to_los_angeles():
    assert haversine_miles(40.7128, -74.0060, 34.0522, -118.2437) == pytest.approx(2445, abs=5)


def test_resample_spacing_and_scaling():
    line = np.array([[0.0, 0.0], [0.0, 0.5], [0.0, 0.5], [0.0, 1.0]])  # ~69.1 miles with a repeated vertex
    points, miles = resample(line, step_miles=1.0)
    assert miles[0] == 0 and miles[-1] == pytest.approx(69.09, abs=0.05)
    assert np.allclose(np.diff(miles)[:-1], 1.0)
    np.testing.assert_allclose(points[-1], [0.0, 1.0])

    _, scaled = resample(line, step_miles=1.0, total_miles=70.0)
    assert scaled[-1] == pytest.approx(70.0)


def test_resample_single_point():
    points, miles = resample(np.array([[30.0, -97.0], [30.0, -97.0]]))
    assert points.shape == (1, 2) and miles.tolist() == [0.0]
