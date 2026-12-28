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

    public static int round(int amount) {
        return round(amount, 10);
    }

    public static int round(int amount, int step) {
        return (amount + step / 2) / step * step;
    }
}
