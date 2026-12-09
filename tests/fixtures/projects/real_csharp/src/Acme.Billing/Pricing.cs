namespace Acme.Billing;

public static class Pricing
{
    public static int Compute(int unitPrice, int quantity)
    {
        return unitPrice * quantity;
    }

    public static int Discount(int amount, int percent)
    {
        return amount - amount * percent / 100;
    }
}
