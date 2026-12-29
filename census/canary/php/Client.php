<?php
// A small SDK for census.py --self-test. It is read, never run.

namespace Canary;

final class Render extends Calls
{
    public function __construct(private readonly Transport $transport)
    {
    }

    public function pdf(RenderInput $input): string
    {
        return $this->send($input);
    }

    public function pdfStream(RenderInput $input): StreamInterface
    {
    }

    public function fakeMethod(): void {}

    private function send(object $body): string
    {
    }
}

class Calls
{
    protected function retry(): void
    {
    }
}

final class Documents
{
    use Thumbnails;
}

trait Thumbnails
{
    function thumbnails(string $id, ?\Canary\ThumbnailOptions $options = null): array
    {
    }
}

interface Auth
{
    public function whoami(): Identity;
}

final class PoliPage
{
    public readonly Render $render;
    public readonly Documents $documents;
    public readonly Auth $auth;
    public readonly Render $fakeNamespace;

    public function fakeRaw(): void {}
}
