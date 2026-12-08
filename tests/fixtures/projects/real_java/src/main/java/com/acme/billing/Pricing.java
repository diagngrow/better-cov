package com.acme.billing;

public final class Pricing {
    private Pricing() {
    }

    public static int compute(int unitPrice, int quantity) {
        return unitPrice * quantity;
    }

    public static int discount(int amount, int percent) {
        return amount - amount * percent / 100;
    }
}
