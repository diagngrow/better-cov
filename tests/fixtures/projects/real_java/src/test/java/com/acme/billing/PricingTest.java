package com.acme.billing;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class PricingTest {
    @Test
    void computeMultipliesUnitPriceByQuantity() {
        assertEquals(12, Pricing.compute(4, 3));
    }
}
