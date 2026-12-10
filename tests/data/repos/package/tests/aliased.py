from pkg import mod as alias


def test_run() -> None:
    from pkg import mod as inner

    assert alias.run() == inner.run()
