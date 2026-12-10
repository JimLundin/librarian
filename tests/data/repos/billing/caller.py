from billing import total as t


def report(inv):
    return t(inv.items)


def total(x):
    return x
