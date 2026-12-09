<?php

declare(strict_types=1);

namespace App\App;

use App\Billing\Pricing;

final class Invoice
{
    public function amount(int $unitPrice): int
    {
        return Pricing::compute($unitPrice, 1);
    }
}
