<?php

declare(strict_types=1);

namespace App\Billing;

final class Tax
{
    public static function apply(int $amount): int
    {
        return $amount + intdiv($amount * 20, 100);
    }
}
