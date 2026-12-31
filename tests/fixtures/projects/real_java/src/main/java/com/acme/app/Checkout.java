package com.acme.app;

import com.acme.billing.Pricing;

public final class Checkout {
    public int total(int unitPrice, int quantity) {
        return Pricing.discount(Pricing.compute(unitPrice, quantity), 10);
    }
}
