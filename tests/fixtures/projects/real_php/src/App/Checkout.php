<?php

declare(strict_types=1);

namespace App\App;

use App\Billing\Pricing;

final class Checkout
{
    public function total(int $unitPrice, int $quantity): int
    {
        return Pricing::discount(Pricing::compute($unitPrice, $quantity), 10);
    }
}
