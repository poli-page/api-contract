from typing import NotRequired, Required, TypedDict


class RenderInput(TypedDict, total=False):
    project: Required[str]
    template: Required[str]
    idempotency_key: NotRequired[str]
    timeout: NotRequired[float]
    fake_field: NotRequired[str]


class ThumbnailOptions(TypedDict, total=False):
    width: NotRequired[int]
