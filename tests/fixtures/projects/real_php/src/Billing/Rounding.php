<?php

declare(strict_types=1);

namespace App\Billing;

trait Rounding
{
    public static function roundToTen(int $amount): int
    {
        return intdiv($amount + 5, 10) * 10;
    }
}
