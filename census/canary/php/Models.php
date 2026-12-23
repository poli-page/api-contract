<?php

namespace Canary;

final readonly class RenderInput
{
    public function __construct(
        public string $project,
        public string $template,
        public ?string $fakeField = null,
        public ?string $idempotencyKey = null,
        private ?string $trace = null,
    ) {
    }
}

final class ThumbnailOptions
{
    public static int $maxWidth = 2000;
    public ?int $width = null;
    private int $retries = 0;
}
