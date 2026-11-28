"""The walking bench's phone decoder against datagrams from anyone on the wifi."""

import pytest

from medbot.nav import phone


@pytest.mark.parametrize("datagram", [b"[" * 60000, b'{"v": 1, "pad": "' + b"x" * 10000 + b'"}'], ids=["deep", "large"])
def test_a_hostile_datagram_decodes_to_nothing(datagram):
    assert phone.decode(datagram) is None  # the deep one raised RecursionError before the fix


@pytest.mark.parametrize("key", ["ts", "front", "p", "q"])
def test_a_number_too_large_for_a_float_decodes_to_nothing(key):
    import json

    d = json.loads(phone.encode(7, "s", 1.0, (0, 0, 0), (0, 0, 0, 1), front=1.0))
    d[key] = [10**400] * len(d[key]) if isinstance(d[key], list) else 10**400
    assert phone.decode(json.dumps(d).encode()) is None  # OverflowError before the fix


def test_a_huge_seq_is_not_a_pose():
    assert phone.decode(phone.encode(10**18, "s", 1.0, (0, 0, 0), (0, 0, 0, 1))) is None
    assert phone.decode(phone.encode(7, "s", 1.0, (0, 0, 0), (0, 0, 0, 1))).seq == 7
