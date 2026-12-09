<?php

declare(strict_types=1);

namespace Tests;

use App\Billing\Pricing;
use PHPUnit\Framework\TestCase;

final class PricingTest extends TestCase
{
    public function testComputeMultipliesUnitPriceByQuantity(): void
    {
        self::assertSame(12, Pricing::compute(4, 3));
    }
}
