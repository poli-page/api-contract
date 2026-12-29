"""A small SDK for census.py --self-test. It is read, never imported."""
from typing import Optional

from canary import models
from canary.models import RenderInput, ThumbnailOptions


class RenderSync:
    def __init__(self, client: object) -> None:
        self._client = client

    def pdf(self, input: RenderInput) -> bytes: ...
    def pdf_stream(self, input: "RenderInput") -> object: ...
    def fake_method(self) -> None: ...

    def _send(self, body: object) -> None: ...


class RenderAsync:
    async def pdf(self, input: "models.RenderInput") -> bytes: ...
    def pdf_stream(self, input: "RenderInput") -> object: ...
    async def fake_method(self) -> None: ...


class DocumentsBase:
    def thumbnails(self, *args: object) -> list: ...


class DocumentsSync(DocumentsBase):
    def thumbnails(self, id: str, *, options: ThumbnailOptions | None = None) -> list: ...


class DocumentsAsync(DocumentsBase):
    async def thumbnails(
        self, id: str, /, options: Optional[ThumbnailOptions] = None
    ) -> list: ...


class AuthSync:
    def whoami(self) -> object: ...


class AuthAsync:
    @classmethod
    async def whoami(cls) -> object: ...


class PoliPage:
    def __init__(self, client: object) -> None:
        self._client = client
        self.render = RenderSync(client)
        self.documents = DocumentsSync()
        self.auth = AuthSync()
        self.fake_namespace = RenderSync(client)

    def fake_raw(self) -> None: ...
