from functools import cache


def verify_file(path: str) -> object: ...


@cache
def verify_bytes(data: bytes) -> object: ...
