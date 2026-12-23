<?php

namespace Canary;

final class PoliPageException
{
    public const NETWORK_ERROR = 'network_error';
    public const TIMEOUT = "timeout";
    const NOT_FOUND = 'NOT_FOUND';
    public const PROJECT_ACCESS_REQUIRES_PRO = 'PROJECT_ACCESS_REQUIRES_PRO';
    public const FAKE_CODE = 'FAKE_CODE';
    private const PREFIX = 'poli';
}
