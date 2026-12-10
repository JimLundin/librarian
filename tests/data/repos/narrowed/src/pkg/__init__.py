class C:
    @classmethod
    def at(cls) -> C | None:
        return cls()

    def refresh(self) -> None:
        pass


def asserted() -> None:
    found = C.at()
    assert found is not None
    found.refresh()


def matched() -> None:
    match C.at():
        case None:
            pass
        case found:
            found.refresh()
