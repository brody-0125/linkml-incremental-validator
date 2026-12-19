import pytest

from linkml_incremental_validator import Metrics, Monitor
from test_operations import Memory


@pytest.mark.parametrize("failure", ["liv.calls", "liv.duration"])
def test_optional_meter_failure_preserves_local_counters(failure):
    class Instrument:
        def __init__(self, name):
            self.name = name

        def add(self, value, attributes):
            if self.name == failure:
                raise OSError("instrument unavailable")

        record = add

    class Meter:
        def create_counter(self, name):
            return Instrument(name)

        def create_histogram(self, name, *, unit):
            return Instrument(name)

    reference = Metrics()
    expected = Monitor(Memory(), metrics=reference)
    failing = Metrics(Meter())
    observed = Monitor(Memory(), metrics=failing)

    assert observed.baseline == expected.baseline
    assert observed.baseline["action"] == "hold"
    assert observed.metric_errors == 1
    assert expected.metric_errors == 0
    assert failing.values.keys() == reference.values.keys()
    for key in reference.values:
        if key[0] == "seconds":
            assert failing.values[key] >= 0
        else:
            assert failing.values[key] == reference.values[key]
