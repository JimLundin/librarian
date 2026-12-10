def test_run() -> None:
    from pkg.sub import mod

    assert mod.run() == 1
