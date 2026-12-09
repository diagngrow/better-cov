<?php

declare(strict_types=1);

namespace App\Billing;

final class Pricing
{
    public static function compute(int $unitPrice, int $quantity): int
    {
        return $unitPrice * $quantity;
    }

    public static function discount(int $amount, int $percent): int
    {
        return $amount - intdiv($amount * $percent, 100);
    }
}
