from billing import Invoice


def test_amount():
    assert Invoice().amount() == 0


def helper():
    return 1
