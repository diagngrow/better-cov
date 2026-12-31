package com.acme.app;

import com.acme.billing.Pricing;

public final class Invoice {
    public int amount(int unitPrice) {
        return Pricing.compute(unitPrice, 1);
    }
}
